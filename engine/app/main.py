"""FastAPI application for sql-tools local core engine (127.0.0.1:18765)."""

import platform
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from app.agent.copilot import CopilotAgent
from app.connectors.factory import get_connector
from app.knowledge.sag2_engine import SAG2Engine
from app.models import (
    ConnectionCreate,
    ConnectionDuplicateRequest,
    ConnectionRenameRequest,
    ConnectionTestRequest,
    CopilotChatRequest,
    CopilotFeedbackRequest,
    KnowledgeDocCreate,
    KnowledgeSearchRequest,
    LLMProviderProfile,
    LLMSettingsUpdate,
    LLMTestRequest,
    PermissionsBulkUpdate,
    ProposalApproveRequest,
    ProposalCreateRequest,
    ProposalRejectRequest,
    ProposalRollbackRequest,
    QueryRequest,
    SyncRunRequest,
    SyncSettingsUpdate,
    VirtualRelationCreate,
)
from app.review.dry_run_engine import DryRunEngine
from app.security.masker import apply_policies_to_rows, auto_detect_sensitive_columns
from app.security.nosql_guard import NoSQLGuard
from app.security.sql_guard import SecurityViolationError, SQLGuard
from app.store.sync_manager import SyncManager
from app.store.system_db import SystemDB

system_db = SystemDB()
sag2_engine = SAG2Engine(system_db)
dry_run_engine = DryRunEngine(system_db, sag2_engine)
copilot_agent = CopilotAgent(system_db, sag2_engine, dry_run_engine)
sync_manager = SyncManager(system_db, sag2_engine)

