"""PostgreSQL connector using pure-Python pg8000 (or psycopg2 if installed).

Supports multi-schema databases (all non-system schemas, qualifying non-public objects as `schema.table`),
table/column comments (`pg_description`), real indexes (`pg_indexes`), and real foreign keys (`pg_constraint`).
"""

import json
import time
from typing import Any, Dict, List, Optional, Tuple

from app.connectors.base import BaseConnector, RowDriftError

_PG_SYSTEM_SCHEMAS_SQL = (
    "NOT IN ('pg_catalog', 'information_schema') "
    "AND {col} NOT LIKE 'pg_toast%' "
    "AND {col} NOT LIKE 'pg_temp%'"
)


def _quote_pg(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _split_pg_name(object_name: str) -> Tuple[str, str]:
    raw = (object_name or "").strip()
    if "." in raw:
        sch, tbl = raw.split(".", 1)
        return sch.strip().strip('"'), tbl.strip().strip('"')
    return "public", raw.strip('"')


def _quote_pg_qualified(object_name: str) -> str:
    sch, tbl = _split_pg_name(object_name)
    return f"{_quote_pg(sch)}.{_quote_pg(tbl)}"


def _format_pg_obj_name(schema_name: str, obj_name: str) -> str:
    return obj_name if schema_name == "public" else f"{schema_name}.{obj_name}"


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
            # Multi-schema tables & views with real pg_description table comments
            cur.execute(
                """
                SELECT
                    n.nspname AS table_schema,
                    c.relname AS table_name,
                    c.relkind::text AS relkind,
                    COALESCE(d.description, '') AS table_comment
                FROM pg_catalog.pg_class c
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                LEFT JOIN pg_catalog.pg_description d
                  ON d.objoid = c.oid AND d.objsubid = 0
                WHERE c.relkind IN ('r', 'p', 'v', 'm')
                  AND n.nspname NOT IN ('pg_catalog', 'information_schema')
                  AND n.nspname NOT LIKE 'pg_toast%'
                  AND n.nspname NOT LIKE 'pg_temp%'
                ORDER BY (CASE WHEN n.nspname = 'public' THEN 0 ELSE 1 END), n.nspname, c.relkind::text, c.relname
                """
            )
            for sch, tname, relkind, comment in cur.fetchall():
                otype = "view" if relkind in ("v", "m") else "table"
                out.append(
                    {
                        "name": _format_pg_obj_name(str(sch), str(tname)),
                        "schema": str(sch),
                        "object_type": otype,
                        "row_count": None,
                        "comment": str(comment or "").strip(),
                    }
                )
            try:
                cur.execute(
                    """
                    SELECT routine_schema, routine_name, routine_type
                    FROM information_schema.routines
                    WHERE routine_schema NOT IN ('pg_catalog', 'information_schema')
                      AND routine_schema NOT LIKE 'pg_toast%'
                      AND routine_schema NOT LIKE 'pg_temp%'
                    ORDER BY routine_schema, routine_type, routine_name
                    """
                )
                for sch, rname, rtype in cur.fetchall():
                    rt = str(rtype or "function").lower()
                    out.append(
                        {
                            "name": _format_pg_obj_name(str(sch), str(rname)),
                            "schema": str(sch),
                            "object_type": "procedure" if "proc" in rt else "function",
                            "row_count": None,
                            "comment": "",
                        }
                    )
            except Exception:
                pass
            try:
                cur.execute(
                    """
                    SELECT DISTINCT trigger_schema, trigger_name, event_object_table
                    FROM information_schema.triggers
                    WHERE trigger_schema NOT IN ('pg_catalog', 'information_schema')
                      AND trigger_schema NOT LIKE 'pg_toast%'
                      AND trigger_schema NOT LIKE 'pg_temp%'
                    ORDER BY trigger_schema, trigger_name
                    """
                )
                for sch, trname, etbl in cur.fetchall():
                    out.append(
                        {
                            "name": _format_pg_obj_name(str(sch), str(trname)),
                            "schema": str(sch),
                            "object_type": "trigger",
                            "row_count": None,
                            "comment": f"表 {etbl} 触发器",
                        }
                    )
            except Exception:
                pass
            return out
        finally:
            conn.close()

    def get_object_schema(self, object_name: str) -> Dict[str, Any]:
        sch, tbl = _split_pg_name(object_name)
        conn = self._connect()
        try:
            cur = conn.cursor()
            # Table comment & type
            table_comment = ""
            obj_type = "table"
            try:
                cur.execute(
                    """
                    SELECT c.relkind::text, COALESCE(d.description, '')
                    FROM pg_catalog.pg_class c
                    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                    LEFT JOIN pg_catalog.pg_description d
                      ON d.objoid = c.oid AND d.objsubid = 0
                    WHERE n.nspname = %s AND c.relname = %s
                    """,
                    (sch, tbl),
                )
                row = cur.fetchone()
                if row:
                    obj_type = "view" if row[0] in ("v", "m") else "table"
                    table_comment = str(row[1] or "").strip()
            except Exception:
                pass

            # Columns + real pg_description column comments
            cur.execute(
                """
                SELECT
                    a.attname AS column_name,
                    pg_catalog.format_type(a.atttypid, a.atttypmod) AS data_type,
                    NOT a.attnotnull AS is_nullable,
                    pg_catalog.pg_get_expr(ad.adbin, ad.adrelid) AS column_default,
                    COALESCE(d.description, '') AS col_comment
                FROM pg_catalog.pg_attribute a
                JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                LEFT JOIN pg_catalog.pg_attrdef ad ON ad.adrelid = a.attrelid AND ad.adnum = a.attnum
                LEFT JOIN pg_catalog.pg_description d ON d.objoid = c.oid AND d.objsubid = a.attnum
                WHERE n.nspname = %s
                  AND c.relname = %s
                  AND a.attnum > 0
                  AND NOT a.attisdropped
                ORDER BY a.attnum
                """,
                (sch, tbl),
            )
            columns = [
                {
                    "name": str(r[0]),
                    "data_type": str(r[1]),
                    "nullable": bool(r[2]),
                    "primary_key": False,
                    "default_value": str(r[3]) if r[3] is not None else None,
                    "comment": str(r[4] or "").strip(),
                }
                for r in cur.fetchall()
            ]

            # Primary keys
            pks = set()
            try:
                cur.execute(
                    """
                    SELECT a.attname
                    FROM pg_catalog.pg_index i
                    JOIN pg_catalog.pg_class c ON c.oid = i.indrelid
                    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                    JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid AND a.attnum = ANY(i.indkey)
                    WHERE n.nspname = %s AND c.relname = %s AND i.indisprimary
                    """,
                    (sch, tbl),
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
                    SELECT
                        ic.relname AS index_name,
                        i.indisunique AS is_unique,
                        array_to_string(
                            ARRAY(
                                SELECT a.attname
                                FROM unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord)
                                JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid AND a.attnum = k.attnum
                                ORDER BY k.ord
                            ),
                            ','
                        ) AS col_list
                    FROM pg_catalog.pg_index i
                    JOIN pg_catalog.pg_class c ON c.oid = i.indrelid
                    JOIN pg_catalog.pg_class ic ON ic.oid = i.indexrelid
                    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = %s AND c.relname = %s
                    ORDER BY ic.relname
                    """,
                    (sch, tbl),
                )
                for idx_name, is_uniq, col_list in cur.fetchall():
                    cols_arr = [x.strip() for x in str(col_list or "").split(",") if x.strip()]
                    indexes.append({"name": str(idx_name), "columns": cols_arr, "unique": bool(is_uniq)})
            except Exception:
                pass

            # Foreign keys
            foreign_keys: List[Dict[str, Any]] = []
            try:
                cur.execute(
                    """
                    SELECT
                        a.attname AS from_col,
                        fn.nspname AS to_schema,
                        fc.relname AS to_table,
                        fa.attname AS to_col
                    FROM pg_catalog.pg_constraint con
                    JOIN pg_catalog.pg_class c ON c.oid = con.conrelid
                    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                    JOIN pg_catalog.pg_class fc ON fc.oid = con.confrelid
                    JOIN pg_catalog.pg_namespace fn ON fn.oid = fc.relnamespace
                    JOIN unnest(con.conkey) WITH ORDINALITY AS ck(attnum, ord) ON true
                    JOIN unnest(con.confkey) WITH ORDINALITY AS fk(attnum, ord) ON fk.ord = ck.ord
                    JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid AND a.attnum = ck.attnum
                    JOIN pg_catalog.pg_attribute fa ON fa.attrelid = fc.oid AND fa.attnum = fk.attnum
                    WHERE con.contype = 'f' AND n.nspname = %s AND c.relname = %s
                    ORDER BY con.conname, ck.ord
                    """,
                    (sch, tbl),
                )
                for from_col, to_sch, to_tbl, to_col in cur.fetchall():
                    foreign_keys.append(
                        {
                            "from_column": str(from_col),
                            "to_table": _format_pg_obj_name(str(to_sch), str(to_tbl)),
                            "to_column": str(to_col),
                        }
                    )
            except Exception:
                pass

            comment_line = f"\n-- 注释: {table_comment}" if table_comment else ""
            col_ddl = ",\n  ".join(
                f'"{c["name"]}" {c["data_type"]}' + ("" if c["nullable"] else " NOT NULL") + (f" -- {c['comment']}" if c["comment"] else "")
                for c in columns
            )
            ddl = f'-- PostgreSQL {obj_type} {sch}.{tbl}{comment_line}\nCREATE TABLE "{sch}"."{tbl}" (\n  {col_ddl}\n);'

            return {
                "name": object_name,
                "schema": sch,
                "object_type": obj_type,
                "comment": table_comment,
                "columns": columns,
                "indexes": indexes,
                "foreign_keys": foreign_keys,
                "ddl": ddl,
            }
        finally:
            conn.close()

    def get_bulk_autocomplete_meta(self) -> List[Dict[str, Any]]:
        """Single-connection bulk schema load across ALL non-system PostgreSQL schemas (with comments & PKs)."""
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT
                    n.nspname AS table_schema,
                    c.relname AS table_name,
                    COALESCE(td.description, '') AS table_comment,
                    a.attname AS column_name,
                    pg_catalog.format_type(a.atttypid, a.atttypmod) AS data_type,
                    COALESCE(cd.description, '') AS col_comment
                FROM pg_catalog.pg_class c
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
                LEFT JOIN pg_catalog.pg_description td ON td.objoid = c.oid AND td.objsubid = 0
                LEFT JOIN pg_catalog.pg_description cd ON cd.objoid = c.oid AND cd.objsubid = a.attnum
                WHERE c.relkind IN ('r', 'p', 'v', 'm')
                  AND n.nspname NOT IN ('pg_catalog', 'information_schema')
                  AND n.nspname NOT LIKE 'pg_toast%'
                  AND n.nspname NOT LIKE 'pg_temp%'
                  AND a.attnum > 0
                  AND NOT a.attisdropped
                ORDER BY (CASE WHEN n.nspname = 'public' THEN 0 ELSE 1 END), n.nspname, c.relname, a.attnum
                """
            )
            tbl_map: Dict[str, Dict[str, Any]] = {}
            for sch, tname, tcomment, cname, dtype, ccomment in cur.fetchall():
                full_name = _format_pg_obj_name(str(sch), str(tname))
                entry = tbl_map.setdefault(
                    full_name,
                    {
                        "name": full_name,
                        "schema": str(sch),
                        "object_type": "table",
                        "comment": str(tcomment or "").strip(),
                        "row_count": None,
                        "columns": [],
                        "foreign_keys": [],
                    },
                )
                entry["columns"].append(
                    {
                        "name": str(cname),
                        "data_type": str(dtype or ""),
                        "comment": str(ccomment or "").strip(),
                        "primary_key": False,
                        "indexed": False,
                    }
                )
            try:
                cur.execute(
                    """
                    SELECT n.nspname, c.relname, a.attname
                    FROM pg_catalog.pg_index i
                    JOIN pg_catalog.pg_class c ON c.oid = i.indrelid
                    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                    JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid AND a.attnum = ANY(i.indkey)
                    WHERE i.indisprimary
                      AND n.nspname NOT IN ('pg_catalog', 'information_schema')
                      AND n.nspname NOT LIKE 'pg_toast%'
                    """
                )
                pk_set = {(_format_pg_obj_name(str(r[0]), str(r[1])), str(r[2])) for r in cur.fetchall()}
                for full_name, entry in tbl_map.items():
                    for c in entry["columns"]:
                        if (full_name, c["name"]) in pk_set:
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
            cur = conn.cursor()
            qname = _quote_pg_qualified(object_name)
            w = f" WHERE {where}" if where and where.strip() else ""
            o = f" ORDER BY {order_by}" if order_by and order_by.strip() else ""
            cur.execute(f"SELECT COUNT(*) FROM {qname}{w}")
            total = cur.fetchone()[0]
            cur.execute(f"SELECT * FROM {qname}{w}{o} LIMIT %s OFFSET %s", (min(limit, 1000), max(offset, 0)))
            rows = self._rows_as_dicts(cur, cur.fetchall())
            cols = [d[0] for d in cur.description] if cur.description else []
            return {"columns": cols, "rows": rows, "total_count": total, "limit": limit, "offset": offset}
        finally:
            conn.close()

    def profile_object(self, object_name: str) -> List[Dict[str, Any]]:
        schema = self.get_object_schema(object_name)
        conn = self._connect()
        try:
            cur = conn.cursor()
            qname = _quote_pg_qualified(object_name)
            cur.execute(f"SELECT COUNT(*) FROM {qname}")
            total = cur.fetchone()[0]
            out = []
            for col in schema["columns"][:20]:
                cn = col["name"]
                cur.execute(f'SELECT COUNT(*) - COUNT({_quote_pg(cn)}), COUNT(DISTINCT {_quote_pg(cn)}) FROM {qname}')
                null_cnt, dist_cnt = cur.fetchone()
                out.append(
                    {
                        "column": cn,
                        "data_type": col["data_type"],
                        "total_count": total,
                        "null_count": null_cnt,
                        "null_pct": round((null_cnt / total) * 100, 2) if total else 0.0,
                        "distinct_count": dist_cnt,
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
            cur = conn.cursor()
            cur.execute(statement)
            rows = cur.fetchmany(max(1, min(limit, 2000)))
            cols = [d[0] for d in cur.description] if cur.description else []
            return {
                "columns": cols,
                "rows": [dict(zip(cols, r)) for r in rows],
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
            cur.execute(f"EXPLAIN {statement}")
            lines = [str(r[0]) for r in cur.fetchall()]
            nodes = [
                {"id": idx, "parent": 0, "detail": ln, "is_full_scan": "Seq Scan" in ln}
                for idx, ln in enumerate(lines)
            ]
            full_scan = any(n["is_full_scan"] for n in nodes)
            return {
                "raw_lines": lines,
                "nodes": nodes,
                "uses_full_scan": full_scan,
                "summary": "存在 Seq Scan 全表扫描，建议补充索引" if full_scan else "执行计划已命中索引扫描",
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

    def export_sql(self, table_name: Optional[str] = None, include_data: bool = True) -> Dict[str, Any]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            objs = [o for o in self.list_objects() if o.get("object_type") == "table"]
            targets = [o["name"] for o in objs if (not table_name or o["name"] == table_name)]
            lines: List[str] = [
                f"-- sql-tools PostgreSQL Export ({self.conn.get('database_name') or 'postgres'})",
                "",
            ]
            total_rows = 0
            for tname in targets:
                sc = self.get_object_schema(tname)
                qname = _quote_pg_qualified(tname)
                col_defs = []
                for col in sc.get("columns", []):
                    nn = "" if col.get("nullable", True) else " NOT NULL"
                    pk = " PRIMARY KEY" if col.get("primary_key") else ""
                    col_defs.append(f'  {_quote_pg(col["name"])} {col["data_type"]}{nn}{pk}')
                lines.append(f"DROP TABLE IF EXISTS {qname} CASCADE;")
                lines.append(f"CREATE TABLE {qname} (\n" + ",\n".join(col_defs) + "\n);")
                if include_data:
                    cur.execute(f"SELECT * FROM {qname}")
                    cols = [d[0] for d in cur.description] if cur.description else []
                    rows = cur.fetchall()
                    col_list = ", ".join(_quote_pg(c) for c in cols)
                    for r in rows:
                        vals = []
                        for v in r:
                            if v is None:
                                vals.append("NULL")
                            elif isinstance(v, bool):
                                vals.append("TRUE" if v else "FALSE")
                            elif isinstance(v, (int, float)):
                                vals.append(str(v))
                            elif isinstance(v, (dict, list)):
                                s = json.dumps(v, ensure_ascii=False).replace("'", "''")
                                vals.append(f"'{s}'")
                            else:
                                s = str(v).replace("'", "''")
                                vals.append(f"'{s}'")
                        lines.append(f"INSERT INTO {qname} ({col_list}) VALUES ({', '.join(vals)});")
                        total_rows += 1
                lines.append("")
            return {"sql": "\n".join(lines), "table_count": len(targets), "row_count": total_rows}
        finally:
            conn.close()
