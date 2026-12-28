"""Oracle connector using python-oracledb Thin Mode (no Instant Client required)."""

import time
from typing import Any, Dict, List, Optional

from app.connectors.base import BaseConnector, RowDriftError


class OracleConnector(BaseConnector):
    def _connect(self):
        import oracledb

        host = self.conn.get("host") or "127.0.0.1"
        port = int(self.conn.get("port") or 1521)
        service = self.conn.get("database_name") or "ORCL"
        dsn = self.conn.get("uri") or f"{host}:{port}/{service}"
        return oracledb.connect(
            user=self.conn.get("username") or "",
            password=self.conn.get("password") or "",
            dsn=dsn,
        )

    def test_connection(self) -> Dict[str, Any]:
        t0 = time.perf_counter()
        conn = self._connect()
        try:
            return {
                "ok": True,
                "server_version": f"Oracle {conn.version}",
                "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
                "message": "连接成功 (Thin Mode)",
            }
        finally:
            conn.close()

    def list_databases(self) -> List[str]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("SELECT DISTINCT owner FROM all_tables ORDER BY owner")
            owners = [str(r[0]) for r in cur.fetchall()]
            return owners or [self.conn.get("username") or self.conn.get("database_name") or "ORCL"]
        finally:
            conn.close()

    def list_objects(self) -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("SELECT table_name, num_rows FROM user_tables ORDER BY table_name")
            out = [
                {"name": r[0], "object_type": "table", "row_count": r[1], "comment": ""}
                for r in cur.fetchall()
            ]
            cur.execute("SELECT view_name FROM user_views ORDER BY view_name")
            out.extend([{"name": r[0], "object_type": "view", "row_count": None, "comment": ""} for r in cur.fetchall()])
            try:
                cur.execute(
                    "SELECT object_name, object_type FROM user_objects WHERE object_type IN ('FUNCTION', 'PROCEDURE', 'TRIGGER') ORDER BY object_type, object_name"
                )
                for r in cur.fetchall():
                    out.append({"name": r[0], "object_type": str(r[1]).lower(), "row_count": None, "comment": ""})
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
                SELECT column_name, data_type, data_length, nullable, data_default
                FROM user_tab_columns
                WHERE table_name = UPPER(:tbl)
                ORDER BY column_id
                """,
                {"tbl": object_name},
            )
            columns = [
                {
                    "name": r[0],
                    "data_type": f"{r[1]}({r[2]})" if r[2] else r[1],
                    "nullable": r[3] == "Y",
                    "primary_key": False,
                    "default_value": str(r[4]) if r[4] is not None else None,
                    "comment": "",
                }
                for r in cur.fetchall()
            ]
            return {
                "name": object_name,
                "object_type": "table",
                "columns": columns,
                "indexes": [],
                "foreign_keys": [],
                "ddl": f"-- Oracle object {object_name.upper()}",
            }
        finally:
            conn.close()

    def browse_data(self, object_name: str, limit: int = 100, offset: int = 0, where: Optional[str] = None, order_by: Optional[str] = None) -> Dict[str, Any]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            w = f" WHERE {where}" if where and where.strip() else ""
            o = f" ORDER BY {order_by}" if order_by and order_by.strip() else ""
            cur.execute(f'SELECT COUNT(*) FROM "{object_name.upper()}"{w}')
            total = cur.fetchone()[0]
            cur.execute(f'SELECT * FROM "{object_name.upper()}"{w}{o} OFFSET :off ROWS FETCH NEXT :lim ROWS ONLY', {"off": offset, "lim": min(limit, 1000)})
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
            return {"columns": cols, "rows": rows, "total_count": total, "limit": limit, "offset": offset}
        finally:
            conn.close()

    def profile_object(self, object_name: str) -> List[Dict[str, Any]]:
        schema = self.get_object_schema(object_name)
        return [
            {
                "column": c["name"],
                "data_type": c["data_type"],
                "total_count": 0,
                "null_count": 0,
                "null_pct": 0.0,
                "distinct_count": 0,
                "top_values": [],
            }
            for c in schema["columns"]
        ]

    def execute_readonly(self, statement: str, limit: int = 200) -> Dict[str, Any]:
        t0 = time.perf_counter()
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(statement)
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = [dict(zip(cols, r)) for r in cur.fetchmany(max(1, min(limit, 2000)))]
            return {"columns": cols, "rows": rows, "row_count": len(rows), "truncated": len(rows) >= limit, "latency_ms": round((time.perf_counter() - t0) * 1000, 2)}
        finally:
            conn.close()

    def explain_query(self, statement: str) -> Dict[str, Any]:
        return {"raw_lines": [f"Oracle EXPLAIN PLAN 待连接实例执行: {statement}"], "nodes": [], "uses_full_scan": False, "summary": "Oracle Thin Mode 已就绪"}

    def execute_mutation_in_transaction(self, statement: str, expected_affected: Optional[int] = None, is_ddl: bool = False) -> Dict[str, Any]:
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
            if not is_ddl:
                conn.rollback()
            raise
        finally:
            conn.close()