app = FastAPI(title="sql-tools Core Engine", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _get_conn_or_404(conn_id: str, include_password: bool = False, database: Optional[str] = None) -> Dict[str, Any]:
    rec = system_db.get_connection(conn_id, include_password=include_password)
    if not rec:
        raise HTTPException(status_code=404, detail=f"连接不存在: {conn_id}")
    if database and database.strip():
        rec = {**rec, "database_name": database.strip()}
    return rec


@app.get("/api/health")
def health() -> Dict[str, Any]:
    return {
        "ok": True,
        "service": "sql-tools-engine",
        "version": "0.1.0",
        "platform": platform.system(),
        "data_dir": str(system_db.db_path.parent),
        "sag2_backend": sag2_engine.backend_mode,
        "connection_count": len(system_db.list_connections()),
        "pending_reviews": len(system_db.list_proposals(status="PENDING_REVIEW")),
    }


# ---------- Connections ----------

@app.get("/api/connections")
def list_connections() -> List[Dict[str, Any]]:
    return system_db.list_connections()


@app.post("/api/connections")
def save_connection(req: ConnectionCreate) -> Dict[str, Any]:
    rec = system_db.upsert_connection(req.model_dump())
    system_db.append_audit_log(
        actor="local_admin",
        action="CONNECTION_SAVED",
        outcome="SUCCESS",
        target=f"{rec['name']} ({rec['db_type']})",
        connection_id=rec["id"],
    )
    return rec


@app.post("/api/connections/test")
def test_connection(req: ConnectionTestRequest) -> Dict[str, Any]:
    try:
        payload = req.model_dump()
        if req.id and not payload.get("password"):
            existing = system_db.get_connection(req.id, include_password=True)
            if existing:
                payload["password"] = existing.get("password", "")
        connector = get_connector(payload)
        return connector.test_connection()
    except Exception as e:
        return {"ok": False, "server_version": "", "latency_ms": 0, "message": str(e)}


@app.patch("/api/connections/{conn_id}")
def rename_connection(conn_id: str, req: ConnectionRenameRequest) -> Dict[str, Any]:
    new_name = (req.name or "").strip()
    if not new_name:
        raise HTTPException(status_code=400, detail="连接名称不能为空")
    old_rec = system_db.get_connection(conn_id)
    if not old_rec:
        raise HTTPException(status_code=404, detail="连接不存在")
    updated = system_db.rename_connection(conn_id, new_name)
    if not updated:
        raise HTTPException(status_code=404, detail="连接不存在")
    system_db.append_audit_log(
        actor="local_admin",
        action="CONNECTION_RENAMED",
        outcome="SUCCESS",
        target=f"{old_rec['name']} -> {new_name}",
        connection_id=conn_id,
    )
    return updated


@app.post("/api/connections/{conn_id}/duplicate")
def duplicate_connection(
    conn_id: str, req: Optional[ConnectionDuplicateRequest] = None
) -> Dict[str, Any]:
    old_rec = system_db.get_connection(conn_id)
    if not old_rec:
        raise HTTPException(status_code=404, detail="连接不存在")
    custom_name = req.name if req else None
    dup = system_db.duplicate_connection(conn_id, custom_name)
    if not dup:
        raise HTTPException(status_code=404, detail="连接不存在")
    system_db.append_audit_log(
        actor="local_admin",
        action="CONNECTION_DUPLICATED",
        outcome="SUCCESS",
        target=f"{old_rec['name']} -> {dup['name']}",
        connection_id=dup["id"],
    )
    return dup


@app.delete("/api/connections/{conn_id}")
def delete_connection(conn_id: str) -> Dict[str, Any]:
    rec = system_db.get_connection(conn_id)
    if not rec:
        raise HTTPException(status_code=404, detail="连接不存在")
    sag2_cleanup = sag2_engine.delete_connection_knowledge(conn_id)
    ok = system_db.delete_connection(conn_id)
    system_db.append_audit_log(
        actor="local_admin",
        action="CONNECTION_DELETED",
        outcome="SUCCESS",
        target=f"{rec['name']} ({conn_id})",
        connection_id=None,
        detail=sag2_cleanup,
    )
    return {"ok": ok, "sag2_cleanup": sag2_cleanup}


# ---------- Databases, Schema, Browse, Profile & Query ----------

@app.get("/api/connections/{conn_id}/databases")
def list_databases(conn_id: str) -> Dict[str, Any]:
    conn_rec = _get_conn_or_404(conn_id, include_password=True)
    try:
        dbs = get_connector(conn_rec).list_databases()
        return {"connection_id": conn_id, "databases": dbs}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/connections/{conn_id}/objects")
def list_objects(conn_id: str, database: Optional[str] = None) -> List[Dict[str, Any]]:
    conn_rec = _get_conn_or_404(conn_id, include_password=True, database=database)
    tmap, _ = system_db.get_permissions(conn_id)
    try:
        objs = get_connector(conn_rec).list_objects()
        for o in objs:
            o["access_level"] = tmap.get(o["name"].lower(), "READ_DATA")
        return objs
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


_META_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_META_CACHE_TTL = 60.0


def _get_cached_meta(conn_id: str, database: Optional[str] = None, force_refresh: bool = False) -> Dict[str, Any]:
    cache_key = f"{conn_id}::{database or ''}"
    now = time.time()
    if not force_refresh and cache_key in _META_CACHE:
        ts, val = _META_CACHE[cache_key]
        if now - ts < _META_CACHE_TTL:
            return val
    conn_rec = _get_conn_or_404(conn_id, include_password=True, database=database)
    connector = get_connector(conn_rec)
    tables_out = connector.get_bulk_autocomplete_meta()
    vrels = system_db.list_virtual_relations(conn_id)
    result = {"connection_id": conn_id, "database": database or conn_rec.get("database_name") or "", "tables": tables_out, "virtual_relations": vrels}
    _META_CACHE[cache_key] = (now, result)
    return result


@app.get("/api/connections/{conn_id}/autocomplete-meta")
def get_autocomplete_meta(conn_id: str, database: Optional[str] = None, refresh: bool = False) -> Dict[str, Any]:
    """Return full table -> columns/PK/index/FK metadata for smart SQL editor autocomplete (cached 60s)."""
    try:
        return _get_cached_meta(conn_id, database=database, force_refresh=refresh)
    except Exception:
        return {"connection_id": conn_id, "database": database or "", "tables": [], "virtual_relations": []}


@app.post("/api/connections/{conn_id}/sql-hints")
def analyze_sql_hints(conn_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Real-time SQL authoring hints: syntax, table/column checks, index usage, JOIN & SAG2 tips."""
    import difflib
    import sqlglot
    from sqlglot import exp

    sql = str(payload.get("sql") or "").strip()
    if not sql:
        return {"hints": []}

    database = payload.get("database")
    conn_rec = _get_conn_or_404(conn_id, include_password=True, database=database)
    db_type = conn_rec["db_type"].lower()
    if db_type in ("mongodb", "redis"):
        return {"hints": []}

    dialect = SQLGuard.map_dialect(db_type)
    hints: List[Dict[str, Any]] = []

    try:
        stmts = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    except Exception as e:
        return {
            "hints": [
                {
                    "severity": "error",
                    "category": "syntax",
                    "title": "SQL 语法提示",
                    "detail": f"当前语句可能存在语法错误或尚未输入完整：{str(e)[:180]}",
                }
            ]
        }
    if not stmts:
        return {"hints": []}

    stmt = stmts[0]
    cte_names = {cte.alias_or_name.lower() for cte in stmt.find_all(exp.CTE) if cte.alias_or_name}

    # Use fast cached bulk metadata instead of N+1 DB round-trips per keystroke!
    meta = _get_cached_meta(conn_id, database=database)
    all_tables_meta = meta.get("tables") or []
    real_table_map = {t["name"].lower(): t for t in all_tables_meta}
    ref_tables: List[str] = []
    alias_to_table: Dict[str, str] = {}
    for t in stmt.find_all(exp.Table):
        if not t.name:
            continue
        low = t.name.lower()
        if low in cte_names:
            continue
        if real_table_map and low not in real_table_map:
            close = difflib.get_close_matches(low, list(real_table_map.keys()), n=3, cutoff=0.45)
            sug = f"，你是不是想输入：{', '.join(real_table_map[c]['name'] for c in close)}" if close else ""
            hints.append(
                {
                    "severity": "error",
                    "category": "schema",
                    "title": f"未找到表 `{t.name}`",
                    "detail": f"当前库 `{meta.get('database') or conn_rec['name']}` 中不存在表 `{t.name}`{sug}",
                }
            )
        elif low in real_table_map:
            real_name = real_table_map[low]["name"]
            if real_name not in ref_tables:
                ref_tables.append(real_name)
            alias_to_table[low] = real_name
            if t.alias:
                alias_to_table[t.alias.lower()] = real_name

    # Write-safety hints
    if isinstance(stmt, (exp.Update, exp.Delete)) and stmt.args.get("where") is None:
        hints.append(
            {
                "severity": "warning",
                "category": "safety",
                "title": f"高危提醒：`{stmt.__class__.__name__.upper()}` 缺少 WHERE 条件",
                "detail": "不带 WHERE 条件将影响全表所有记录！建议补充精确过滤条件，并点击「提交变更预演与审批」先看 Diff。",
            }
        )
    if isinstance(stmt, exp.Select) and list(stmt.find_all(exp.Star)):
        hints.append(
            {
                "severity": "tip",
                "category": "performance",
                "title": "建议显式指定查询字段替代 `SELECT *`",
                "detail": "显式列出需要的字段可减少网络 IO，并利于覆盖索引优化。",
            }
        )

    schema_by_table = {rt: real_table_map[rt.lower()] for rt in ref_tables if rt.lower() in real_table_map}
    all_valid_cols = {
        c["name"].lower()
        for sc in schema_by_table.values()
        for c in sc.get("columns", [])
    }

    # Check referenced columns
    for col in stmt.find_all(exp.Column):
        cname = (col.name or "").lower()
        if not cname:
            continue
        qual = (col.table or "").lower()
        if qual and qual in alias_to_table:
            rt = alias_to_table[qual]
            sc = schema_by_table.get(rt)
            if sc:
                tcols = [c["name"].lower() for c in sc.get("columns", [])]
                if cname not in tcols:
                    close = difflib.get_close_matches(cname, tcols, n=3, cutoff=0.45)
                    sug = f"，相近字段：{', '.join(close)}" if close else ""
                    hints.append(
                        {
                            "severity": "error",
                            "category": "schema",
                            "title": f"表 `{rt}` 不存在字段 `{col.name}`",
                            "detail": f"请检查字段拼写{sug}",
                        }
                    )
        elif not qual and schema_by_table and cname not in all_valid_cols:
            close = difflib.get_close_matches(cname, list(all_valid_cols), n=3, cutoff=0.5)
            if close:
                hints.append(
                    {
                        "severity": "warning",
                        "category": "schema",
                        "title": f"未识别字段 `{col.name}`",
                        "detail": f"当前涉及表中未找到 `{col.name}`，相近字段：{', '.join(close)}",
                    }
                )

    # Index & JOIN hints for referenced tables
    vrels = meta.get("virtual_relations") or []
    for rt, sc in schema_by_table.items():
        fast_cols = {c["name"] for c in sc.get("columns", []) if c.get("primary_key") or c.get("indexed")}
        if fast_cols:
            hints.append(
                {
                    "severity": "tip",
                    "category": "index",
                    "title": f"表 `{rt}` 可命中索引列",
                    "detail": f"WHERE / JOIN 优先使用主键或索引列：{', '.join(sorted(fast_cols))}",
                }
            )
        if len(ref_tables) == 1:
            join_tips = []
            for fk in sc.get("foreign_keys", []):
                join_tips.append(f"JOIN {fk['to_table']} ON {rt}.{fk['from_column']} = {fk['to_table']}.{fk['to_column']}")
            for vr in vrels:
                if vr["source_table"].lower() == rt.lower():
                    join_tips.append(
                        f"JOIN {vr['target_table']} ON {rt}.{vr['source_column']} = {vr['target_table']}.{vr['target_column']}"
                    )
            if join_tips:
                hints.append(
                    {
                        "severity": "tip",
                        "category": "join",
                        "title": f"`{rt}` 可关联表提示",
                        "detail": "；".join(join_tips[:3]),
                        "suggested_snippet": join_tips[0],
                    }
                )

    # Pull relevant database-scoped knowledge tip for referenced tables
    if ref_tables:
        try:
            sres = sag2_engine.search_multihop(" ".join(ref_tables), conn_id, max_hops=1, top_k=3, database=database)
            for ch in sres.get("evidence_chunks", []):
                if ch.get("source_type") in ("business_rule", "data_profile"):
                    raw_lines = [ln.strip() for ln in ch["content"].splitlines() if ln.strip() and not ln.strip().startswith("#")]
                    snippet = re.sub(r"[*`]+", "", " ".join(raw_lines[:3]))[:160]
                    hints.append(
                        {
                            "severity": "tip",
                            "category": "sag2",
                            "title": f"知识库提示：《{ch['title']}》",
                            "detail": snippet,
                        }
                    )
                    break
        except Exception:
            pass

    return {"hints": hints[:8]}


@app.get("/api/connections/{conn_id}/objects/{object_name}/schema")
def get_object_schema(conn_id: str, object_name: str, database: Optional[str] = None) -> Dict[str, Any]:
    conn_rec = _get_conn_or_404(conn_id, include_password=True, database=database)
    tmap, cmap = system_db.get_permissions(conn_id)
    try:
        schema = get_connector(conn_rec).get_object_schema(object_name)
        schema["access_level"] = tmap.get(object_name.lower(), "READ_DATA")
        schema["column_policies"] = cmap.get(object_name.lower(), {})
        schema["virtual_relations"] = [
            r
            for r in system_db.list_virtual_relations(conn_id)
            if r["source_table"].lower() == object_name.lower() or r["target_table"].lower() == object_name.lower()
        ]
        return schema
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/connections/{conn_id}/objects/{object_name}/data")
def browse_data(
    conn_id: str,
    object_name: str,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    where: Optional[str] = None,
    order_by: Optional[str] = None,
    ai_mask: bool = False,
    database: Optional[str] = None,
) -> Dict[str, Any]:
    conn_rec = _get_conn_or_404(conn_id, include_password=True, database=database)
    tmap, cmap = system_db.get_permissions(conn_id)
    if ai_mask and tmap.get(object_name.lower(), "READ_DATA") in ("NONE", "METADATA_ONLY"):
        raise HTTPException(
            status_code=403,
            detail=f"对象 `{object_name}` 对 AI 权限为 `{tmap.get(object_name.lower(), 'READ_DATA')}`，AI 视角禁止读取数据",
        )
    try:
        data = get_connector(conn_rec).browse_data(object_name, limit=limit, offset=offset, where=where, order_by=order_by)
        if ai_mask:
            cols, rows, notes = apply_policies_to_rows(
                data["columns"], data["rows"], cmap.get(object_name.lower(), {}), mode="AI_VIEW"
            )
            data["columns"] = cols
            data["rows"] = rows
            data["masked_notes"] = notes
        else:
            data["masked_notes"] = []
        return data
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/connections/{conn_id}/objects/{object_name}/profile")
def profile_object(conn_id: str, object_name: str, database: Optional[str] = None) -> List[Dict[str, Any]]:
    conn_rec = _get_conn_or_404(conn_id, include_password=True, database=database)
    try:
        return get_connector(conn_rec).profile_object(object_name)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/connections/{conn_id}/query")
def execute_query(conn_id: str, req: QueryRequest) -> Dict[str, Any]:
    conn_rec = _get_conn_or_404(conn_id, include_password=True, database=req.database)
    tmap, cmap = system_db.get_permissions(conn_id)
    db_type = conn_rec["db_type"].lower()
    connector = get_connector(conn_rec)

    try:
        if db_type == "mongodb":
            NoSQLGuard.validate_mongo(req.sql, tmap, caller_mode="AI_READ" if req.mode == "AI_PREVIEW_MASKED" else "HUMAN_READ")
            res = connector.execute_readonly(req.sql, limit=req.limit)
            res["masked_notes"] = []
            res["explain"] = connector.explain_query(req.sql) if req.explain else None
            return res

        if db_type == "redis":
            NoSQLGuard.validate_redis(req.sql, tmap, caller_mode="AI_READ" if req.mode == "AI_PREVIEW_MASKED" else "HUMAN_READ")
            res = connector.execute_readonly(req.sql, limit=req.limit)
            res["masked_notes"] = []
            res["explain"] = connector.explain_query(req.sql) if req.explain else None
            return res

        caller_mode = "AI_READ" if req.mode == "AI_PREVIEW_MASKED" else "HUMAN_READ"
        check = SQLGuard.analyze_and_authorize(
            req.sql,
            db_type=db_type,
            table_permissions=tmap,
            column_policies=cmap,
            caller_mode=caller_mode,
            default_limit=req.limit,
        )
        if caller_mode == "HUMAN_READ" and check["category"] != "READ":
            mres = connector.execute_mutation_in_transaction(
                req.sql,
                expected_affected=None,
                is_ddl=(check.get("category") == "DDL"),
            )
            affected = int(mres.get("affected_rows", 0))
            lat = mres.get("latency_ms", 0)
            system_db.append_audit_log(
                actor="HUMAN",
                action="HUMAN_DIRECT_WRITE",
                outcome="EXECUTED",
                target=",".join(check.get("target_tables") or check.get("tables") or []) or req.sql[:80],
                connection_id=conn_id,
                detail={"subtype": check["subtype"], "affected_rows": affected, "sql": req.sql[:500]},
            )
            return {
                "columns": ["status", "operation", "affected_rows", "latency_ms"],
                "rows": [{"status": "执行成功", "operation": check["subtype"], "affected_rows": affected, "latency_ms": lat}],
                "row_count": affected,
                "latency_ms": lat,
                "masked_notes": [],
                "rewritten_sql": req.sql.strip(),
                "explain": None,
            }

        res = connector.execute_readonly(check["rewritten_sql"], limit=req.limit)
        if req.mode == "AI_PREVIEW_MASKED":
            cols, rows, notes = apply_policies_to_rows(
                res["columns"], res["rows"], check["masked_columns_in_scope"], mode="AI_VIEW"
            )
            res["columns"] = cols
            res["rows"] = rows
            res["masked_notes"] = notes
        else:
            res["masked_notes"] = []
        res["rewritten_sql"] = check["rewritten_sql"]
        res["explain"] = connector.explain_query(check["rewritten_sql"]) if req.explain else None
        return res
    except SecurityViolationError as sve:
        system_db.append_audit_log(
            actor=req.mode,
            action="QUERY_BLOCKED",
            outcome="BLOCKED",
            target=req.sql[:80],
            connection_id=conn_id,
            detail={"code": sve.code, "reason": str(sve)},
        )
        raise HTTPException(status_code=403, detail={"code": sve.code, "message": str(sve), "details": sve.details})
    except Exception as e:
        raise HTTPException(status_code=400, detail={"code": "EXEC_ERROR", "message": str(e)})


# ---------- Export SQL / CSV / JSON, Import SQL & Backup ----------

def _sql_escape_val(v: Any) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float)):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


def _build_sql_dump(conn_rec: Dict[str, Any], table: Optional[str] = None, include_data: bool = True) -> Dict[str, Any]:
    connector = get_connector(conn_rec)
    db_type = conn_rec["db_type"].lower()
    if db_type in ("mongodb", "redis"):
        raise ValueError("SQL 转储仅适用于关系型数据库")

    def q(ident: str) -> str:
        parts = [p.strip() for p in ident.split(".") if p.strip()]
        if db_type in ("mysql", "mariadb", "doris"):
            return ".".join(f"`{p.replace('`', '``')}`" for p in parts)
        if db_type == "mssql":
            return ".".join(f"[{p.replace(']', ']]')}]" for p in parts)
        return ".".join(f'"{p.replace(chr(34), chr(34) * 2)}"' for p in parts)

    target_tables: List[str] = []
    if table and table.strip():
        target_tables = [table.strip()]
    else:
        target_tables = [o["name"] for o in connector.list_objects() if o.get("object_type") == "table"]

    lines: List[str] = [
        f"-- sql-tools SQL Dump",
        f"-- Connection: {conn_rec['name']} ({conn_rec['db_type']})",
        f"-- Database: {conn_rec.get('database_name') or 'default'}",
        "",
    ]
    total_rows = 0
    for tname in target_tables:
        try:
            sc = connector.get_object_schema(tname)
        except Exception:
            continue
        lines.append(f"-- ----------------------------")
        lines.append(f"-- Table structure for {tname}")
        lines.append(f"-- ----------------------------")
        ddl = (sc.get("ddl") or "").strip()
        if ddl:
            lines.append(ddl.rstrip(";") + ";")
        else:
            cols_def = ", ".join(f"{q(c['name'])} {c['data_type']}" for c in sc.get("columns", []))
            lines.append(f"CREATE TABLE {q(tname)} ({cols_def});")
        lines.append("")

        if include_data:
            try:
                data = connector.browse_data(tname, limit=1000, offset=0)
                rows = data.get("rows") or []
                cols = data.get("columns") or []
                if rows and cols:
                    lines.append(f"-- Records of {tname} ({len(rows)} rows)")
                    cols_sql = ", ".join(q(c) for c in cols)
                    for r in rows:
                        vals_sql = ", ".join(_sql_escape_val(r.get(c)) for c in cols)
                        lines.append(f"INSERT INTO {q(tname)} ({cols_sql}) VALUES ({vals_sql});")
                    lines.append("")
                    total_rows += len(rows)
            except Exception:
                pass

    db_label = (conn_rec.get("database_name") or conn_rec["name"]).replace(" ", "_")
    suffix = f"_{table}" if table else ""
    mode_tag = "full" if include_data else "schema"
    return {
        "filename": f"{db_label}{suffix}_{mode_tag}.sql",
        "sql": "\n".join(lines),
        "table_count": len(target_tables),
        "row_count": total_rows,
    }


@app.get("/api/connections/{conn_id}/export-sql")
def export_sql(
    conn_id: str,
    database: Optional[str] = None,
    table: Optional[str] = None,
    include_data: bool = True,
) -> Dict[str, Any]:
    conn_rec = _get_conn_or_404(conn_id, include_password=True, database=database)
    try:
        res = _build_sql_dump(conn_rec, table=table, include_data=include_data)
        system_db.append_audit_log(
            actor="local_admin",
            action="EXPORT_SQL",
            outcome="SUCCESS",
            target=table or (database or conn_rec["name"]),
            connection_id=conn_id,
            detail={"tables": res["table_count"], "rows": res["row_count"], "include_data": include_data},
        )
        return res
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/connections/{conn_id}/export-data")
def export_table_data(
    conn_id: str,
    table: str,
    format: str = "csv",
    database: Optional[str] = None,
) -> Dict[str, Any]:
    import csv
    import io
    import json as _json

    conn_rec = _get_conn_or_404(conn_id, include_password=True, database=database)
    try:
        data = get_connector(conn_rec).browse_data(table, limit=1000, offset=0)
        cols = data.get("columns") or []
        rows = data.get("rows") or []
        if format.lower() == "json":
            return {
                "filename": f"{table}.json",
                "mime_type": "application/json",
                "content": _json.dumps(rows, ensure_ascii=False, indent=2, default=str),
                "row_count": len(rows),
            }
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=cols)
        writer.writeheader()
        for r in rows:
            writer.writerow({c: "" if r.get(c) is None else r.get(c) for c in cols})
        return {
            "filename": f"{table}.csv",
            "mime_type": "text/csv;charset=utf-8",
            "content": "\ufeff" + buf.getvalue(),
            "row_count": len(rows),
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/connections/{conn_id}/backup")
def backup_database(conn_id: str, database: Optional[str] = None) -> Dict[str, Any]:
    from datetime import datetime
    from pathlib import Path

    conn_rec = _get_conn_or_404(conn_id, include_password=True, database=database)
    try:
        dump = _build_sql_dump(conn_rec, table=None, include_data=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_dir = system_db.db_path.parent / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        fname = f"backup_{ts}_{dump['filename']}"
        fpath = backup_dir / fname
        fpath.write_text(dump["sql"], encoding="utf-8")
        system_db.append_audit_log(
            actor="local_admin",
            action="DATABASE_BACKUP",
            outcome="SUCCESS",
            target=str(fpath),
            connection_id=conn_id,
            detail={"tables": dump["table_count"], "rows": dump["row_count"]},
        )
        return {
            "ok": True,
            "filename": fname,
            "backup_path": str(fpath),
            "size_bytes": fpath.stat().st_size,
            "table_count": dump["table_count"],
            "row_count": dump["row_count"],
            "sql": dump["sql"],
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/connections/{conn_id}/import-sql")
def import_sql(conn_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    sql_text = str(payload.get("sql") or "").strip()
    database = payload.get("database")
    filename = str(payload.get("filename") or "imported.sql")
    if not sql_text:
        raise HTTPException(status_code=400, detail="导入的 SQL 内容不能为空")
    conn_rec = _get_conn_or_404(conn_id, include_password=True, database=database)
    try:
        # Strip pure SQL comment lines before execution
        clean_lines = [ln for ln in sql_text.splitlines() if not ln.strip().startswith("--")]
        clean_sql = "\n".join(clean_lines).strip()
        res = get_connector(conn_rec).execute_mutation_in_transaction(clean_sql, expected_affected=None, is_ddl=True)
        system_db.append_audit_log(
            actor="local_admin",
            action="IMPORT_SQL",
            outcome="SUCCESS",
            target=filename,
            connection_id=conn_id,
            detail={"affected_rows": res.get("affected_rows", 0), "database": database},
        )
        return {
            "ok": True,
            "filename": filename,
            "affected_rows": res.get("affected_rows", 0),
            "latency_ms": res.get("latency_ms", 0),
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"导入 SQL 执行失败: {e}")


# ---------- Permissions & Masking ----------

@app.get("/api/connections/{conn_id}/permissions")
def get_permissions(conn_id: str, database: Optional[str] = None) -> Dict[str, Any]:
    conn_rec = _get_conn_or_404(conn_id, include_password=True, database=database)
    tmap, cmap = system_db.get_permissions(conn_id)
    connector = get_connector(conn_rec)
    tables: List[Dict[str, Any]] = []
    try:
        objs = [o for o in connector.list_objects() if o.get("object_type") in ("table", "view", "collection", "key_prefix")]
        for o in objs:
            name = o["name"]
            schema = connector.get_object_schema(name)
            t_cpol = cmap.get(name.lower(), {})
            cols = []
            for c in schema.get("columns", []):
                cp = t_cpol.get(c["name"].lower(), {})
                cols.append(
                    {
                        "column_name": c["name"],
                        "data_type": c["data_type"],
                        "primary_key": c.get("primary_key", False),
                        "policy": cp.get("policy", "PLAIN"),
                        "mask_type": cp.get("mask_type", "PARTIAL"),
                        "reason": cp.get("reason", ""),
                    }
                )
            tables.append(
                {
                    "object_name": name,
                    "object_type": o.get("object_type", "table"),
                    "row_count": o.get("row_count"),
                    "access_level": tmap.get(name.lower(), "READ_DATA"),
                    "columns": cols,
                }
            )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"connection_id": conn_id, "tables": tables}


@app.put("/api/connections/{conn_id}/permissions")
def update_permissions(conn_id: str, req: PermissionsBulkUpdate) -> Dict[str, Any]:
    _get_conn_or_404(conn_id)
    for t in req.tables:
        system_db.set_table_permission(
            conn_id,
            t.object_name,
            t.access_level,
            [c.model_dump() for c in t.columns],
        )
    # Re-sync SAG2 so newly revoked NONE tables / BLOCK columns are immediately purged!
    sync_info = sag2_engine.sync_connection_knowledge(conn_id)
    system_db.append_audit_log(
        actor="local_admin",
        action="PERMISSIONS_UPDATED",
        outcome="SUCCESS",
        target=f"{len(req.tables)} objects",
        connection_id=conn_id,
        detail=sync_info,
    )
    return {"ok": True, "sag2_sync": sync_info}


@app.post("/api/connections/{conn_id}/permissions/auto-detect")
def auto_detect_permissions(conn_id: str) -> Dict[str, Any]:
    conn_rec = _get_conn_or_404(conn_id, include_password=True)
    connector = get_connector(conn_rec)
    results = []
    for o in connector.list_objects():
        schema = connector.get_object_schema(o["name"])
        recs = auto_detect_sensitive_columns(schema.get("columns", []))
        sensitive = [r for r in recs if r["policy"] != "PLAIN"]
        if sensitive:
            results.append({"object_name": o["name"], "columns": recs})
    return {"recommendations": results}


# ---------- Virtual Relations ----------

@app.get("/api/connections/{conn_id}/relations")
def list_relations(conn_id: str) -> List[Dict[str, Any]]:
    _get_conn_or_404(conn_id)
    return system_db.list_virtual_relations(conn_id)


@app.post("/api/connections/{conn_id}/relations")
def add_relation(conn_id: str, req: VirtualRelationCreate) -> Dict[str, Any]:
    _get_conn_or_404(conn_id)
    rel = system_db.add_virtual_relation(conn_id, req.model_dump())
    sag2_engine.sync_connection_knowledge(conn_id)
    return rel


@app.delete("/api/relations/{rel_id}")
def delete_relation(rel_id: str) -> Dict[str, Any]:
    ok = system_db.delete_virtual_relation(rel_id)
    if not ok:
        raise HTTPException(status_code=404, detail="关系不存在")
    return {"ok": True}


# ---------- SAG2 Knowledge Base ----------

@app.get("/api/knowledge/docs")
def list_knowledge_docs(connection_id: Optional[str] = None) -> List[Dict[str, Any]]:
    return system_db.list_knowledge_docs(connection_id)


@app.post("/api/knowledge/docs")
def create_knowledge_doc(req: KnowledgeDocCreate) -> Dict[str, Any]:
    doc = system_db.upsert_knowledge_doc(req.model_dump())
    if req.connection_id:
        target_db = next(
            (t[3:].strip() for t in (req.tags or []) if isinstance(t, str) and t.lower().startswith("db:") and len(t) > 3),
            None,
        )
        sag2_engine.sync_connection_knowledge(req.connection_id, database=target_db)
    return doc


@app.delete("/api/knowledge/docs/{doc_id}")
def delete_knowledge_doc(doc_id: str) -> Dict[str, Any]:
    ok = system_db.delete_knowledge_doc(doc_id)
    if not ok:
        raise HTTPException(status_code=404, detail="文档不存在")
    return {"ok": True}


@app.post("/api/knowledge/sync/{conn_id}")
def sync_knowledge(conn_id: str, database: Optional[str] = None) -> Dict[str, Any]:
    _get_conn_or_404(conn_id)
    return sag2_engine.sync_connection_knowledge(conn_id, database=database)


@app.post("/api/knowledge/build-from-db/{conn_id}")
def build_knowledge_from_db(conn_id: str, database: Optional[str] = None) -> Dict[str, Any]:
    _get_conn_or_404(conn_id)
    try:
        return sag2_engine.build_data_knowledge_from_db(conn_id, use_llm=True, database=database)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/knowledge/stats/{conn_id}")
def knowledge_stats(conn_id: str, database: Optional[str] = None) -> Dict[str, Any]:
    _get_conn_or_404(conn_id)
    return sag2_engine.get_index_stats(conn_id, database=database)


@app.post("/api/knowledge/search")
def search_knowledge(req: KnowledgeSearchRequest) -> Dict[str, Any]:
    _get_conn_or_404(req.connection_id)
    return sag2_engine.search_multihop(
        query=req.query,
        connection_id=req.connection_id,
        max_hops=req.max_hops,
        top_k=req.top_k,
        database=req.database,
    )


# ---------- Human-in-the-Loop Review & Audit ----------

@app.post("/api/reviews/propose")
def propose_review(req: ProposalCreateRequest) -> Dict[str, Any]:
    try:
        return dry_run_engine.propose_mutation(
            connection_id=req.connection_id,
            statement=req.statement,
            title=req.title,
            business_intent=req.business_intent,
            source=req.source,
            sag2_evidence_refs=req.sag2_evidence_refs,
            database=req.database,
        )
    except SecurityViolationError as sve:
        raise HTTPException(status_code=403, detail={"code": sve.code, "message": str(sve)})
    except Exception as e:
        raise HTTPException(status_code=400, detail={"code": "DRY_RUN_ERROR", "message": str(e)})


@app.get("/api/reviews")
def list_reviews(connection_id: Optional[str] = None, status: Optional[str] = None) -> List[Dict[str, Any]]:
    return system_db.list_proposals(conn_id=connection_id, status=status)


@app.get("/api/reviews/{proposal_id}")
def get_review(proposal_id: str) -> Dict[str, Any]:
    prop = system_db.get_proposal(proposal_id)
    if not prop:
        raise HTTPException(status_code=404, detail="审批单不存在")
    return prop


@app.post("/api/reviews/{proposal_id}/approve")
def approve_review(proposal_id: str, req: ProposalApproveRequest) -> Dict[str, Any]:
    try:
        return dry_run_engine.approve_and_execute(
            proposal_id=proposal_id,
            reviewer=req.reviewer,
            reviewer_comment=req.reviewer_comment,
            confirm_token=req.confirm_token,
        )
    except PermissionError as pe:
        raise HTTPException(status_code=403, detail=str(pe))
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@app.post("/api/reviews/{proposal_id}/reject")
def reject_review(proposal_id: str, req: ProposalRejectRequest) -> Dict[str, Any]:
    try:
        return dry_run_engine.reject_proposal(
            proposal_id=proposal_id,
            reviewer=req.reviewer,
            reviewer_comment=req.reviewer_comment,
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@app.post("/api/reviews/{proposal_id}/rollback")
def rollback_review(proposal_id: str, req: ProposalRollbackRequest) -> Dict[str, Any]:
    try:
        return dry_run_engine.rollback_proposal(
            proposal_id=proposal_id,
            reviewer=req.reviewer,
            reason=req.reason,
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@app.get("/api/audit-logs")
def list_audit_logs(connection_id: Optional[str] = None, limit: int = Query(200, ge=1, le=500)) -> List[Dict[str, Any]]:
    return system_db.list_audit_logs(conn_id=connection_id, limit=limit)


# ---------- LLM Settings, Mainstream Providers & AI Copilot ----------

LLM_PROVIDER_PRESETS: List[Dict[str, Any]] = [
    {
        "provider_type": "openai",
        "label": "OpenAI",
        "api_format": "openai",
        "base_url": "https://api.openai.com/v1",
        "models": ["gpt-4o", "gpt-4o-mini", "gpt-4.1", "o3-mini"],
        "requires_key": True,
    },
    {
        "provider_type": "deepseek",
        "label": "DeepSeek",
        "api_format": "openai",
        "base_url": "https://api.deepseek.com/v1",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "requires_key": True,
    },
    {
        "provider_type": "anthropic",
        "label": "Anthropic Claude",
        "api_format": "anthropic",
        "base_url": "https://api.anthropic.com/v1",
        "models": ["claude-sonnet-4-20250514", "claude-3-7-sonnet-20250219", "claude-3-5-haiku-20241022"],
        "requires_key": True,
    },
    {
        "provider_type": "gemini",
        "label": "Google Gemini",
        "api_format": "openai",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "models": ["gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.0-flash"],
        "requires_key": True,
    },
    {
        "provider_type": "qwen",
        "label": "通义千问 (阿里云百炼)",
        "api_format": "openai",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": ["qwen-max", "qwen-plus", "qwen-coder-plus", "qwen-turbo"],
        "requires_key": True,
    },
    {
        "provider_type": "zhipu",
        "label": "智谱 GLM (BigModel)",
        "api_format": "openai",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "models": ["glm-4-plus", "glm-4-air", "glm-4-flash"],
        "requires_key": True,
    },
    {
        "provider_type": "moonshot",
        "label": "Moonshot Kimi",
        "api_format": "openai",
        "base_url": "https://api.moonshot.cn/v1",
        "models": ["moonshot-v1-8k", "moonshot-v1-32k", "moonshot-v1-128k"],
        "requires_key": True,
    },
    {
        "provider_type": "doubao",
        "label": "火山引擎 豆包 (Ark)",
        "api_format": "openai",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "models": ["doubao-1-5-pro-32k-250115", "doubao-pro-32k"],
        "requires_key": True,
    },
    {
        "provider_type": "minimax",
        "label": "MiniMax (稀宇科技)",
        "api_format": "openai",
        "base_url": "https://api.minimaxi.com/v1",
        "models": ["MiniMax-M1", "MiniMax-Text-01", "abab6.5s-chat"],
        "requires_key": True,
    },
    {
        "provider_type": "ollama",
        "label": "本地 Ollama",
        "api_format": "openai",
        "base_url": "http://127.0.0.1:11434/v1",
        "models": ["qwen2.5-coder:7b", "deepseek-r1:8b", "llama3.1:8b"],
        "requires_key": False,
    },
    {
        "provider_type": "custom",
        "label": "自定义供应商 (OpenAI / Anthropic 兼容)",
        "api_format": "openai",
        "base_url": "",
        "models": [],
        "requires_key": True,
    },
]


@app.get("/api/settings/llm/providers")
def list_llm_providers() -> List[Dict[str, Any]]:
    return LLM_PROVIDER_PRESETS


@app.get("/api/settings/llm")
def get_llm_settings() -> Dict[str, Any]:
    return system_db.get_llm_settings(include_key=False)


@app.put("/api/settings/llm")
def save_llm_settings(req: LLMSettingsUpdate) -> Dict[str, Any]:
    return system_db.save_llm_settings(req.model_dump())


@app.post("/api/settings/llm/profiles")
def upsert_llm_profile(req: LLMProviderProfile) -> Dict[str, Any]:
    return system_db.upsert_llm_profile(req.model_dump())


@app.post("/api/settings/llm/profiles/{pid}/activate")
def activate_llm_profile(pid: str) -> Dict[str, Any]:
    res = system_db.activate_llm_profile(pid)
    if not res:
        raise HTTPException(status_code=404, detail="模型供应商配置不存在")
    return res


@app.delete("/api/settings/llm/profiles/{pid}")
def delete_llm_profile(pid: str) -> Dict[str, Any]:
    ok = system_db.delete_llm_profile(pid)
    if not ok:
        raise HTTPException(status_code=404, detail="模型供应商配置不存在")
    return {"ok": True}


@app.post("/api/settings/llm/test")
def test_llm_connection(req: LLMTestRequest) -> Dict[str, Any]:
    import httpx
    import time

    t0 = time.perf_counter()
    effective_key = (req.api_key or "").strip()
    if not effective_key:
        if req.profile_id:
            prof = next(
                (p for p in system_db.list_llm_profiles(include_key=True) if p["id"] == req.profile_id),
                None,
            )
            if prof:
                effective_key = (prof.get("api_key") or "").strip()
        if not effective_key:
            cur = system_db.get_llm_settings(include_key=True)
            if cur.get("base_url", "").rstrip("/") == req.base_url.rstrip("/"):
                effective_key = (cur.get("api_key") or "").strip()

    try:
        headers: Dict[str, str] = {
            "Content-Type": "application/json",
            "Connection": "close",
            "Accept-Encoding": "identity",
            **(req.custom_headers or {}),
        }
        with httpx.Client(http2=False, timeout=httpx.Timeout(30.0, connect=10.0)) as client:
            if req.api_format == "anthropic":
                headers["x-api-key"] = effective_key
                if effective_key:
                    headers["Authorization"] = f"Bearer {effective_key}"
                headers["anthropic-version"] = "2023-06-01"
                base = req.base_url.rstrip("/")
                if base.endswith("/messages"):
                    url = base
                elif base.endswith("/v1"):
                    url = base + "/messages"
                else:
                    url = base + "/v1/messages"
                resp = client.post(
                    url,
                    headers=headers,
                    json={"model": req.model, "max_tokens": 16, "messages": [{"role": "user", "content": "ping"}]},
                )
            else:
                if effective_key:
                    headers["Authorization"] = f"Bearer {effective_key}"
                base = req.base_url.rstrip("/")
                url = base if base.endswith("/chat/completions") else base + "/chat/completions"
                resp = client.post(
                    url,
                    headers=headers,
                    json={"model": req.model, "max_tokens": 16, "stream": False, "messages": [{"role": "user", "content": "ping"}]},
                )
        latency = round((time.perf_counter() - t0) * 1000, 2)
        if resp.status_code == 200:
            return {"ok": True, "latency_ms": latency, "message": f"连通成功 ({latency}ms)"}
        return {"ok": False, "latency_ms": latency, "message": f"HTTP {resp.status_code}: {resp.text[:240]}"}
    except Exception as e:
        return {"ok": False, "latency_ms": 0, "message": str(e)}


@app.post("/api/copilot/chat")
def copilot_chat(req: CopilotChatRequest) -> Dict[str, Any]:
    _get_conn_or_404(req.connection_id)
    return copilot_agent.chat(req.connection_id, req.message, req.history, database=req.database)


@app.post("/api/copilot/feedback")
def copilot_feedback(req: CopilotFeedbackRequest) -> Dict[str, Any]:
    _get_conn_or_404(req.connection_id)
    return sag2_engine.record_copilot_feedback(
        connection_id=req.connection_id,
        rating=req.rating,
        user_query=req.user_query,
        assistant_reply=req.assistant_reply,
        sql=req.sql,
        correction_note=req.correction_note,
        database=req.database,
    )


# ---------- Cloud-Drive Folder Sync (Encrypted Snapshots) ----------


@app.get("/api/settings/sync")
def get_sync_settings() -> Dict[str, Any]:
    return system_db.get_sync_settings(include_passphrase=False)


@app.put("/api/settings/sync")
def save_sync_settings(req: SyncSettingsUpdate) -> Dict[str, Any]:
    return system_db.save_sync_settings(req.model_dump())


@app.post("/api/sync/push")
def sync_push(req: Optional[SyncRunRequest] = None) -> Dict[str, Any]:
    try:
        return sync_manager.push(
            sync_dir_override=req.sync_dir if req else None,
            passphrase_override=req.passphrase if req else None,
        )
    except Exception as e:
        system_db.record_sync_result("error", str(e))
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/sync/pull")
def sync_pull(req: Optional[SyncRunRequest] = None) -> Dict[str, Any]:
    try:
        return sync_manager.pull(
            sync_dir_override=req.sync_dir if req else None,
            passphrase_override=req.passphrase if req else None,
        )
    except Exception as e:
        system_db.record_sync_result("error", str(e))
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/sync/now")
def sync_now(req: Optional[SyncRunRequest] = None) -> Dict[str, Any]:
    try:
        return sync_manager.sync_now(
            sync_dir_override=req.sync_dir if req else None,
            passphrase_override=req.passphrase if req else None,
        )
    except Exception as e:
        system_db.record_sync_result("error", str(e))
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/sync/auto-exit")
def sync_auto_exit() -> Dict[str, Any]:
    """Best-effort two-way sync (pull-merge then push) triggered right before app quit."""
    cfg = system_db.get_sync_settings(include_passphrase=True)
    if not cfg.get("enabled") or not cfg.get("auto_sync_on_exit") or not cfg.get("sync_dir"):
        return {"ok": True, "skipped": True}
    try:
        return sync_manager.sync_now()
    except Exception as e:
        system_db.record_sync_result("error", str(e))
        return {"ok": False, "error": str(e)}
