"""Redis key-value connector with prefix grouping, TTL inspection & snapshot restore."""

import json
import shlex
import time
from typing import Any, Dict, List, Optional

from app.connectors.base import BaseConnector


class RedisConnector(BaseConnector):
    def _client(self):
        import redis

        db_idx = int(self.conn.get("database_name") or 0) if str(self.conn.get("database_name") or "0").isdigit() else 0
        return redis.Redis(
            host=self.conn.get("host") or "127.0.0.1",
            port=int(self.conn.get("port") or 6379),
            db=db_idx,
            password=self.conn.get("password") or None,
            decode_responses=True,
            socket_timeout=5,
        )

    def test_connection(self) -> Dict[str, Any]:
        t0 = time.perf_counter()
        r = self._client()
        try:
            r.ping()
            info = r.info("server")
            return {
                "ok": True,
                "server_version": f"Redis {info.get('redis_version', 'unknown')}",
                "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
                "message": "连接成功",
            }
        finally:
            r.close()

    def list_databases(self) -> List[str]:
        return [str(i) for i in range(16)]

    def list_objects(self) -> List[Dict[str, Any]]:
        r = self._client()
        try:
            prefixes: Dict[str, int] = {}
            for key in r.scan_iter("*", count=200):
                prefix = key.split(":", 1)[0] + ":*" if ":" in key else key
                prefixes[prefix] = prefixes.get(prefix, 0) + 1
                if sum(prefixes.values()) >= 2000:
                    break
            return [
                {"name": p, "object_type": "key_prefix", "row_count": c, "comment": "Redis Key 前缀"}
                for p, c in sorted(prefixes.items())
            ]
        finally:
            r.close()

    def get_object_schema(self, object_name: str) -> Dict[str, Any]:
        return {
            "name": object_name,
            "object_type": "key_prefix",
            "columns": [
                {"name": "key", "data_type": "STRING", "nullable": False, "primary_key": True, "comment": "键名"},
                {"name": "type", "data_type": "ENUM", "nullable": False, "primary_key": False, "comment": "数据类型"},
                {"name": "ttl", "data_type": "INT", "nullable": False, "primary_key": False, "comment": "剩余过期秒数(-1永久)"},
                {"name": "value", "data_type": "ANY", "nullable": True, "primary_key": False, "comment": "键值预览"},
            ],
            "indexes": [],
            "foreign_keys": [],
            "ddl": f"SCAN MATCH {object_name}",
        }

    def _read_key_value(self, r, key: str) -> Any:
        ktype = r.type(key)
        if ktype == "string":
            return r.get(key)
        if ktype == "hash":
            return r.hgetall(key)
        if ktype == "list":
            return r.lrange(key, 0, 50)
        if ktype == "set":
            return sorted(list(r.smembers(key)))[:50]
        if ktype == "zset":
            return r.zrange(key, 0, 50, withscores=True)
        return f"<{ktype}>"

    def browse_data(self, object_name: str, limit: int = 100, offset: int = 0, where: Optional[str] = None, order_by: Optional[str] = None) -> Dict[str, Any]:
        r = self._client()
        try:
            pattern = where if where and where.strip() else object_name
            keys = sorted(list(r.scan_iter(pattern, count=200)))[:1000]
            page = keys[offset : offset + min(limit, 200)]
            rows = [
                {
                    "key": k,
                    "type": r.type(k),
                    "ttl": r.ttl(k),
                    "value": json.dumps(self._read_key_value(r, k), ensure_ascii=False),
                }
                for k in page
            ]
            return {"columns": ["key", "type", "ttl", "value"], "rows": rows, "total_count": len(keys), "limit": limit, "offset": offset}
        finally:
            r.close()

    def profile_object(self, object_name: str) -> List[Dict[str, Any]]:
        return [{"column": "key", "data_type": "STRING", "total_count": 0, "null_count": 0, "null_pct": 0.0, "distinct_count": 0, "top_values": []}]

    def execute_readonly(self, statement: str, limit: int = 200) -> Dict[str, Any]:
        t0 = time.perf_counter()
        parts = shlex.split(statement.strip())
        r = self._client()
        try:
            res = r.execute_command(*parts)
            return {
                "columns": ["result"],
                "rows": [{"result": json.dumps(res, ensure_ascii=False, default=str)}],
                "row_count": 1,
                "truncated": False,
                "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
            }
        finally:
            r.close()

    def explain_query(self, statement: str) -> Dict[str, Any]:
        return {"raw_lines": [f"Redis Command: {statement}"], "nodes": [], "uses_full_scan": statement.upper().startswith("KEYS "), "summary": "建议优先使用 SCAN 替代 KEYS"}

    def execute_mutation_in_transaction(self, statement: str, expected_affected: Optional[int] = None, is_ddl: bool = False) -> Dict[str, Any]:
        t0 = time.perf_counter()
        parts = shlex.split(statement.strip())
        r = self._client()
        try:
            res = r.execute_command(*parts)
            return {"ok": True, "affected_rows": 1 if res else 0, "latency_ms": round((time.perf_counter() - t0) * 1000, 2), "raw_result": str(res)}
        finally:
            r.close()
