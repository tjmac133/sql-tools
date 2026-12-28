"""SQLGuard: sqlglot AST-based authorization, CTE exemption, danger blocking & LIMIT injection."""

import re
from typing import Any, Dict, List, Optional, Set, Tuple

import sqlglot
from sqlglot import exp

ACCESS_RANK = {
    "NONE": 0,
    "METADATA_ONLY": 1,
    "READ_DATA": 2,
    "PROPOSE_WRITE": 3,
}

DIALECT_MAP = {
    "sqlite": "sqlite",
    "mysql": "mysql",
    "mariadb": "mysql",
    "postgres": "postgres",
    "oracle": "oracle",
    "mssql": "tsql",
}

DANGEROUS_PATTERNS = [
    (r"\bINTO\s+OUTFILE\b", "禁止使用 INTO OUTFILE 写服务器文件"),
    (r"\bINTO\s+DUMPFILE\b", "禁止使用 INTO DUMPFILE 写服务器文件"),
    (r"\bLOAD_FILE\s*\(", "禁止调用 LOAD_FILE 读取服务器文件"),
    (r"\bPG_READ_FILE\s*\(", "禁止调用 pg_read_file 读取服务器文件"),
    (r"\bXP_CMDSHELL\b", "禁止调用 xp_cmdshell 执行系统命令"),
    (r"\bATTACH\s+DATABASE\b", "禁止 ATTACH DATABASE 挂载外部数据库"),
]


