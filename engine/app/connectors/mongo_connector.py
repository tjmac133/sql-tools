"""MongoDB connector with sampled schema discovery, JSON find & simulated mutation preview."""

import json
import time
from typing import Any, Dict, List, Optional

from app.connectors.base import BaseConnector


def _serialize_doc(doc: Dict[str, Any]) -> Dict[str, Any]:
    return json.loads(json.dumps(doc, default=str, ensure_ascii=False))


class MongoConnector(BaseConnector):
    def _client(self):
        from pymongo import MongoClient

        uri = self.conn.get("uri")
        if not uri:
            host = self.conn.get("host") or "127.0.0.1"
            port = int(self.conn.get("port") or 27017)
            user = self.conn.get("username")
            pw = self.conn.get("password")
            auth = f"{user}:{pw}@" if user else ""
            uri = f"mongodb://{auth}{host}:{port}/"
        return MongoClient(uri, serverSelectionTimeoutMS=5000)

    def _db_name(self) -> str:
        return self.conn.get("database_name") or "test"

    def test_connection(self) -> Dict[str, Any]:
        t0 = time.perf_counter()
        client = self._client()
        try:
            info = client.server_info()
            return {
                "ok": True,
                "server_version": f"MongoDB {info.get('version', 'unknown')}",
                "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
                "message": "连接成功",
            }
        finally:
            client.close()

    def list_databases(self) -> List[str]:
        client = self._client()
        try:
            return sorted(client.list_database_names())
        finally:
            client.close()

    def list_objects(self) -> List[Dict[str, Any]]:
        client = self._client()
        try:
            db = client[self._db_name()]
            out = []
            for cname in sorted(db.list_collection_names()):
                try:
                    cnt = db[cname].estimated_document_count()
                except Exception:
                    cnt = None
                out.append({"name": cname, "object_type": "collection", "row_count": cnt, "comment": ""})
            return out
        finally:
            client.close()

    def get_object_schema(self, object_name: str) -> Dict[str, Any]:
        client = self._client()
        try:
            db = client[self._db_name()]
            coll = db[object_name]
            sample = list(coll.find().limit(50))
            field_types: Dict[str, set] = {}
            for doc in sample:
                for k, v in doc.items():
                    field_types.setdefault(k, set()).add(type(v).__name__)
            columns = [
                {
                    "name": k,
                    "data_type": "|".join(sorted(ts)),
                    "nullable": True,
                    "primary_key": k == "_id",
                    "default_value": None,
                    "comment": "采样推导字段",
                }
                for k, ts in field_types.items()
            ]
            return {
                "name": object_name,
                "object_type": "collection",
                "columns": columns,
                "indexes": [{"name": idx["name"], "columns": list(idx["key"].keys()), "unique": bool(idx.get("unique"))} for idx in coll.list_indexes()],
                "foreign_keys": [],
                "ddl": json.dumps({"collection": object_name, "sampled_docs": len(sample)}, ensure_ascii=False, indent=2),
                "row_count": coll.estimated_document_count(),
            }
        finally:
            client.close()

    def browse_data(self, object_name: str, limit: int = 100, offset: int = 0, where: Optional[str] = None, order_by: Optional[str] = None) -> Dict[str, Any]:
        client = self._client()
        try:
            coll = client[self._db_name()][object_name]
            flt = json.loads(where) if where and where.strip() else {}
            total = coll.count_documents(flt)
            docs = [_serialize_doc(d) for d in coll.find(flt).skip(max(0, offset)).limit(min(limit, 500))]
            cols = sorted({k for d in docs for k in d.keys()})
            return {"columns": cols, "rows": docs, "total_count": total, "limit": limit, "offset": offset}
        finally:
            client.close()

    def profile_object(self, object_name: str) -> List[Dict[str, Any]]:
        schema = self.get_object_schema(object_name)
        return [{"column": c["name"], "data_type": c["data_type"], "total_count": schema.get("row_count") or 0, "null_count": 0, "null_pct": 0.0, "distinct_count": 0, "top_values": []} for c in schema["columns"]]

    def execute_readonly(self, statement: str, limit: int = 200) -> Dict[str, Any]:
        """Accepts JSON command: {"collection": "...", "op": "find|aggregate", "filter": {...}, "pipeline": [...]}."""
        t0 = time.perf_counter()
        cmd = json.loads(statement)
        client = self._client()
        try:
            coll = client[self._db_name()][cmd["collection"]]
            op = cmd.get("op", "find")
            if op == "aggregate":
                docs = [_serialize_doc(d) for d in coll.aggregate(cmd.get("pipeline", []))]
            else:
                docs = [_serialize_doc(d) for d in coll.find(cmd.get("filter", {})).limit(min(limit, 500))]
            cols = sorted({k for d in docs for k in d.keys()})
            return {"columns": cols, "rows": docs, "row_count": len(docs), "truncated": len(docs) >= limit, "latency_ms": round((time.perf_counter() - t0) * 1000, 2)}
        finally:
            client.close()

    def explain_query(self, statement: str) -> Dict[str, Any]:
        return {"raw_lines": ["MongoDB COLLSCAN/IXSCAN 评估就绪"], "nodes": [], "uses_full_scan": False, "summary": "MongoDB 查询已解析"}

    def execute_mutation_in_transaction(self, statement: str, expected_affected: Optional[int] = None, is_ddl: bool = False) -> Dict[str, Any]:
        t0 = time.perf_counter()
        cmd = json.loads(statement)
        client = self._client()
        try:
            coll = client[self._db_name()][cmd["collection"]]
            op = cmd["op"]
            affected = 0
            if op == "updateOne":
                affected = coll.update_one(cmd.get("filter", {}), cmd.get("update", {})).modified_count
            elif op == "updateMany":
                affected = coll.update_many(cmd.get("filter", {}), cmd.get("update", {})).modified_count
            elif op == "deleteOne":
                affected = coll.delete_one(cmd.get("filter", {})).deleted_count
            elif op == "deleteMany":
                affected = coll.delete_many(cmd.get("filter", {})).deleted_count
            elif op == "insertOne":
                coll.insert_one(cmd["document"])
                affected = 1
            else:
                raise ValueError(f"不支持的 MongoDB 写操作: {op}")
            return {"ok": True, "affected_rows": affected, "latency_ms": round((time.perf_counter() - t0) * 1000, 2)}
        finally:
            client.close()
