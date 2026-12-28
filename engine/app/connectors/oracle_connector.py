"""Oracle connector using python-oracledb Thin Mode (no Instant Client required).

Supports multi-owner schemas, tablespace metadata (`TABLESPACE_NAME`), table & column comments
(`ALL_TAB_COMMENTS` / `ALL_COL_COMMENTS`), primary keys, indexes, and foreign keys.
"""

import time
from typing import Any, Dict, List, Optional, Tuple

from app.connectors.base import BaseConnector, RowDriftError

_ORACLE_SYSTEM_OWNERS = (
    "'SYS','SYSTEM','OUTLN','DBSNMP','WMSYS','EXFSYS','CTXSYS','XDB','ANONYMOUS',"
    "'MDSYS','ORDDATA','ORDSYS','SI_INFORMTN_SCHEMA','OLAPSYS','MDDATA','SPATIAL_WFS_ADMIN_USR',"
    "'SPATIAL_CSW_ADMIN_USR','SYSMAN','MGMT_VIEW','FLOWS_FILES','APEX_PUBLIC_USER','DIP','ORACLE_OCM',"
    "'XS$NULL','GSMADMIN_INTERNAL','LBACSYS','OJVMSYS','AUDSYS','DBSFWUSER','REMOTE_SCHEDULER_AGENT',"
    "'SYSBACKUP','SYSDG','SYSKM','SYSRAC','SYS$UMF','DVSYS','DVF','GGSYS'"
)


