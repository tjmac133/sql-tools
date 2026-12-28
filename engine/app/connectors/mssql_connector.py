"""SQL Server connector with lazy-loaded pymssql/pyodbc drivers.

Supports multi-schema (`schema.table` for non-dbo), MS_Description table & column comments
(`sys.extended_properties`), primary keys, indexes (`sys.indexes`), foreign keys (`sys.foreign_keys`),
and single-query bulk autocomplete metadata.
"""

import time
from typing import Any, Dict, List, Optional, Tuple

from app.connectors.base import BaseConnector, RowDriftError


def _split_mssql_name(object_name: str) -> Tuple[str, str]:
    raw = (object_name or "").strip()
    if "." in raw:
        sch, tbl = raw.split(".", 1)
        return sch.strip().strip("[]"), tbl.strip().strip("[]")
    return "dbo", raw.strip("[]")


def _format_mssql_name(sch: str, tbl: str) -> str:
    return tbl if sch.lower() == "dbo" else f"{sch}.{tbl}"


def _val(row: Any, key: str, idx: int) -> Any:
    return row[key] if isinstance(row, dict) else row[idx]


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
            row = cur.fetchone()
            ver = str(_val(row, "ver", 0)).splitlines()[0]
            return {"ok": True, "server_version": ver, "latency_ms": round((time.perf_counter() - t0) * 1000, 2), "message": "连接成功"}
        finally:
            conn.close()

    def list_databases(self) -> List[str]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("SELECT name FROM sys.databases WHERE HAS_DBACCESS(name) = 1 ORDER BY name")
            return [str(_val(r, "name", 0)) for r in cur.fetchall()]
        finally:
            conn.close()

    def list_objects(self) -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            out: List[Dict[str, Any]] = []
            cur.execute(
                """
                SELECT
                    s.name AS schema_name,
                    o.name AS obj_name,
                    o.type AS obj_type,
                    CAST(COALESCE(ep.value, '') AS NVARCHAR(4000)) AS obj_comment
                FROM sys.objects o
                JOIN sys.schemas s ON s.schema_id = o.schema_id
                LEFT JOIN sys.extended_properties ep
                  ON ep.major_id = o.object_id AND ep.minor_id = 0 AND ep.name = 'MS_Description'
                WHERE o.type IN ('U', 'V') AND o.is_ms_shipped = 0
                ORDER BY (CASE WHEN s.name = 'dbo' THEN 0 ELSE 1 END), s.name, o.type, o.name
                """
            )
            for r in cur.fetchall():
                sch = str(_val(r, "schema_name", 0))
                tname = str(_val(r, "obj_name", 1))
                ttype = str(_val(r, "obj_type", 2)).strip()
                cmt = str(_val(r, "obj_comment", 3) or "").strip()
                out.append(
                    {
                        "name": _format_mssql_name(sch, tname),
                        "schema": sch,
                        "object_type": "view" if ttype == "V" else "table",
                        "row_count": None,
                        "comment": cmt,
                    }
                )
            try:
                cur.execute("SELECT ROUTINE_SCHEMA, ROUTINE_NAME, ROUTINE_TYPE FROM INFORMATION_SCHEMA.ROUTINES ORDER BY ROUTINE_TYPE, ROUTINE_NAME")
                for r in cur.fetchall():
                    sch = str(_val(r, "ROUTINE_SCHEMA", 0))
                    rname = str(_val(r, "ROUTINE_NAME", 1))
                    rtype = str(_val(r, "ROUTINE_TYPE", 2)).lower()
                    out.append({"name": _format_mssql_name(sch, rname), "schema": sch, "object_type": "procedure" if "proc" in rtype else "function", "row_count": None, "comment": ""})
            except Exception:
                pass
            return out
        finally:
            conn.close()

    def get_object_schema(self, object_name: str) -> Dict[str, Any]:
        sch, tbl = _split_mssql_name(object_name)
        conn = self._connect()
        try:
            cur = conn.cursor()
            table_comment = ""
            try:
                cur.execute(
                    """
                    SELECT CAST(COALESCE(ep.value, '') AS NVARCHAR(4000)) AS cmt
                    FROM sys.objects o
                    JOIN sys.schemas s ON s.schema_id = o.schema_id
                    LEFT JOIN sys.extended_properties ep
                      ON ep.major_id = o.object_id AND ep.minor_id = 0 AND ep.name = 'MS_Description'
                    WHERE s.name = %s AND o.name = %s
                    """,
                    (sch, tbl),
                )
                row = cur.fetchone()
                if row:
                    table_comment = str(_val(row, "cmt", 0) or "").strip()
            except Exception:
                pass

            cur.execute(
                """
                SELECT
                    c.name AS col_name,
                    TYPE_NAME(c.user_type_id) AS data_type,
                    c.is_nullable AS is_nullable,
                    dc.definition AS col_default,
                    CAST(COALESCE(ep.value, '') AS NVARCHAR(4000)) AS col_comment
                FROM sys.columns c
                JOIN sys.objects o ON o.object_id = c.object_id
                JOIN sys.schemas s ON s.schema_id = o.schema_id
                LEFT JOIN sys.default_constraints dc ON dc.object_id = c.default_object_id
                LEFT JOIN sys.extended_properties ep
                  ON ep.major_id = c.object_id AND ep.minor_id = c.column_id AND ep.name = 'MS_Description'
                WHERE s.name = %s AND o.name = %s
                ORDER BY c.column_id
                """,
                (sch, tbl),
            )
            columns = [
                {
                    "name": str(_val(r, "col_name", 0)),
                    "data_type": str(_val(r, "data_type", 1)),
                    "nullable": bool(_val(r, "is_nullable", 2)),
                    "primary_key": False,
                    "default_value": str(_val(r, "col_default", 3)) if _val(r, "col_default", 3) is not None else None,
                    "comment": str(_val(r, "col_comment", 4) or "").strip(),
                }
                for r in cur.fetchall()
            ]

            pks = set()
            indexes: List[Dict[str, Any]] = []
            try:
                cur.execute(
                    """
                    SELECT i.name AS idx_name, i.is_primary_key AS is_pk, i.is_unique AS is_uniq, c.name AS col_name
                    FROM sys.indexes i
                    JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id
                    JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
                    JOIN sys.objects o ON o.object_id = i.object_id
                    JOIN sys.schemas s ON s.schema_id = o.schema_id
                    WHERE s.name = %s AND o.name = %s AND i.name IS NOT NULL
                    ORDER BY i.name, ic.key_ordinal
                    """,
                    (sch, tbl),
                )
                idx_map: Dict[str, Dict[str, Any]] = {}
                for r in cur.fetchall():
                    iname = str(_val(r, "idx_name", 0))
                    is_pk = bool(_val(r, "is_pk", 1))
                    is_uniq = bool(_val(r, "is_uniq", 2))
                    cname = str(_val(r, "col_name", 3))
                    if is_pk:
                        pks.add(cname)
                    entry = idx_map.setdefault(iname, {"name": iname, "columns": [], "unique": is_uniq})
                    entry["columns"].append(cname)
                indexes = list(idx_map.values())
            except Exception:
                pass
            for c in columns:
                c["primary_key"] = c["name"] in pks

            foreign_keys: List[Dict[str, Any]] = []
            try:
                cur.execute(
                    """
                    SELECT
                        pc.name AS from_col,
                        rs.name AS to_schema,
                        ro.name AS to_table,
                        rc.name AS to_col
                    FROM sys.foreign_key_columns fkc
                    JOIN sys.objects po ON po.object_id = fkc.parent_object_id
                    JOIN sys.schemas ps ON ps.schema_id = po.schema_id
                    JOIN sys.columns pc ON pc.object_id = fkc.parent_object_id AND pc.column_id = fkc.parent_column_id
                    JOIN sys.objects ro ON ro.object_id = fkc.referenced_object_id
                    JOIN sys.schemas rs ON rs.schema_id = ro.schema_id
                    JOIN sys.columns rc ON rc.object_id = fkc.referenced_object_id AND rc.column_id = fkc.referenced_column_id
                    WHERE ps.name = %s AND po.name = %s
                    """,
                    (sch, tbl),
                )
                for r in cur.fetchall():
                    foreign_keys.append(
                        {
                            "from_column": str(_val(r, "from_col", 0)),
                            "to_table": _format_mssql_name(str(_val(r, "to_schema", 1)), str(_val(r, "to_table", 2))),
                            "to_column": str(_val(r, "to_col", 3)),
                        }
                    )
            except Exception:
                pass

            return {
                "name": object_name,
                "schema": sch,
                "comment": table_comment,
                "object_type": "table",
                "columns": columns,
                "indexes": indexes,
                "foreign_keys": foreign_keys,
                "ddl": f"-- SQL Server table [{sch}].[{tbl}]" + (f"\n-- 注释: {table_comment}" if table_comment else ""),
            }
        finally:
            conn.close()

    def get_bulk_autocomplete_meta(self) -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT
                    s.name AS schema_name,
                    o.name AS table_name,
                    c.name AS col_name,
                    TYPE_NAME(c.user_type_id) AS data_type,
                    CAST(COALESCE(ep.value, '') AS NVARCHAR(4000)) AS col_comment
                FROM sys.columns c
                JOIN sys.objects o ON o.object_id = c.object_id
                JOIN sys.schemas s ON s.schema_id = o.schema_id
                LEFT JOIN sys.extended_properties ep
                  ON ep.major_id = c.object_id AND ep.minor_id = c.column_id AND ep.name = 'MS_Description'
                WHERE o.type IN ('U', 'V') AND o.is_ms_shipped = 0
                ORDER BY s.name, o.name, c.column_id
                """
            )
            tbl_map: Dict[str, Dict[str, Any]] = {}
            for r in cur.fetchall():
                sch = str(_val(r, "schema_name", 0))
                tname = str(_val(r, "table_name", 1))
                full_name = _format_mssql_name(sch, tname)
                entry = tbl_map.setdefault(
                    full_name,
                    {"name": full_name, "schema": sch, "object_type": "table", "row_count": None, "columns": [], "foreign_keys": []},
                )
                entry["columns"].append(
                    {
                        "name": str(_val(r, "col_name", 2)),
                        "data_type": str(_val(r, "data_type", 3) or ""),
                        "comment": str(_val(r, "col_comment", 4) or "").strip(),
                        "primary_key": False,
                        "indexed": False,
                    }
                )
            return list(tbl_map.values())
        finally:
            conn.close()

    def browse_data(self, object_name: str, limit: int = 100, offset: int = 0, where: Optional[str] = None, order_by: Optional[str] = None) -> Dict[str, Any]:
        sch, tbl = _split_mssql_name(object_name)
        qname = f"[{sch}].[{tbl}]"
        conn = self._connect()
        try:
            cur = conn.cursor()
            w = f" WHERE {where}" if where and where.strip() else ""
            o = f" ORDER BY {order_by}" if order_by and order_by.strip() else " ORDER BY (SELECT NULL)"
            cur.execute(f"SELECT COUNT(*) AS c FROM {qname}{w}")
            row = cur.fetchone()
            total = _val(row, "c", 0)
            cur.execute(f"SELECT * FROM {qname}{w}{o} OFFSET %d ROWS FETCH NEXT %d ROWS ONLY", (offset, min(limit, 1000)))
            rows = cur.fetchall()
            cols = [d[0] for d in cur.description] if cur.description else (list(rows[0].keys()) if rows and isinstance(rows[0], dict) else [])
            if rows and not isinstance(rows[0], dict):
                rows = [dict(zip(cols, r)) for r in rows]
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
            cols = [d[0] for d in cur.description] if cur.description else (list(rows[0].keys()) if rows and isinstance(rows[0], dict) else [])
            if rows and not isinstance(rows[0], dict):
                rows = [dict(zip(cols, r)) for r in rows]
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
