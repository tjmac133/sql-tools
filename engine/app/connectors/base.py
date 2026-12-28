"""Abstract base interface for sql-tools database connectors."""

from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional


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