def _split_oracle_name(object_name: str, default_owner: str) -> Tuple[str, str]:
    raw = (object_name or "").strip()
    if "." in raw:
        owner, tbl = raw.split(".", 1)
        return owner.strip().strip('"').upper(), tbl.strip().strip('"').upper()
    return default_owner.upper(), raw.strip('"').upper()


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

    def _active_owner(self) -> str:
        # In Oracle, users often switch owner/schema via the database selector or default to login username
        return (self.conn.get("username") or self.conn.get("database_name") or "SYSTEM").upper()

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
        """List accessible user schemas (owners) plus tablespaces summary."""
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                f"SELECT DISTINCT owner FROM all_tables WHERE owner NOT IN ({_ORACLE_SYSTEM_OWNERS}) ORDER BY owner"
            )
            owners = [str(r[0]) for r in cur.fetchall()]
            return owners or [self._active_owner()]
        finally:
            conn.close()

    def list_objects(self) -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            out: List[Dict[str, Any]] = []
            # User tables with tablespace_name and table comments
            cur.execute(
                """
                SELECT t.table_name, t.tablespace_name, t.num_rows, COALESCE(c.comments, '')
                FROM user_tables t
                LEFT JOIN user_tab_comments c ON c.table_name = t.table_name AND c.table_type = 'TABLE'
                ORDER BY t.tablespace_name, t.table_name
                """
            )
            for tname, ts_name, num_rows, comment in cur.fetchall():
                out.append(
                    {
                        "name": str(tname),
                        "object_type": "table",
                        "tablespace": str(ts_name or ""),
                        "row_count": num_rows,
                        "comment": str(comment or "").strip(),
                    }
                )
            cur.execute(
                """
                SELECT v.view_name, COALESCE(c.comments, '')
                FROM user_views v
                LEFT JOIN user_tab_comments c ON c.table_name = v.view_name AND c.table_type = 'VIEW'
                ORDER BY v.view_name
                """
            )
            for vname, comment in cur.fetchall():
                out.append(
                    {
                        "name": str(vname),
                        "object_type": "view",
                        "row_count": None,
                        "comment": str(comment or "").strip(),
                    }
                )
            try:
                cur.execute(
                    "SELECT object_name, object_type FROM user_objects WHERE object_type IN ('FUNCTION', 'PROCEDURE', 'TRIGGER') ORDER BY object_type, object_name"
                )
                for r in cur.fetchall():
                    out.append({"name": str(r[0]), "object_type": str(r[1]).lower(), "row_count": None, "comment": ""})
            except Exception:
                pass
            return out
        finally:
            conn.close()

    def get_object_schema(self, object_name: str) -> Dict[str, Any]:
        owner, tbl = _split_oracle_name(object_name, self._active_owner())
        conn = self._connect()
        try:
            cur = conn.cursor()
            # Table comment & tablespace
            table_comment = ""
            tablespace = ""
            try:
                cur.execute(
                    """
                    SELECT t.tablespace_name, COALESCE(c.comments, '')
                    FROM all_tables t
                    LEFT JOIN all_tab_comments c ON c.owner = t.owner AND c.table_name = t.table_name
                    WHERE t.owner = :own AND t.table_name = :tbl
                    """,
                    {"own": owner, "tbl": tbl},
                )
                row = cur.fetchone()
                if row:
                    tablespace = str(row[0] or "")
                    table_comment = str(row[1] or "").strip()
            except Exception:
                pass

            # Columns + real column comments
            cur.execute(
                """
                SELECT
                    tc.column_name,
                    tc.data_type,
                    tc.data_length,
                    tc.nullable,
                    tc.data_default,
                    COALESCE(cc.comments, '')
                FROM all_tab_columns tc
                LEFT JOIN all_col_comments cc
                  ON cc.owner = tc.owner AND cc.table_name = tc.table_name AND cc.column_name = tc.column_name
                WHERE tc.owner = :own AND tc.table_name = :tbl
                ORDER BY tc.column_id
                """,
                {"own": owner, "tbl": tbl},
            )
            columns = [
                {
                    "name": str(r[0]),
                    "data_type": f"{r[1]}({r[2]})" if r[2] else str(r[1]),
                    "nullable": r[3] == "Y",
                    "primary_key": False,
                    "default_value": str(r[4]).strip() if r[4] is not None else None,
                    "comment": str(r[5] or "").strip(),
                }
                for r in cur.fetchall()
            ]

            # Primary keys
            pks = set()
            try:
                cur.execute(
                    """
                    SELECT cols.column_name
                    FROM all_constraints cons
                    JOIN all_cons_columns cols
                      ON cons.owner = cols.owner AND cons.constraint_name = cols.constraint_name
                    WHERE cons.owner = :own AND cons.table_name = :tbl AND cons.constraint_type = 'P'
                    """,
                    {"own": owner, "tbl": tbl},
                )
                pks = {str(r[0]) for r in cur.fetchall()}
            except Exception:
                pass
            for c in columns:
                c["primary_key"] = c["name"] in pks

            # Indexes
            indexes: List[Dict[str, Any]] = []
            try:
                cur.execute(
                    """
                    SELECT i.index_name, i.uniqueness, ic.column_name
                    FROM all_indexes i
                    JOIN all_ind_columns ic ON i.owner = ic.index_owner AND i.index_name = ic.index_name
                    WHERE i.table_owner = :own AND i.table_name = :tbl
                    ORDER BY i.index_name, ic.column_position
                    """,
                    {"own": owner, "tbl": tbl},
                )
                idx_map: Dict[str, Dict[str, Any]] = {}
                for iname, uniq, cname in cur.fetchall():
                    entry = idx_map.setdefault(str(iname), {"name": str(iname), "columns": [], "unique": uniq == "UNIQUE"})
                    entry["columns"].append(str(cname))
                indexes = list(idx_map.values())
            except Exception:
                pass

            # Foreign keys
            foreign_keys: List[Dict[str, Any]] = []
            try:
                cur.execute(
                    """
                    SELECT a.column_name, r_cons.table_name, b.column_name
                    FROM all_constraints cons
                    JOIN all_cons_columns a ON cons.owner = a.owner AND cons.constraint_name = a.constraint_name
                    JOIN all_constraints r_cons ON cons.r_owner = r_cons.owner AND cons.r_constraint_name = r_cons.constraint_name
                    JOIN all_cons_columns b ON r_cons.owner = b.owner AND r_cons.constraint_name = b.constraint_name AND a.position = b.position
                    WHERE cons.owner = :own AND cons.table_name = :tbl AND cons.constraint_type = 'R'
                    """,
                    {"own": owner, "tbl": tbl},
                )
                for fcol, ttbl, tcol in cur.fetchall():
                    foreign_keys.append({"from_column": str(fcol), "to_table": str(ttbl), "to_column": str(tcol)})
            except Exception:
                pass

            ts_note = f" | TABLESPACE: {tablespace}" if tablespace else ""
            cmt_note = f"\n-- 注释: {table_comment}" if table_comment else ""
            return {
                "name": object_name,
                "schema": owner,
                "tablespace": tablespace,
                "object_type": "table",
                "comment": table_comment,
                "columns": columns,
                "indexes": indexes,
                "foreign_keys": foreign_keys,
                "ddl": f"-- Oracle object {owner}.{tbl}{ts_note}{cmt_note}",
            }
        finally:
            conn.close()

    def get_bulk_autocomplete_meta(self) -> List[Dict[str, Any]]:
        """Single-connection bulk schema load for Oracle (all user tables/columns/comments)."""
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT tc.table_name, tc.column_name, tc.data_type, COALESCE(cc.comments, '')
                FROM user_tab_columns tc
                LEFT JOIN user_col_comments cc
                  ON cc.table_name = tc.table_name AND cc.column_name = tc.column_name
                ORDER BY tc.table_name, tc.column_id
                """
            )
            tbl_map: Dict[str, Dict[str, Any]] = {}
            for tname, cname, dtype, cmt in cur.fetchall():
                entry = tbl_map.setdefault(
                    str(tname),
                    {"name": str(tname), "object_type": "table", "row_count": None, "columns": [], "foreign_keys": []},
                )
                entry["columns"].append(
                    {
                        "name": str(cname),
                        "data_type": str(dtype or ""),
                        "comment": str(cmt or "").strip(),
                        "primary_key": False,
                        "indexed": False,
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
        owner, tbl = _split_oracle_name(object_name, self._active_owner())
        qname = f'"{owner}"."{tbl}"'
        conn = self._connect()
        try:
            cur = conn.cursor()
            w = f" WHERE {where}" if where and where.strip() else ""
            o = f" ORDER BY {order_by}" if order_by and order_by.strip() else ""
            cur.execute(f"SELECT COUNT(*) FROM {qname}{w}")
            total = cur.fetchone()[0]
            cur.execute(
                f"SELECT * FROM {qname}{w}{o} OFFSET :off ROWS FETCH NEXT :lim ROWS ONLY",
                {"off": offset, "lim": min(limit, 1000)},
            )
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
        return {
            "raw_lines": [f"Oracle EXPLAIN PLAN 待连接实例执行: {statement}"],
            "nodes": [],
            "uses_full_scan": False,
            "summary": "Oracle Thin Mode 已就绪",
        }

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