class SecurityViolationError(PermissionError):
    """Raised when SQLGuard or NoSQLGuard blocks an unauthorized/dangerous statement."""

    def __init__(self, message: str, code: str = "ACCESS_DENIED", details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = details or {}


def _extract_cte_names(stmt: exp.Expression) -> Set[str]:
    return {cte.alias_or_name.lower() for cte in stmt.find_all(exp.CTE) if cte.alias_or_name}


def _classify_statement(stmt: exp.Expression) -> Tuple[str, str]:
    if isinstance(stmt, (exp.Select, exp.Union, exp.Intersect, exp.Except, exp.Subquery)):
        return "READ", "SELECT"
    if isinstance(stmt, exp.Insert):
        return "DML_WRITE", "INSERT"
    if isinstance(stmt, exp.Update):
        return "DML_WRITE", "UPDATE"
    if isinstance(stmt, exp.Delete):
        return "DML_WRITE", "DELETE"
    if isinstance(stmt, exp.Alter):
        return "DDL_WRITE", "ALTER"
    if isinstance(stmt, exp.Drop):
        return "DDL_WRITE", "DROP"
    if isinstance(stmt, exp.Create):
        return "DDL_WRITE", "CREATE"
    if isinstance(stmt, exp.TruncateTable):
        return "DDL_WRITE", "TRUNCATE"
    name = stmt.__class__.__name__.upper()
    if name in ("COMMAND",):
        raw_upper = stmt.sql().strip().upper()
        if raw_upper.startswith("TRUNCATE"):
            return "DDL_WRITE", "TRUNCATE"
        if raw_upper.startswith("PRAGMA") or raw_upper.startswith("SHOW") or raw_upper.startswith("DESCRIBE"):
            return "READ", "METADATA"
        return "OTHER", name
    return "OTHER", name


def _extract_tables_and_target(stmt: exp.Expression) -> Tuple[List[str], List[str]]:
    cte_names = _extract_cte_names(stmt)
    target_tables: List[str] = []
    if isinstance(stmt, (exp.Insert, exp.Update, exp.Delete, exp.Alter, exp.Drop, exp.Create, exp.TruncateTable)):
        tbl_node = stmt.find(exp.Table)
        if tbl_node and tbl_node.name:
            tname = tbl_node.name.lower()
            if tname not in cte_names:
                target_tables.append(tname)

    all_tables: List[str] = []
    seen: Set[str] = set()
    for t in stmt.find_all(exp.Table):
        if not t.name:
            continue
        low = t.name.lower()
        if low in cte_names or low in seen:
            continue
        seen.add(low)
        all_tables.append(low)
    return all_tables, target_tables


class SQLGuard:
    @staticmethod
    def map_dialect(db_type: str) -> str:
        return DIALECT_MAP.get(db_type.lower(), "sqlite")

    @staticmethod
    def format_sql(sql: str, db_type: str = "sqlite") -> str:
        dialect = SQLGuard.map_dialect(db_type)
        try:
            stmts = sqlglot.parse(sql, read=dialect)
            return ";\n\n".join(s.sql(dialect=dialect, pretty=True) for s in stmts if s)
        except Exception:
            return sql

    @staticmethod
    def analyze_and_authorize(
        sql: str,
        db_type: str,
        table_permissions: Dict[str, str],
        column_policies: Dict[str, Dict[str, Dict[str, str]]],
        caller_mode: str = "AI_READ",
        default_limit: int = 200,
    ) -> Dict[str, Any]:
        """Parse SQL via sqlglot AST, enforce fine-grained RBAC/masking rules, inject LIMIT."""
        raw = (sql or "").strip()
        if not raw:
            raise SecurityViolationError("SQL 语句不能为空", code="EMPTY_SQL")

        for pat, reason in DANGEROUS_PATTERNS:
            if re.search(pat, raw, flags=re.IGNORECASE):
                raise SecurityViolationError(reason, code="DANGEROUS_SQL")

        dialect = SQLGuard.map_dialect(db_type)
        try:
            parsed_list = [s for s in sqlglot.parse(raw, read=dialect) if s is not None]
        except Exception as e:
            # Handle TRUNCATE TABLE fallback on SQLite dialect
            if re.match(r"^\s*TRUNCATE\s+(TABLE\s+)?[A-Za-z0-9_.\"`]+", raw, flags=re.IGNORECASE):
                m = re.match(r"^\s*TRUNCATE\s+(?:TABLE\s+)?[\"`]?([A-Za-z0-9_]+)[\"`]?", raw, flags=re.IGNORECASE)
                tname = m.group(1).lower() if m else ""
                if caller_mode == "AI_READ":
                    raise SecurityViolationError("AI 只读模式禁止执行 TRUNCATE 写操作", code="WRITE_NOT_ALLOWED")
                lvl = table_permissions.get(tname, "NONE")
                if ACCESS_RANK.get(lvl, 0) < ACCESS_RANK["PROPOSE_WRITE"]:
                    raise SecurityViolationError(
                        f"表 `{tname}` 当前授权级别为 `{lvl}`，未授权 AI 提交变更提案（需要 PROPOSE_WRITE）",
                        code="TABLE_PERMISSION_DENIED",
                    )
                return {
                    "category": "DDL_WRITE",
                    "subtype": "TRUNCATE",
                    "tables": [tname] if tname else [],
                    "target_tables": [tname] if tname else [],
                    "columns": [],
                    "has_select_star": False,
                    "rewritten_sql": raw.rstrip(";"),
                    "blocked_columns_hit": [],
                    "masked_columns_in_scope": {},
                    "dialect": dialect,
                }
            raise SecurityViolationError(f"SQL 语法解析失败: {e}", code="PARSE_ERROR") from e

        if not parsed_list:
            raise SecurityViolationError("未解析到有效 SQL 语句", code="EMPTY_SQL")

        if caller_mode in ("AI_READ", "AI_PROPOSE_WRITE") and len(parsed_list) > 1:
            raise SecurityViolationError(
                f"安全策略禁止多语句拼接执行（检测到 {len(parsed_list)} 条语句），请每次提交单条语句",
                code="MULTI_STATEMENT_BLOCKED",
            )

        stmt = parsed_list[0]
        category, subtype = _classify_statement(stmt)
        all_tables, target_tables = _extract_tables_and_target(stmt)

        # Fallback for SQLite Command-wrapped TRUNCATE
        if subtype == "TRUNCATE" and not all_tables:
            m = re.search(r"TRUNCATE\s+(?:TABLE\s+)?[\"`]?([A-Za-z0-9_]+)[\"`]?", raw, flags=re.IGNORECASE)
            if m:
                tname = m.group(1).lower()
                all_tables = [tname]
                target_tables = [tname]

        if caller_mode == "HUMAN_READ":
            if category != "READ":
                raise SecurityViolationError(
                    f"检测到写操作 `{subtype}`，请点击「提交变更预演与审批」进入人工审核流程，禁止直接执行写操作",
                    code="WRITE_REQUIRES_REVIEW",
                )
            return {
                "category": category,
                "subtype": subtype,
                "tables": all_tables,
                "target_tables": target_tables,
                "columns": [c.name.lower() for c in stmt.find_all(exp.Column) if c.name],
                "has_select_star": bool(list(stmt.find_all(exp.Star))),
                "rewritten_sql": raw.rstrip(";"),
                "blocked_columns_hit": [],
                "masked_columns_in_scope": {},
                "dialect": dialect,
            }

        if caller_mode == "AI_READ" and category != "READ":
            raise SecurityViolationError(
                f"AI 只读通道禁止执行 `{subtype}` 操作！如需修改数据，请使用变更提案工具并等待人工审核",
                code="WRITE_NOT_ALLOWED",
            )

        # Enforce table-level authorization
        read_tables = [t for t in all_tables if t not in target_tables]
        if caller_mode == "AI_READ":
            for tbl in all_tables:
                lvl = table_permissions.get(tbl, "READ_DATA")
                if ACCESS_RANK.get(lvl, 0) < ACCESS_RANK["READ_DATA"]:
                    raise SecurityViolationError(
                        f"越权拦截：表 `{tbl}` 当前对 AI 的授权级别为 `{lvl}`（至少需要 `READ_DATA` 权限）",
                        code="TABLE_PERMISSION_DENIED",
                        details={"table": tbl, "current_level": lvl, "required": "READ_DATA"},
                    )
        elif caller_mode == "AI_PROPOSE_WRITE":
            if category not in ("DML_WRITE", "DDL_WRITE"):
                raise SecurityViolationError(f"变更提案仅支持 DML/DDL 写操作，当前为 `{subtype}`", code="INVALID_MUTATION")
            for tbl in target_tables or all_tables:
                lvl = table_permissions.get(tbl, "NONE")
                if ACCESS_RANK.get(lvl, 0) < ACCESS_RANK["PROPOSE_WRITE"]:
                    raise SecurityViolationError(
                        f"越权拦截：目标表 `{tbl}` 当前授权级别为 `{lvl}`，禁止 AI 提交修改提案（需要 `PROPOSE_WRITE` 权限）",
                        code="TABLE_PERMISSION_DENIED",
                        details={"table": tbl, "current_level": lvl, "required": "PROPOSE_WRITE"},
                    )
            for tbl in read_tables:
                lvl = table_permissions.get(tbl, "READ_DATA")
                if ACCESS_RANK.get(lvl, 0) < ACCESS_RANK["READ_DATA"]:
                    raise SecurityViolationError(
                        f"越权拦截：引用表 `{tbl}` 当前授权级别为 `{lvl}`，无法用于变更条件关联",
                        code="TABLE_PERMISSION_DENIED",
                        details={"table": tbl, "current_level": lvl, "required": "READ_DATA"},
                    )

        # Collect alias -> real table map for precise column policy enforcement
        alias_map: Dict[str, str] = {}
        cte_names = _extract_cte_names(stmt)
        for t in stmt.find_all(exp.Table):
            if t.name and t.name.lower() not in cte_names:
                alias_map[t.name.lower()] = t.name.lower()
                if t.alias:
                    alias_map[t.alias.lower()] = t.name.lower()

        # Check explicit references to BLOCK columns
        referenced_cols: List[str] = []
        blocked_hits: List[str] = []
        for col in stmt.find_all(exp.Column):
            cname = (col.name or "").lower()
            if not cname:
                continue
            referenced_cols.append(cname)
            qualifier = (col.table or "").lower()
            candidate_tables = [alias_map[qualifier]] if qualifier in alias_map else all_tables
            for tbl in candidate_tables:
                pol = column_policies.get(tbl, {}).get(cname)
                if pol and pol.get("policy") == "BLOCK":
                    hit = f"{tbl}.{cname}"
                    if hit not in blocked_hits:
                        blocked_hits.append(hit)

        if blocked_hits:
            raise SecurityViolationError(
                f"敏感列拦截：以下字段已被策略设为 `BLOCK`（禁止 AI 读取或用于过滤）: {', '.join(blocked_hits)}",
                code="BLOCKED_COLUMN_ACCESS",
                details={"blocked_columns": blocked_hits},
            )

        # Build column mask map for post-query local masking
        masked_in_scope: Dict[str, Dict[str, str]] = {}
        for tbl in all_tables:
            for cname, pol in column_policies.get(tbl, {}).items():
                if pol.get("policy") in ("MASK", "BLOCK"):
                    masked_in_scope[cname] = pol

        # Inject safe LIMIT for SELECT queries in AI_READ mode
        rewritten = raw.rstrip(";")
        if caller_mode == "AI_READ" and isinstance(stmt, exp.Select):
            if stmt.args.get("limit") is None:
                stmt = stmt.limit(default_limit)
            rewritten = stmt.sql(dialect=dialect)

        return {
            "category": category,
            "subtype": subtype,
            "tables": all_tables,
            "target_tables": target_tables,
            "columns": list(dict.fromkeys(referenced_cols)),
            "has_select_star": bool(list(stmt.find_all(exp.Star))),
            "rewritten_sql": rewritten,
            "blocked_columns_hit": [],
            "masked_columns_in_scope": masked_in_scope,
            "dialect": dialect,
            "ast": stmt,
        }
