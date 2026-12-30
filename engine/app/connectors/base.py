"""Abstract base interface for sql-tools database connectors."""

from abc import ABC, abstractmethod
import re
from typing import Any, Dict, List, Optional


_DOLLAR_TAG_RE = re.compile(r"^\$([A-Za-z_][A-Za-z0-9_]*)?\$")


def split_sql_statements(sql: str) -> List[str]:
    """Split a SQL script on top-level semicolons while preserving strings, comments, and $$ blocks."""
    if not sql:
        return []
    stmts: List[str] = []
    buf: List[str] = []
    i = 0
    n = len(sql)
    in_single = False
    in_double = False
    in_backtick = False
    in_line_comment = False
    in_block_comment = False
    dollar_tag: Optional[str] = None

    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""

        if in_line_comment:
            buf.append(ch)
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue

        if in_block_comment:
            buf.append(ch)
            if ch == "*" and nxt == "/":
                buf.append(nxt)
                in_block_comment = False
                i += 2
            else:
                i += 1
            continue

        if dollar_tag is not None:
            if sql.startswith(dollar_tag, i):
                buf.append(dollar_tag)
                i += len(dollar_tag)
                dollar_tag = None
            else:
                buf.append(ch)
                i += 1
            continue

        if in_single:
            buf.append(ch)
            if ch == "\\" and nxt:
                buf.append(nxt)
                i += 2
            elif ch == "'" and nxt == "'":
                buf.append(nxt)
                i += 2
            elif ch == "'":
                in_single = False
                i += 1
            else:
                i += 1
            continue

        if in_double:
            buf.append(ch)
            if ch == '"' and nxt == '"':
                buf.append(nxt)
                i += 2
            elif ch == '"':
                in_double = False
                i += 1
            else:
                i += 1
            continue

        if in_backtick:
            buf.append(ch)
            if ch == "`" and nxt == "`":
                buf.append(nxt)
                i += 2
            elif ch == "`":
                in_backtick = False
                i += 1
            else:
                i += 1
            continue

        if ch == "-" and nxt == "-":
            buf.append("--")
            in_line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            buf.append("/*")
            in_block_comment = True
            i += 2
            continue
        if ch == "'":
            buf.append(ch)
            in_single = True
            i += 1
            continue
        if ch == '"':
            buf.append(ch)
            in_double = True
            i += 1
            continue
        if ch == "`":
            buf.append(ch)
            in_backtick = True
            i += 1
            continue
        if ch == "$":
            m = _DOLLAR_TAG_RE.match(sql[i:])
            if m:
                tag = m.group(0)
                buf.append(tag)
                dollar_tag = tag
                i += len(tag)
                continue

        if ch == ";":
            part = "".join(buf).strip()
            if part:
                stmts.append(part)
            buf = []
            i += 1
            continue

        buf.append(ch)
        i += 1

    tail = "".join(buf).strip()
    if tail:
        stmts.append(tail)
    return stmts


class RowDriftError(RuntimeError):
    """Raised when actual affected row count diverges from dry-run expectation."""

    def __init__(self, expected: int, actual: int) -> None:
        super().__init__(
            f"行数漂移熔断：预演影响 {expected} 行，实际执行影响 {actual} 行，已自动回滚事务"
        )
        self.expected = expected
        self.actual = actual


class BaseConnector(ABC):
    def __init__(self, conn_record: Dict[str, Any]) -> None:
        self.conn = conn_record
        self.db_type: str = conn_record["db_type"]

    @abstractmethod
    def test_connection(self) -> Dict[str, Any]:
        """Verify connectivity and return {ok, server_version, latency_ms, message}."""

    def list_databases(self) -> List[str]:
        """Return all databases/schemas accessible to the authenticated user."""
        db = self.conn.get("database_name") or "default"
        return [str(db)]

    @abstractmethod
    def list_objects(self) -> List[Dict[str, Any]]:
        """Return list of {name, object_type, row_count, comment}."""

    @abstractmethod
    def get_object_schema(self, object_name: str) -> Dict[str, Any]:
        """Return {name, object_type, columns, indexes, foreign_keys, ddl, row_count}."""

    def get_bulk_autocomplete_meta(self) -> List[Dict[str, Any]]:
        """Fast bulk table+columns metadata for SQL autocomplete & hints. Override with single query where possible."""
        tables_out: List[Dict[str, Any]] = []
        for obj in self.list_objects()[:80]:
            if obj.get("object_type") not in ("table", "view", "collection"):
                continue
            try:
                sc = self.get_object_schema(obj["name"])
            except Exception:
                continue
            idx_cols = {c.lower() for idx in sc.get("indexes", []) for c in idx.get("columns", [])}
            tables_out.append(
                {
                    "name": obj["name"],
                    "object_type": obj.get("object_type", "table"),
                    "row_count": sc.get("row_count"),
                    "columns": [
                        {
                            "name": c["name"],
                            "data_type": c.get("data_type", ""),
                            "primary_key": bool(c.get("primary_key")),
                            "indexed": c["name"].lower() in idx_cols or bool(c.get("primary_key")),
                        }
                        for c in sc.get("columns", [])
                    ],
                    "foreign_keys": sc.get("foreign_keys", []),
                }
            )
        return tables_out

    @abstractmethod
    def browse_data(
        self,
        object_name: str,
        limit: int = 100,
        offset: int = 0,
        where: Optional[str] = None,
        order_by: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Return {columns, rows, total_count, limit, offset}."""

    @abstractmethod
    def profile_object(self, object_name: str) -> List[Dict[str, Any]]:
        """Return data profiling stats per column."""

    @abstractmethod
    def execute_readonly(self, statement: str, limit: int = 200) -> Dict[str, Any]:
        """Execute read-only query and return {columns, rows, row_count, latency_ms}."""

    @abstractmethod
    def explain_query(self, statement: str) -> Dict[str, Any]:
        """Return structured execution plan {raw_lines, nodes, uses_full_scan, summary}."""

    @abstractmethod
    def execute_mutation_in_transaction(
        self,
        statement: str,
        expected_affected: Optional[int] = None,
        is_ddl: bool = False,
    ) -> Dict[str, Any]:
        """Execute mutation safely; raise RowDriftError & rollback if count mismatches."""

    def execute_mutation(self, statement: str, is_ddl: bool = False) -> Dict[str, Any]:
        """Convenience wrapper for direct human-initiated DML/DDL execution."""
        return self.execute_mutation_in_transaction(statement, expected_affected=None, is_ddl=is_ddl)
