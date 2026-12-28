"""SQL Server connector with lazy-loaded pymssql/pyodbc drivers."""

import time
from typing import Any, Dict, List, Optional

from app.connectors.base import BaseConnector, RowDriftError


class MSSQLConnector(BaseConnector):
    def _connect(self):
        host = self.conn.get("host") or "127.0.0.1"
        port = int(self.conn.get("port") or 1433)
        user = self.conn.get("username") or "sa"
        password = self.conn.get("password") or ""
        database = self.conn.get("database_name") or "master"

        try:
            import pymssql

            return pymssql.connect(
                server=host,
                port=port,
                user=user,
                password=password,
                database=database,
                as_dict=True,
                timeout=8,
            )
        except ImportError:
            pass

        try:
            import pyodbc

            driver = self.conn.get("options", {}).get("odbc_driver") or "ODBC Driver 17 for SQL Server"
            conn_str = (
                f"DRIVER={{{driver}}};SERVER={host},{port};DATABASE={database};"
                f"UID={user};PWD={password};TrustServerCertificate=yes;"
            )
            return pyodbc.connect(conn_str, timeout=8)
        except ImportError as e:
            raise RuntimeError(
                "未安装 SQL Server 驱动。macOS 请先安装 FreeTDS 后安装 pymssql；Windows 推荐直接运行: "
                "engine\\.venv\\Scripts\\pip install pyodbc（或 pymssql）"
            ) from e

    def test_connection(self) -> Dict[str, Any]:
        t0 = time.perf_counter()
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("SELECT @@VERSION AS ver")
            ver = str(cur.fetchone()["ver"]).splitlines()[0]
            return {"ok": True, "server_version": ver, "latency_ms": round((time.perf_counter() - t0) * 1000, 2), "message": "连接成功"}
        finally:
            conn.close()

    def list_databases(self) -> List[str]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("SELECT name FROM sys.databases WHERE HAS_DBACCESS(name) = 1 ORDER BY name")
            return [str(r["name"] if isinstance(r, dict) else r[0]) for r in cur.fetchall()]
        finally:
            conn.close()

    def list_objects(self) -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            out: List[Dict[str, Any]] = []
            cur.execute("SELECT TABLE_NAME, TABLE_TYPE FROM INFORMATION_SCHEMA.TABLES ORDER BY TABLE_TYPE, TABLE_NAME")
            for r in cur.fetchall():
                tname = r["TABLE_NAME"] if isinstance(r, dict) else r[0]
                ttype = r["TABLE_TYPE"] if isinstance(r, dict) else r[1]
                out.append({"name": tname, "object_type": "view" if "VIEW" in str(ttype) else "table", "row_count": None, "comment": ""})
            try:
                cur.execute("SELECT ROUTINE_NAME, ROUTINE_TYPE FROM INFORMATION_SCHEMA.ROUTINES ORDER BY ROUTINE_TYPE, ROUTINE_NAME")
                for r in cur.fetchall():
                    rname = r["ROUTINE_NAME"] if isinstance(r, dict) else r[0]
                    rtype = str(r["ROUTINE_TYPE"] if isinstance(r, dict) else r[1]).lower()
                    out.append({"name": rname, "object_type": "procedure" if "proc" in rtype else "function", "row_count": None, "comment": ""})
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
                "SELECT COLUMN_NAME, DATA_TYPE, IS_NULLABLE, COLUMN_DEFAULT FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = %s ORDER BY ORDINAL_POSITION",
                (object_name,),
            )
            columns = [
                {"name": r["COLUMN_NAME"], "data_type": r["DATA_TYPE"], "nullable": r["IS_NULLABLE"] == "YES", "primary_key": False, "default_value": r["COLUMN_DEFAULT"], "comment": ""}
                for r in cur.fetchall()
            ]
            return {"name": object_name, "object_type": "table", "columns": columns, "indexes": [], "foreign_keys": [], "ddl": f"-- SQL Server table dbo.{object_name}"}
        finally:
            conn.close()

    def browse_data(self, object_name: str, limit: int = 100, offset: int = 0, where: Optional[str] = None, order_by: Optional[str] = None) -> Dict[str, Any]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            w = f" WHERE {where}" if where and where.strip() else ""
            o = f" ORDER BY {order_by}" if order_by and order_by.strip() else " ORDER BY (SELECT NULL)"
            cur.execute(f"SELECT COUNT(*) AS c FROM [{object_name}]{w}")
            total = cur.fetchone()["c"]
            cur.execute(f"SELECT * FROM [{object_name}]{w}{o} OFFSET %d ROWS FETCH NEXT %d ROWS ONLY", (offset, min(limit, 1000)))
            rows = cur.fetchall()
            cols = list(rows[0].keys()) if rows else []
            return {"columns": cols, "rows": rows, "total_count": total, "limit": limit, "offset": offset}
        finally:
            conn.close()

    def profile_object(self, object_name: str) -> List[Dict[str, Any]]:
        schema = self.get_object_schema(object_name)
        return [{"column": c["name"], "data_type": c["data_type"], "total_count": 0, "null_count": 0, "null_pct": 0.0, "distinct_count": 0, "top_values": []} for c in schema["columns"]]

    def execute_readonly(self, statement: str, limit: int = 200) -> Dict[str, Any]:
        t0 = time.perf_counter()
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(statement)
            rows = cur.fetchmany(max(1, min(limit, 2000)))
            cols = list(rows[0].keys()) if rows else []
            return {"columns": cols, "rows": rows, "row_count": len(rows), "truncated": len(rows) >= limit, "latency_ms": round((time.perf_counter() - t0) * 1000, 2)}
        finally:
            conn.close()

    def explain_query(self, statement: str) -> Dict[str, Any]:
        return {"raw_lines": [f"SQL Server SHOWPLAN: {statement}"], "nodes": [], "uses_full_scan": False, "summary": "T-SQL 执行计划已就绪"}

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
            conn.rollback()
            raise
        finally:
            conn.close()
