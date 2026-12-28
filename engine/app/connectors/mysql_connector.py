"""MySQL / MariaDB connector using pure-Python PyMySQL."""

import time
from typing import Any, Dict, List, Optional

from app.connectors.base import BaseConnector, RowDriftError


def _quote_bt(name: str) -> str:
    return "`" + str(name).replace("`", "``") + "`"


class MySQLConnector(BaseConnector):
    def _connect(self):
        import pymysql
        import pymysql.cursors

        return pymysql.connect(
            host=self.conn.get("host") or "127.0.0.1",
            port=int(self.conn.get("port") or 3306),
            user=self.conn.get("username") or "root",
            password=self.conn.get("password") or "",
            database=self.conn.get("database_name") or None,
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=False,
            connect_timeout=8,
        )

    def test_connection(self) -> Dict[str, Any]:
        t0 = time.perf_counter()
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT VERSION() AS ver")
                ver = cur.fetchone()["ver"]
            return {
                "ok": True,
                "server_version": f"MySQL {ver}",
                "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
                "message": "连接成功",
            }
        finally:
            conn.close()

    def list_databases(self) -> List[str]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SHOW DATABASES")
                dbs = [str(next(iter(r.values()))) for r in cur.fetchall()]
                return dbs
        finally:
            conn.close()

    def list_objects(self) -> List[Dict[str, Any]]:
        db = self.conn.get("database_name")
        if not db:
            dbs = [d for d in self.list_databases() if d not in ("information_schema", "performance_schema", "mysql", "sys")]
            db = dbs[0] if dbs else None
        if not db:
            return []
        conn = self._connect()
        try:
            out: List[Dict[str, Any]] = []
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT TABLE_NAME, TABLE_TYPE, TABLE_ROWS, TABLE_COMMENT
                    FROM INFORMATION_SCHEMA.TABLES
                    WHERE TABLE_SCHEMA = %s
                    ORDER BY TABLE_TYPE, TABLE_NAME
                    """,
                    (db,),
                )
                for r in cur.fetchall():
                    out.append(
                        {
                            "name": r["TABLE_NAME"],
                            "object_type": "view" if "VIEW" in str(r["TABLE_TYPE"]) else "table",
                            "row_count": r["TABLE_ROWS"],
                            "comment": r["TABLE_COMMENT"] or "",
                        }
                    )
                # Functions & Stored Procedures
                try:
                    cur.execute(
                        """
                        SELECT ROUTINE_NAME, ROUTINE_TYPE, ROUTINE_COMMENT
                        FROM INFORMATION_SCHEMA.ROUTINES
                        WHERE ROUTINE_SCHEMA = %s
                        ORDER BY ROUTINE_TYPE, ROUTINE_NAME
                        """,
                        (db,),
                    )
                    for r in cur.fetchall():
                        rtype = str(r["ROUTINE_TYPE"]).lower()
                        out.append(
                            {
                                "name": r["ROUTINE_NAME"],
                                "object_type": "function" if rtype == "function" else "procedure",
                                "row_count": None,
                                "comment": r["ROUTINE_COMMENT"] or "",
                            }
                        )
                except Exception:
                    pass
                # Triggers
                try:
                    cur.execute(
                        """
                        SELECT TRIGGER_NAME, EVENT_OBJECT_TABLE
                        FROM INFORMATION_SCHEMA.TRIGGERS
                        WHERE TRIGGER_SCHEMA = %s
                        ORDER BY TRIGGER_NAME
                        """,
                        (db,),
                    )
                    for r in cur.fetchall():
                        out.append(
                            {
                                "name": r["TRIGGER_NAME"],
                                "object_type": "trigger",
                                "row_count": None,
                                "comment": f"表 {r['EVENT_OBJECT_TABLE']} 触发器",
                            }
                        )
                except Exception:
                    pass
            return out
        finally:
            conn.close()

    def get_object_schema(self, object_name: str) -> Dict[str, Any]:
        db = self.conn.get("database_name")
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_KEY, COLUMN_DEFAULT, COLUMN_COMMENT
                    FROM INFORMATION_SCHEMA.COLUMNS
                    WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
                    ORDER BY ORDINAL_POSITION
                    """,
                    (db, object_name),
                )
                columns = [
                    {
                        "name": r["COLUMN_NAME"],
                        "data_type": r["COLUMN_TYPE"],
                        "nullable": r["IS_NULLABLE"] == "YES",
                        "primary_key": r["COLUMN_KEY"] == "PRI",
                        "default_value": r["COLUMN_DEFAULT"],
                        "comment": r["COLUMN_COMMENT"] or "",
                    }
                    for r in cur.fetchall()
                ]
                cur.execute(
                    """
                    SELECT INDEX_NAME, COLUMN_NAME, NON_UNIQUE
                    FROM INFORMATION_SCHEMA.STATISTICS
                    WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
                    ORDER BY INDEX_NAME, SEQ_IN_INDEX
                    """,
                    (db, object_name),
                )
                idx_map: Dict[str, Dict[str, Any]] = {}
                for r in cur.fetchall():
                    entry = idx_map.setdefault(
                        r["INDEX_NAME"],
                        {"name": r["INDEX_NAME"], "columns": [], "unique": r["NON_UNIQUE"] == 0},
                    )
                    entry["columns"].append(r["COLUMN_NAME"])

                cur.execute(
                    """
                    SELECT COLUMN_NAME, REFERENCED_TABLE_NAME, REFERENCED_COLUMN_NAME
                    FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE
                    WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND REFERENCED_TABLE_NAME IS NOT NULL
                    """,
                    (db, object_name),
                )
                fks = [
                    {
                        "from_column": r["COLUMN_NAME"],
                        "to_table": r["REFERENCED_TABLE_NAME"],
                        "to_column": r["REFERENCED_COLUMN_NAME"],
                    }
                    for r in cur.fetchall()
                ]
                try:
                    cur.execute(f"SHOW CREATE TABLE {_quote_bt(db)}.{_quote_bt(object_name)}" if db else f"SHOW CREATE TABLE {_quote_bt(object_name)}")
                    create_row = cur.fetchone() or {}
                    ddl = create_row.get("Create Table") or create_row.get("Create View") or ""
                except Exception:
                    ddl = ""
                    for kw, key in (("FUNCTION", "Create Function"), ("PROCEDURE", "Create Procedure"), ("TRIGGER", "SQL Original Statement")):
                        try:
                            cur.execute(f"SHOW CREATE {kw} {_quote_bt(db)}.{_quote_bt(object_name)}" if db else f"SHOW CREATE {kw} {_quote_bt(object_name)}")
                            r = cur.fetchone() or {}
                            if r.get(key):
                                ddl = str(r.get(key))
                                return {
                                    "name": object_name,
                                    "object_type": kw.lower(),
                                    "columns": [],
                                    "indexes": [],
                                    "foreign_keys": [],
                                    "ddl": ddl,
                                }
                        except Exception:
                            continue
                table_comment = ""
                try:
                    cur.execute(
                        "SELECT TABLE_COMMENT FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s",
                        (db, object_name),
                    )
                    tr = cur.fetchone()
                    if tr:
                        table_comment = str(tr.get("TABLE_COMMENT") or "").strip()
                except Exception:
                    pass
                return {
                    "name": object_name,
                    "object_type": "table",
                    "comment": table_comment,
                    "columns": columns,
                    "indexes": list(idx_map.values()),
                    "foreign_keys": fks,
                    "ddl": ddl,
                }
        finally:
            conn.close()

    def get_bulk_autocomplete_meta(self) -> List[Dict[str, Any]]:
        """Single-connection bulk schema load for MySQL/MariaDB."""
        db = self.conn.get("database_name")
        if not db:
            dbs = [d for d in self.list_databases() if d not in ("information_schema", "performance_schema", "mysql", "sys")]
            db = dbs[0] if dbs else None
        if not db:
            return []
        conn = self._connect()
        try:
            tbl_map: Dict[str, Dict[str, Any]] = {}
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE, COLUMN_KEY
                    FROM INFORMATION_SCHEMA.COLUMNS
                    WHERE TABLE_SCHEMA = %s
                    ORDER BY TABLE_NAME, ORDINAL_POSITION
                    """,
                    (db,),
                )
                for r in cur.fetchall():
                    tname = r["TABLE_NAME"]
                    entry = tbl_map.setdefault(
                        tname,
                        {"name": tname, "object_type": "table", "row_count": None, "columns": [], "foreign_keys": []},
                    )
                    is_pk = r["COLUMN_KEY"] == "PRI"
                    entry["columns"].append(
                        {
                            "name": r["COLUMN_NAME"],
                            "data_type": r["COLUMN_TYPE"] or "",
                            "primary_key": is_pk,
                            "indexed": bool(r["COLUMN_KEY"]),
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
        conn = self._connect()
        try:
            qn = _quote_bt(object_name)
            w = f" WHERE {where}" if where and where.strip() else ""
            o = f" ORDER BY {order_by}" if order_by and order_by.strip() else ""
            with conn.cursor() as cur:
                cur.execute(f"SELECT COUNT(*) AS c FROM {qn}{w}")
                total = cur.fetchone()["c"]
                cur.execute(f"SELECT * FROM {qn}{w}{o} LIMIT %s OFFSET %s", (min(limit, 1000), max(0, offset)))
                rows = cur.fetchall()
                cols = [d[0] for d in cur.description] if cur.description else []
                return {"columns": cols, "rows": rows, "total_count": total, "limit": limit, "offset": offset}
        finally:
            conn.close()

    def profile_object(self, object_name: str) -> List[Dict[str, Any]]:
        schema = self.get_object_schema(object_name)
        conn = self._connect()
        try:
            qn = _quote_bt(object_name)
            out = []
            with conn.cursor() as cur:
                cur.execute(f"SELECT COUNT(*) AS c FROM {qn}")
                total = cur.fetchone()["c"]
                for col in schema["columns"]:
                    qc = _quote_bt(col["name"])
                    cur.execute(
                        f"SELECT SUM(CASE WHEN {qc} IS NULL THEN 1 ELSE 0 END) AS n, COUNT(DISTINCT {qc}) AS d, MIN({qc}) AS mn, MAX({qc}) AS mx FROM {qn}"
                    )
                    st = cur.fetchone()
                    nc = int(st["n"] or 0)
                    out.append(
                        {
                            "column": col["name"],
                            "data_type": col["data_type"],
                            "total_count": total,
                            "null_count": nc,
                            "null_pct": round((nc / total) * 100, 1) if total else 0.0,
                            "distinct_count": int(st["d"] or 0),
                            "min_value": None if st["mn"] is None else str(st["mn"]),
                            "max_value": None if st["mx"] is None else str(st["mx"]),
                            "top_values": [],
                        }
                    )
            return out
        finally:
            conn.close()

    def execute_readonly(self, statement: str, limit: int = 200) -> Dict[str, Any]:
        t0 = time.perf_counter()
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(statement)
                cols = [d[0] for d in cur.description] if cur.description else []
                rows = cur.fetchmany(max(1, min(limit, 2000)))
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
            with conn.cursor() as cur:
                cur.execute(f"EXPLAIN {statement}")
                rows = cur.fetchall()
                raw_lines = [str(r) for r in rows]
                full_scan = any(str(r.get("type", "")).upper() == "ALL" for r in rows)
                return {
                    "raw_lines": raw_lines,
                    "nodes": [
                        {
                            "id": i,
                            "parent": 0,
                            "detail": f"{r.get('table')}: type={r.get('type')}, key={r.get('key')}, rows={r.get('rows')}",
                            "is_full_scan": str(r.get("type", "")).upper() == "ALL",
                        }
                        for i, r in enumerate(rows)
                    ],
                    "uses_full_scan": full_scan,
                    "summary": "检测到全表扫描 (type=ALL)" if full_scan else "执行计划已命中索引",
                }
        except Exception as e:
            return {"raw_lines": [str(e)], "nodes": [], "uses_full_scan": False, "summary": f"无法生成 EXPLAIN: {e}"}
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
            total = 0
            with conn.cursor() as cur:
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
