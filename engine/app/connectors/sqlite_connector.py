"""SQLite connector with schema inspection, EXPLAIN QUERY PLAN, profiling & drift-protected TX."""

import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.connectors.base import BaseConnector, RowDriftError


def _quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


class SQLiteConnector(BaseConnector):
    def _path(self) -> str:
        path = self.conn.get("file_path") or self.conn.get("database_name") or ":memory:"
        return str(path)

    def _connect(self, readonly: bool = False) -> sqlite3.Connection:
        p = self._path()
        if readonly and p != ":memory:" and Path(p).exists():
            uri = Path(p).resolve().as_uri() + "?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=15.0)
        else:
            if p != ":memory:":
                Path(p).parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(p, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def test_connection(self) -> Dict[str, Any]:
        t0 = time.perf_counter()
        conn = self._connect(readonly=False)
        try:
            ver = conn.execute("SELECT sqlite_version()").fetchone()[0]
            latency = round((time.perf_counter() - t0) * 1000, 2)
            return {
                "ok": True,
                "server_version": f"SQLite {ver}",
                "latency_ms": latency,
                "message": "连接成功",
            }
        finally:
            conn.close()

    def list_databases(self) -> List[str]:
        p = self._path()
        if p == ":memory:":
            return ["main"]
        return [Path(p).stem or "main"]

    def list_objects(self) -> List[Dict[str, Any]]:
        conn = self._connect(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT name, type FROM sqlite_master
                WHERE type IN ('table', 'view', 'trigger')
                  AND name NOT LIKE 'sqlite_%'
                ORDER BY type ASC, name ASC
                """
            ).fetchall()
            out: List[Dict[str, Any]] = []
            for r in rows:
                name = r["name"]
                obj_type = r["type"]
                cnt: Optional[int] = None
                if obj_type == "table":
                    try:
                        cnt = conn.execute(f"SELECT COUNT(*) FROM {_quote_ident(name)}").fetchone()[0]
                    except Exception:
                        cnt = None
                out.append(
                    {
                        "name": name,
                        "object_type": obj_type,
                        "row_count": cnt,
                        "comment": "",
                    }
                )
            return out
        finally:
            conn.close()

    def get_object_schema(self, object_name: str) -> Dict[str, Any]:
        conn = self._connect(readonly=True)
        try:
            meta = conn.execute(
                "SELECT type, sql FROM sqlite_master WHERE lower(name)=lower(?) AND type IN ('table','view','trigger')",
                (object_name,),
            ).fetchone()
            if not meta:
                raise ValueError(f"对象不存在: {object_name}")
            obj_type = meta["type"]
            ddl = meta["sql"] or ""
            if obj_type == "trigger":
                return {
                    "name": object_name,
                    "object_type": "trigger",
                    "columns": [],
                    "indexes": [],
                    "foreign_keys": [],
                    "ddl": ddl,
                    "row_count": None,
                    "comment": "SQLite 触发器",
                }

            col_rows = conn.execute(f"PRAGMA table_info({_quote_ident(object_name)})").fetchall()
            columns = [
                {
                    "name": c["name"],
                    "data_type": c["type"] or "TEXT",
                    "nullable": not bool(c["notnull"]),
                    "primary_key": bool(c["pk"]),
                    "default_value": c["dflt_value"],
                    "comment": "",
                }
                for c in col_rows
            ]

            indexes = []
            if obj_type == "table":
                for idx in conn.execute(f"PRAGMA index_list({_quote_ident(object_name)})").fetchall():
                    idx_name = idx["name"]
                    idx_cols = [
                        ic["name"]
                        for ic in conn.execute(f"PRAGMA index_info({_quote_ident(idx_name)})").fetchall()
                        if ic["name"]
                    ]
                    indexes.append(
                        {
                            "name": idx_name,
                            "columns": idx_cols,
                            "unique": bool(idx["unique"]),
                        }
                    )

            fks = []
            if obj_type == "table":
                for fk in conn.execute(f"PRAGMA foreign_key_list({_quote_ident(object_name)})").fetchall():
                    fks.append(
                        {
                            "from_column": fk["from"],
                            "to_table": fk["table"],
                            "to_column": fk["to"],
                            "on_delete": fk["on_delete"],
                            "on_update": fk["on_update"],
                        }
                    )

            row_count: Optional[int] = None
            if obj_type == "table":
                try:
                    row_count = conn.execute(f"SELECT COUNT(*) FROM {_quote_ident(object_name)}").fetchone()[0]
                except Exception:
                    row_count = None

            return {
                "name": object_name,
                "object_type": obj_type,
                "columns": columns,
                "indexes": indexes,
                "foreign_keys": fks,
                "ddl": ddl,
                "row_count": row_count,
                "comment": "",
            }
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
        conn = self._connect(readonly=True)
        try:
            qname = _quote_ident(object_name)
            where_sql = f" WHERE {where}" if where and where.strip() else ""
            # Restrict order_by to simple safe identifiers
            order_sql = ""
            if order_by and re.fullmatch(r"[A-Za-z0-9_.\"`\s,]+", order_by.strip()):
                order_sql = f" ORDER BY {order_by.strip()}"
            total = conn.execute(f"SELECT COUNT(*) FROM {qname}{where_sql}").fetchone()[0]
            cur = conn.execute(
                f"SELECT * FROM {qname}{where_sql}{order_sql} LIMIT ? OFFSET ?",
                (max(1, min(limit, 1000)), max(0, offset)),
            )
            columns = [d[0] for d in cur.description] if cur.description else []
            rows = [dict(r) for r in cur.fetchall()]
            return {
                "columns": columns,
                "rows": rows,
                "total_count": total,
                "limit": limit,
                "offset": offset,
            }
        finally:
            conn.close()

    def profile_object(self, object_name: str) -> List[Dict[str, Any]]:
        schema = self.get_object_schema(object_name)
        conn = self._connect(readonly=True)
        try:
            qname = _quote_ident(object_name)
            total = conn.execute(f"SELECT COUNT(*) FROM {qname}").fetchone()[0]
            profiles: List[Dict[str, Any]] = []
            for col in schema["columns"]:
                cname = col["name"]
                qc = _quote_ident(cname)
                null_cnt = conn.execute(
                    f"SELECT COUNT(*) FROM {qname} WHERE {qc} IS NULL OR {qc} = ''"
                ).fetchone()[0]
                distinct_cnt = conn.execute(
                    f"SELECT COUNT(DISTINCT {qc}) FROM {qname}"
                ).fetchone()[0]
                mm = conn.execute(f"SELECT MIN({qc}), MAX({qc}) FROM {qname}").fetchone()
                top_rows = conn.execute(
                    f"""
                    SELECT {qc} AS val, COUNT(*) AS cnt
                    FROM {qname}
                    WHERE {qc} IS NOT NULL
                    GROUP BY {qc}
                    ORDER BY cnt DESC
                    LIMIT 5
                    """
                ).fetchall()
                profiles.append(
                    {
                        "column": cname,
                        "data_type": col["data_type"],
                        "total_count": total,
                        "null_count": null_cnt,
                        "null_pct": round((null_cnt / total) * 100, 1) if total else 0.0,
                        "distinct_count": distinct_cnt,
                        "min_value": None if mm[0] is None else str(mm[0]),
                        "max_value": None if mm[1] is None else str(mm[1]),
                        "top_values": [
                            {
                                "value": str(tr["val"]),
                                "count": tr["cnt"],
                                "pct": round((tr["cnt"] / total) * 100, 1) if total else 0.0,
                            }
                            for tr in top_rows
                        ],
                    }
                )
            return profiles
        finally:
            conn.close()

    def execute_readonly(self, statement: str, limit: int = 200) -> Dict[str, Any]:
        t0 = time.perf_counter()
        conn = self._connect(readonly=True)
        try:
            cur = conn.execute(statement)
            columns = [d[0] for d in cur.description] if cur.description else []
            fetched = cur.fetchmany(max(1, min(limit, 2000)))
            rows = [dict(r) for r in fetched]
            latency = round((time.perf_counter() - t0) * 1000, 2)
            return {
                "columns": columns,
                "rows": rows,
                "row_count": len(rows),
                "truncated": len(rows) >= limit,
                "latency_ms": latency,
            }
        finally:
            conn.close()

    def explain_query(self, statement: str) -> Dict[str, Any]:
        conn = self._connect(readonly=True)
        try:
            rows = conn.execute(f"EXPLAIN QUERY PLAN {statement}").fetchall()
            nodes = []
            raw_lines = []
            full_scan = False
            for r in rows:
                detail = str(r["detail"])
                raw_lines.append(f"[{r['id']}] {detail}")
                is_scan = "SCAN " in detail.upper() and "USING INDEX" not in detail.upper() and "INTEGER PRIMARY KEY" not in detail.upper()
                if is_scan:
                    full_scan = True
                nodes.append(
                    {
                        "id": r["id"],
                        "parent": r["parent"],
                        "detail": detail,
                        "is_full_scan": is_scan,
                    }
                )
            summary = "检测到全表扫描 (SCAN)，大表场景需留意性能" if full_scan else "已命中索引或主键查询"
            return {
                "raw_lines": raw_lines,
                "nodes": nodes,
                "uses_full_scan": full_scan,
                "summary": summary,
            }
        except Exception as e:
            return {
                "raw_lines": [f"EXPLAIN 不可用: {e}"],
                "nodes": [],
                "uses_full_scan": False,
                "summary": f"无法生成执行计划: {e}",
            }
        finally:
            conn.close()

    def execute_mutation_in_transaction(
        self,
        statement: str,
        expected_affected: Optional[int] = None,
        is_ddl: bool = False,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        conn = self._connect(readonly=False)
        conn.isolation_level = None
        try:
            conn.execute("BEGIN IMMEDIATE")
            statements = [s.strip() for s in statement.split(";") if s.strip()]
            total_affected = 0
            for stmt in statements:
                cur = conn.execute(stmt)
                if cur.rowcount is not None and cur.rowcount >= 0:
                    total_affected += cur.rowcount

            if not is_ddl and expected_affected is not None and total_affected != expected_affected:
                conn.execute("ROLLBACK")
                raise RowDriftError(expected=expected_affected, actual=total_affected)

            conn.execute("COMMIT")
            return {
                "ok": True,
                "affected_rows": total_affected,
                "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
            }
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()

    def list_dependent_objects(self, table_name: str) -> Dict[str, List[str]]:
        """Find views and child tables referencing table_name for DDL impact analysis."""
        conn = self._connect(readonly=True)
        try:
            views = []
            for r in conn.execute("SELECT name, sql FROM sqlite_master WHERE type='view'").fetchall():
                if table_name.lower() in (r["sql"] or "").lower():
                    views.append(r["name"])
            child_tables = []
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall():
                tname = r["name"]
                if tname.lower() == table_name.lower():
                    continue
                for fk in conn.execute(f"PRAGMA foreign_key_list({_quote_ident(tname)})").fetchall():
                    if str(fk["table"]).lower() == table_name.lower():
                        child_tables.append(f"{tname}.{fk['from']} -> {table_name}.{fk['to']}")
            return {"views": views, "child_foreign_keys": child_tables}
        finally:
            conn.close()
