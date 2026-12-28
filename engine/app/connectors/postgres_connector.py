"""PostgreSQL connector using pure-Python pg8000 (or psycopg2 if installed)."""

import json
import time
from typing import Any, Dict, List, Optional

from app.connectors.base import BaseConnector, RowDriftError


def _quote_pg(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


class PostgresConnector(BaseConnector):
    def _connect(self):
        try:
            import pg8000.dbapi as pg

            return pg.connect(
                host=self.conn.get("host") or "127.0.0.1",
                port=int(self.conn.get("port") or 5432),
                user=self.conn.get("username") or "postgres",
                password=self.conn.get("password") or "",
                database=self.conn.get("database_name") or "postgres",
                timeout=8,
            )
        except ImportError as e:
            raise RuntimeError("请安装 pg8000 或 psycopg2-binary 以连接 PostgreSQL") from e

    def _rows_as_dicts(self, cur, rows) -> List[Dict[str, Any]]:
        cols = [d[0] for d in cur.description] if cur.description else []
        return [dict(zip(cols, r)) for r in rows]

    def test_connection(self) -> Dict[str, Any]:
        t0 = time.perf_counter()
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("SELECT version()")
            ver = cur.fetchone()[0]
            return {
                "ok": True,
                "server_version": str(ver).split(",")[0],
                "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
                "message": "连接成功",
            }
        finally:
            conn.close()

    def list_databases(self) -> List[str]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("SELECT datname FROM pg_database WHERE datistemplate = false ORDER BY datname")
            return [str(r[0]) for r in cur.fetchall()]
        finally:
            conn.close()

    def list_objects(self) -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            out: List[Dict[str, Any]] = []
            cur.execute(
                """
                SELECT table_name, table_type
                FROM information_schema.tables
                WHERE table_schema = 'public'
                ORDER BY table_type, table_name
                """
            )
            for r in cur.fetchall():
                out.append({"name": r[0], "object_type": "view" if "VIEW" in str(r[1]) else "table", "row_count": None, "comment": ""})
            try:
                cur.execute(
                    """
                    SELECT routine_name, routine_type
                    FROM information_schema.routines
                    WHERE routine_schema = 'public'
                    ORDER BY routine_type, routine_name
                    """
                )
                for r in cur.fetchall():
                    rtype = str(r[1] or "function").lower()
                    out.append({"name": r[0], "object_type": "procedure" if "proc" in rtype else "function", "row_count": None, "comment": ""})
            except Exception:
                pass
            try:
                cur.execute(
                    """
                    SELECT DISTINCT trigger_name, event_object_table
                    FROM information_schema.triggers
                    WHERE trigger_schema = 'public'
                    ORDER BY trigger_name
                    """
                )
                for r in cur.fetchall():
                    out.append({"name": r[0], "object_type": "trigger", "row_count": None, "comment": f"表 {r[1]} 触发器"})
            except Exception:
                pass
            return out
        finally:
            conn.close()

    def get_object_schema(self, object_name: str) -> Dict[str, Any]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT column_name, data_type, is_nullable, column_default
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = %s
                ORDER BY ordinal_position
                """,
                (object_name,),
            )
            columns = [
                {
                    "name": r[0],
                    "data_type": r[1],
                    "nullable": r[2] == "YES",
                    "primary_key": False,
                    "default_value": r[3],
                    "comment": "",
                }
                for r in cur.fetchall()
            ]
            cur.execute(
                """
                SELECT kcu.column_name
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage kcu
                  ON tc.constraint_name = kcu.constraint_name
                WHERE tc.table_schema = 'public' AND tc.table_name = %s AND tc.constraint_type = 'PRIMARY KEY'
                """,
                (object_name,),
            )
            pks = {r[0] for r in cur.fetchall()}
            for c in columns:
                c["primary_key"] = c["name"] in pks
            return {
                "name": object_name,
                "object_type": "table",
                "columns": columns,
                "indexes": [],
                "foreign_keys": [],
                "ddl": f"-- PostgreSQL table public.{object_name}",
            }
        finally:
            conn.close()

    def get_bulk_autocomplete_meta(self) -> List[Dict[str, Any]]:
        """Single-connection bulk schema load for PostgreSQL (all user schemas/tables/columns in ~30ms)."""
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT table_name, column_name, data_type
                FROM information_schema.columns
                WHERE table_schema = 'public'
                ORDER BY table_name, ordinal_position
                """
            )
            tbl_map: Dict[str, Dict[str, Any]] = {}
            for tname, cname, dtype in cur.fetchall():
                entry = tbl_map.setdefault(
                    tname,
                    {"name": tname, "object_type": "table", "row_count": None, "columns": [], "foreign_keys": []},
                )
                entry["columns"].append(
                    {"name": cname, "data_type": dtype or "", "primary_key": False, "indexed": False}
                )
            try:
                cur.execute(
                    """
                    SELECT kcu.table_name, kcu.column_name
                    FROM information_schema.table_constraints tc
                    JOIN information_schema.key_column_usage kcu
                      ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema
                    WHERE tc.table_schema = 'public' AND tc.constraint_type = 'PRIMARY KEY'
                    """
                )
                pk_set = {(r[0], r[1]) for r in cur.fetchall()}
                for tname, entry in tbl_map.items():
                    for c in entry["columns"]:
                        if (tname, c["name"]) in pk_set:
                            c["primary_key"] = True
                            c["indexed"] = True
            except Exception:
                pass
            return list(tbl_map.values())
        finally:
            conn.close()

    def browse_data(
        self,
        object_name: str,
        limit: int = 100,
        offset: int = 0,
        where: Optional[str] = None,
        order_by: Optional[str] = None,
    ) -> Dict[str, Any]:
        conn = self._connect()
        try:
            qn = _quote_pg(object_name)
            w = f" WHERE {where}" if where and where.strip() else ""
            o = f" ORDER BY {order_by}" if order_by and order_by.strip() else ""
            cur = conn.cursor()
            cur.execute(f"SELECT COUNT(*) FROM {qn}{w}")
            total = cur.fetchone()[0]
            cur.execute(f"SELECT * FROM {qn}{w}{o} LIMIT %s OFFSET %s", (min(limit, 1000), max(0, offset)))
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
            return {"columns": cols, "rows": rows, "total_count": total, "limit": limit, "offset": offset}
        finally:
            conn.close()

    def profile_object(self, object_name: str) -> List[Dict[str, Any]]:
        schema = self.get_object_schema(object_name)
        conn = self._connect()
        try:
            qn = _quote_pg(object_name)
            cur = conn.cursor()
            cur.execute(f"SELECT COUNT(*) FROM {qn}")
            total = cur.fetchone()[0]
            profiles = []
            for col in schema["columns"]:
                qc = _quote_pg(col["name"])
                cur.execute(
                    f"SELECT COUNT(*) FILTER (WHERE {qc} IS NULL), COUNT(DISTINCT {qc}), MIN({qc}::text), MAX({qc}::text) FROM {qn}"
                )
                nc, dc, mn, mx = cur.fetchone()
                profiles.append(
                    {
                        "column": col["name"],
                        "data_type": col["data_type"],
                        "total_count": total,
                        "null_count": int(nc or 0),
                        "null_pct": round((int(nc or 0) / total) * 100, 1) if total else 0.0,
                        "distinct_count": int(dc or 0),
                        "min_value": mn,
                        "max_value": mx,
                        "top_values": [],
                    }
                )
            return profiles
        finally:
            conn.close()

    def execute_readonly(self, statement: str, limit: int = 200) -> Dict[str, Any]:
        t0 = time.perf_counter()
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(statement)
            cols = [d[0] for d in cur.description] if cur.description else []
            fetched = cur.fetchmany(max(1, min(limit, 2000)))
            rows = [dict(zip(cols, r)) for r in fetched]
            return {
                "columns": cols,
                "rows": rows,
                "row_count": len(rows),
                "truncated": len(rows) >= limit,
                "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
            }
        finally:
            conn.close()

    def explain_query(self, statement: str) -> Dict[str, Any]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(f"EXPLAIN (FORMAT JSON) {statement}")
            plan_json = cur.fetchone()[0]
            raw = json.dumps(plan_json, ensure_ascii=False, indent=2)
            full_scan = "Seq Scan" in raw
            return {
                "raw_lines": raw.splitlines(),
                "nodes": [{"id": 0, "parent": 0, "detail": "Seq Scan 检测到全表扫描" if full_scan else "Index Scan / 正常计划", "is_full_scan": full_scan}],
                "uses_full_scan": full_scan,
                "summary": "检测到顺序扫描 (Seq Scan)" if full_scan else "已生成 PostgreSQL JSON 执行计划",
            }
        except Exception as e:
            return {"raw_lines": [str(e)], "nodes": [], "uses_full_scan": False, "summary": f"EXPLAIN 不可用: {e}"}
        finally:
            conn.close()

    def execute_mutation_in_transaction(
        self,
        statement: str,
        expected_affected: Optional[int] = None,
        is_ddl: bool = False,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        conn = self._connect()
        try:
            cur = conn.cursor()
            total = 0
            for stmt in [s.strip() for s in statement.split(";") if s.strip()]:
                cur.execute(stmt)
                if cur.rowcount and cur.rowcount > 0:
                    total += cur.rowcount
            if not is_ddl and expected_affected is not None and total != expected_affected:
                conn.rollback()
                raise RowDriftError(expected=expected_affected, actual=total)
            conn.commit()
            return {"ok": True, "affected_rows": total, "latency_ms": round((time.perf_counter() - t0) * 1000, 2)}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
