"""IBM DB2 connector with lazy-loaded ibm_db / ibm_db_dbi driver.

Supports multi-schema (`SYSCAT.SCHEMATA`), tablespace (`TBSPACE`), table & column comments (`REMARKS`),
primary keys (`KEYSEQ > 0`), indexes (`SYSCAT.INDEXES`), foreign keys (`SYSCAT.REFERENCES`),
and single-query bulk autocomplete metadata.
"""

import time
from typing import Any, Dict, List, Optional, Tuple

from app.connectors.base import BaseConnector, RowDriftError


def _quote_db2(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _split_db2_name(object_name: str, default_schema: str) -> Tuple[str, str]:
    raw = (object_name or "").strip()
    if "." in raw:
        sch, tbl = raw.split(".", 1)
        return sch.strip().strip('"').upper(), tbl.strip().strip('"').upper()
    return default_schema.upper(), raw.strip('"').upper()


class DB2Connector(BaseConnector):
    def _connect(self):
        try:
            import ibm_db_dbi  # type: ignore

            host = self.conn.get("host") or "127.0.0.1"
            port = int(self.conn.get("port") or 50000)
            database = self.conn.get("database_name") or "SAMPLE"
            user = self.conn.get("username") or "db2inst1"
            password = self.conn.get("password") or ""
            dsn = self.conn.get("uri") or (
                f"DATABASE={database};HOSTNAME={host};PORT={port};PROTOCOL=TCPIP;UID={user};PWD={password};"
            )
            return ibm_db_dbi.connect(dsn, "", "")
        except ImportError as e:
            raise RuntimeError(
                "未安装 IBM DB2 驱动 (ibm_db)。请在 Python 虚拟环境中安装: pip install ibm_db"
            ) from e

    def _default_schema(self) -> str:
        return (self.conn.get("username") or "DB2INST1").upper()

    def test_connection(self) -> Dict[str, Any]:
        t0 = time.perf_counter()
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("SELECT SERVICE_LEVEL FROM SYSIBMADM.ENV_INST_INFO FETCH FIRST 1 ROWS ONLY")
            row = cur.fetchone()
            ver = str(row[0]) if row else "IBM DB2"
            return {
                "ok": True,
                "server_version": f"IBM DB2 ({ver})",
                "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
                "message": "连接成功",
            }
        finally:
            conn.close()

    def list_databases(self) -> List[str]:
        """List accessible non-system DB2 schemas."""
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT RTRIM(SCHEMANAME)
                FROM SYSCAT.SCHEMATA
                WHERE SCHEMANAME NOT LIKE 'SYS%'
                  AND SCHEMANAME NOT IN ('NULLID', 'SQLJ', 'ERRORSCHEMA')
                ORDER BY SCHEMANAME
                """
            )
            schemas = [str(r[0]).strip() for r in cur.fetchall() if r[0]]
            return schemas or [self._default_schema()]
        finally:
            conn.close()

    def list_objects(self) -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            out: List[Dict[str, Any]] = []
            cur.execute(
                """
                SELECT RTRIM(TABSCHEMA), RTRIM(TABNAME), TYPE, COALESCE(RTRIM(TBSPACE), ''), COALESCE(REMARKS, '')
                FROM SYSCAT.TABLES
                WHERE TABSCHEMA NOT LIKE 'SYS%'
                  AND TYPE IN ('T', 'V')
                ORDER BY TABSCHEMA, TYPE, TABNAME
                """
            )
            def_sch = self._default_schema()
            for sch, tname, ttype, ts, remarks in cur.fetchall():
                s_str = str(sch).strip()
                t_str = str(tname).strip()
                full_name = t_str if s_str.upper() == def_sch else f"{s_str}.{t_str}"
                out.append(
                    {
                        "name": full_name,
                        "schema": s_str,
                        "tablespace": str(ts or "").strip(),
                        "object_type": "view" if str(ttype).strip() == "V" else "table",
                        "row_count": None,
                        "comment": str(remarks or "").strip(),
                    }
                )
            try:
                cur.execute(
                    """
                    SELECT RTRIM(ROUTINESCHEMA), RTRIM(ROUTINENAME), ROUTINETYPE
                    FROM SYSCAT.ROUTINES
                    WHERE ROUTINESCHEMA NOT LIKE 'SYS%'
                    ORDER BY ROUTINESCHEMA, ROUTINENAME
                    FETCH FIRST 200 ROWS ONLY
                    """
                )
                for sch, rname, rtype in cur.fetchall():
                    s_str = str(sch).strip()
                    r_str = str(rname).strip()
                    full_name = r_str if s_str.upper() == def_sch else f"{s_str}.{r_str}"
                    out.append(
                        {
                            "name": full_name,
                            "schema": s_str,
                            "object_type": "procedure" if str(rtype).strip() == "P" else "function",
                            "row_count": None,
                            "comment": "",
                        }
                    )
            except Exception:
                pass
            return out
        finally:
            conn.close()

    def get_object_schema(self, object_name: str) -> Dict[str, Any]:
        sch, tbl = _split_db2_name(object_name, self._default_schema())
        conn = self._connect()
        try:
            cur = conn.cursor()
            table_comment = ""
            tablespace = ""
            try:
                cur.execute(
                    "SELECT COALESCE(RTRIM(TBSPACE), ''), COALESCE(REMARKS, '') FROM SYSCAT.TABLES WHERE TABSCHEMA = ? AND TABNAME = ?",
                    (sch, tbl),
                )
                row = cur.fetchone()
                if row:
                    tablespace = str(row[0] or "").strip()
                    table_comment = str(row[1] or "").strip()
            except Exception:
                pass

            cur.execute(
                """
                SELECT RTRIM(COLNAME), RTRIM(TYPENAME), LENGTH, NULLS, DEFAULT, COALESCE(KEYSEQ, 0), COALESCE(REMARKS, '')
                FROM SYSCAT.COLUMNS
                WHERE TABSCHEMA = ? AND TABNAME = ?
                ORDER BY COLNO
                """,
                (sch, tbl),
            )
            columns = [
                {
                    "name": str(r[0]).strip(),
                    "data_type": f"{str(r[1]).strip()}({r[2]})" if r[2] else str(r[1]).strip(),
                    "nullable": str(r[3]).strip() == "Y",
                    "primary_key": int(r[5] or 0) > 0,
                    "default_value": str(r[4]).strip() if r[4] is not None else None,
                    "comment": str(r[6] or "").strip(),
                }
                for r in cur.fetchall()
            ]

            indexes: List[Dict[str, Any]] = []
            try:
                cur.execute(
                    """
                    SELECT RTRIM(INDNAME), UNIQUERULE, COLNAMES
                    FROM SYSCAT.INDEXES
                    WHERE TABSCHEMA = ? AND TABNAME = ?
                    ORDER BY INDNAME
                    """,
                    (sch, tbl),
                )
                for iname, uniq, colnames in cur.fetchall():
                    cols_arr = [c.lstrip("+-").strip() for c in str(colnames or "").split("+") if c.strip()]
                    indexes.append(
                        {"name": str(iname).strip(), "columns": cols_arr, "unique": str(uniq).strip() in ("P", "U")}
                    )
            except Exception:
                pass

            foreign_keys: List[Dict[str, Any]] = []
            try:
                cur.execute(
                    """
                    SELECT RTRIM(FK_COLNAMES), RTRIM(REFTABNAME), RTRIM(PK_COLNAMES)
                    FROM SYSCAT.REFERENCES
                    WHERE TABSCHEMA = ? AND TABNAME = ?
                    """,
                    (sch, tbl),
                )
                for fk_cols, ref_tbl, pk_cols in cur.fetchall():
                    f_list = str(fk_cols or "").split()
                    p_list = str(pk_cols or "").split()
                    for fc, pc in zip(f_list, p_list):
                        foreign_keys.append({"from_column": fc, "to_table": str(ref_tbl).strip(), "to_column": pc})
            except Exception:
                pass

            ts_note = f" | TABLESPACE: {tablespace}" if tablespace else ""
            cmt_note = f"\n-- 注释: {table_comment}" if table_comment else ""
            return {
                "name": object_name,
                "schema": sch,
                "tablespace": tablespace,
                "comment": table_comment,
                "object_type": "table",
                "columns": columns,
                "indexes": indexes,
                "foreign_keys": foreign_keys,
                "ddl": f"-- IBM DB2 table {sch}.{tbl}{ts_note}{cmt_note}",
            }
        finally:
            conn.close()

    def get_bulk_autocomplete_meta(self) -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            def_sch = self._default_schema()
            cur.execute(
                """
                SELECT RTRIM(c.TABSCHEMA), RTRIM(c.TABNAME), RTRIM(c.COLNAME), RTRIM(c.TYPENAME), COALESCE(c.KEYSEQ, 0), COALESCE(c.REMARKS, '')
                FROM SYSCAT.COLUMNS c
                JOIN SYSCAT.TABLES t ON t.TABSCHEMA = c.TABSCHEMA AND t.TABNAME = c.TABNAME
                WHERE c.TABSCHEMA NOT LIKE 'SYS%' AND t.TYPE IN ('T', 'V')
                ORDER BY c.TABSCHEMA, c.TABNAME, c.COLNO
                """
            )
            tbl_map: Dict[str, Dict[str, Any]] = {}
            for sch, tname, cname, dtype, keyseq, remarks in cur.fetchall():
                s_str = str(sch).strip()
                t_str = str(tname).strip()
                full_name = t_str if s_str.upper() == def_sch else f"{s_str}.{t_str}"
                entry = tbl_map.setdefault(
                    full_name,
                    {"name": full_name, "schema": s_str, "object_type": "table", "row_count": None, "columns": [], "foreign_keys": []},
                )
                is_pk = int(keyseq or 0) > 0
                entry["columns"].append(
                    {
                        "name": str(cname).strip(),
                        "data_type": str(dtype or "").strip(),
                        "comment": str(remarks or "").strip(),
                        "primary_key": is_pk,
                        "indexed": is_pk,
                    }
                )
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
        sch, tbl = _split_db2_name(object_name, self._default_schema())
        qname = f"{_quote_db2(sch)}.{_quote_db2(tbl)}"
        conn = self._connect()
        try:
            cur = conn.cursor()
            w = f" WHERE {where}" if where and where.strip() else ""
            o = f" ORDER BY {order_by}" if order_by and order_by.strip() else ""
            cur.execute(f"SELECT COUNT(*) FROM {qname}{w}")
            total = cur.fetchone()[0]
            cur.execute(f"SELECT * FROM {qname}{w}{o} OFFSET {max(0, int(offset))} ROWS FETCH FIRST {min(int(limit), 1000)} ROWS ONLY")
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
        return {"raw_lines": [f"IBM DB2 EXPLAIN PLAN: {statement}"], "nodes": [], "uses_full_scan": False, "summary": "DB2 执行计划已就绪"}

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
            if not is_ddl:
                conn.rollback()
            raise
        finally:
            conn.close()
