"""Apache Doris (and StarRocks) connector over MySQL wire protocol (pymysql, default port 9030)."""

import time
from typing import Any, Dict, List, Optional

from app.connectors.mysql_connector import MySQLConnector, _quote_bt

_DORIS_SYSTEM_DBS = {"__internal_schema", "information_schema", "mysql", "performance_schema", "sys"}


class DorisConnector(MySQLConnector):
    def _connect(self):
        try:
            import pymysql
            import pymysql.cursors

            return pymysql.connect(
                host=self.conn.get("host") or "127.0.0.1",
                port=int(self.conn.get("port") or 9030),
                user=self.conn.get("username") or "root",
                password=self.conn.get("password") or "",
                database=self.conn.get("database_name") or None,
                charset="utf8mb4",
                cursorclass=pymysql.cursors.DictCursor,
                connect_timeout=8,
                read_timeout=30,
                autocommit=True,
            )
        except ImportError as e:
            raise RuntimeError("请安装 pymysql 以连接 Apache Doris") from e

    def test_connection(self) -> Dict[str, Any]:
        t0 = time.perf_counter()
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT VERSION() AS v")
                ver = str((cur.fetchone() or {}).get("v") or "Apache Doris")
            return {
                "ok": True,
                "server_version": f"Apache Doris ({ver})",
                "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
                "message": "连接成功 (MySQL 协议 9030)",
            }
        finally:
            conn.close()

    def list_databases(self) -> List[str]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SHOW DATABASES")
                out = []
                for r in cur.fetchall():
                    name = str(next(iter(r.values())))
                    if name.lower() not in _DORIS_SYSTEM_DBS:
                        out.append(name)
                return out
        finally:
            conn.close()

    def explain_query(self, statement: str) -> Dict[str, Any]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(f"EXPLAIN {statement}")
                lines = [str(next(iter(r.values()))) for r in cur.fetchall()]
            nodes = [
                {
                    "id": idx,
                    "parent": 0,
                    "detail": ln,
                    "is_full_scan": ("OlapScanNode" in ln and "rollup: " not in ln.lower()),
                }
                for idx, ln in enumerate(lines[:60])
            ]
            return {
                "raw_lines": lines[:80],
                "nodes": nodes,
                "uses_full_scan": False,
                "summary": f"Apache Doris 执行计划已生成（共 {len(lines)} 行）",
            }
        finally:
            conn.close()
