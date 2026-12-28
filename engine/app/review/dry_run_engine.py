"""DryRunEngine: deterministic before/after diff, risk grading, impact explanation, drift abort & rollback."""

import copy
import json
import re
from typing import Any, Dict, List, Optional, Tuple

import httpx
import sqlglot
from sqlglot import exp

from app.connectors.base import RowDriftError
from app.connectors.factory import get_connector
from app.connectors.sqlite_connector import SQLiteConnector
from app.knowledge.sag2_engine import SAG2Engine
from app.security.masker import apply_policies_to_rows
from app.security.nosql_guard import NoSQLGuard
from app.security.sql_guard import SQLGuard
from app.store.system_db import SystemDB, utc_now_iso


def _sql_literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    escaped = str(value).replace("'", "''")
    return f"'{escaped}'"


def _quote_ident(name: str, db_type: str) -> str:
    if db_type in ("mysql", "mariadb"):
        return "`" + str(name).replace("`", "``") + "`"
    return '"' + str(name).replace('"', '""') + '"'


def _safe_eval_expr(expr_node: exp.Expression, row: Dict[str, Any]) -> Any:
    """Evaluate simple UPDATE SET RHS expressions against a pre-mutation row."""
    if isinstance(expr_node, exp.Null):
        return None
    if isinstance(expr_node, exp.Literal):
        if expr_node.is_number:
            txt = expr_node.this
            return float(txt) if "." in txt else int(txt)
        return expr_node.this
    if isinstance(expr_node, exp.Boolean):
        return bool(expr_node.this)
    if isinstance(expr_node, exp.Neg) and isinstance(expr_node.this, exp.Literal) and expr_node.this.is_number:
        txt = expr_node.this.this
        return -float(txt) if "." in txt else -int(txt)
    if isinstance(expr_node, exp.Column):
        return row.get(expr_node.name)
    if isinstance(expr_node, exp.Add):
        left = _safe_eval_expr(expr_node.this, row)
        right = _safe_eval_expr(expr_node.expression, row)
        if isinstance(left, (int, float)) and isinstance(right, (int, float)):
            return left + right
    if isinstance(expr_node, exp.Sub):
        left = _safe_eval_expr(expr_node.this, row)
        right = _safe_eval_expr(expr_node.expression, row)
        if isinstance(left, (int, float)) and isinstance(right, (int, float)):
            return left - right
    if isinstance(expr_node, exp.Mul):
        left = _safe_eval_expr(expr_node.this, row)
        right = _safe_eval_expr(expr_node.expression, row)
        if isinstance(left, (int, float)) and isinstance(right, (int, float)):
            return round(left * right, 4)
    return f"<EXPR: {expr_node.sql()}>"


def _apply_mongo_update(doc: Dict[str, Any], update_spec: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(doc)
    for k, v in (update_spec.get("$set") or {}).items():
        out[k] = v
    for k, v in (update_spec.get("$inc") or {}).items():
        cur = out.get(k, 0)
        if isinstance(cur, (int, float)) and isinstance(v, (int, float)):
            out[k] = cur + v
    for k in (update_spec.get("$unset") or {}).keys():
        out.pop(k, None)
    return out


class DryRunEngine:
    def __init__(self, system_db: SystemDB, sag2_engine: SAG2Engine) -> None:
        self.system_db = system_db
        self.sag2_engine = sag2_engine

    def _compute_risk(
        self,
        op_category: str,
        op_subtype: str,
        has_where: bool,
        expected_affected: Optional[int],
        affected_pct: Optional[float],
        uses_full_scan: bool,
        env_tag: str,
        extra_reasons: Optional[List[str]] = None,
    ) -> Tuple[str, List[str], Optional[str]]:
        reasons: List[str] = list(extra_reasons or [])
        score = 0

        if env_tag == "PROD":
            score += 2
            reasons.append("目标为生产环境 (PROD) 数据库，风险等级自动上调")

        if op_subtype in ("DROP", "TRUNCATE", "FLUSHDB", "FLUSHALL"):
            score += 5
            reasons.append(f"高危不可逆操作 `{op_subtype}`（结构或全量数据将被清空/销毁）")
        elif op_subtype == "ALTER":
            score += 3
            reasons.append("DDL 表结构变更在某些引擎上会触发隐式提交或短时锁表")

        if op_subtype in ("UPDATE", "DELETE", "updateMany", "deleteMany") and not has_where:
            score += 5
            reasons.append("缺少 WHERE / Filter 条件！将影响全表所有记录")

        if op_subtype in ("DELETE", "deleteMany"):
            score += 2
            reasons.append("涉及数据删除操作，请仔细核对被删除记录与外键依赖")

        if expected_affected is not None:
            if expected_affected > 100:
                score += 4
                reasons.append(f"预计影响 {expected_affected} 行，属于大批量变更")
            elif expected_affected > 10:
                score += 2
                reasons.append(f"预计影响 {expected_affected} 行记录")
            elif expected_affected == 0:
                reasons.append("当前筛选条件未命中任何记录（影响 0 行）")

        if affected_pct is not None and affected_pct >= 50.0 and expected_affected and expected_affected > 1:
            score += 3
            reasons.append(f"影响范围占全表比例高达 {affected_pct:.1f}%")

        if uses_full_scan and expected_affected and expected_affected > 20:
            score += 1
            reasons.append("执行计划检测到全表扫描，大表执行时可能产生锁等待")

        if not reasons:
            reasons.append("操作影响范围小且具备明确过滤条件与回滚快照")

        if score >= 5:
            level = "CRITICAL"
        elif score >= 3:
            level = "HIGH"
        elif score >= 1:
            level = "MEDIUM"
        else:
            level = "LOW"

        confirm_token: Optional[str] = None
        if level in ("HIGH", "CRITICAL"):
            if op_subtype in ("DROP", "TRUNCATE", "FLUSHDB", "FLUSHALL"):
                confirm_token = "CONFIRM_DESTRUCTIVE"
            elif expected_affected is not None:
                confirm_token = str(expected_affected)
            else:
                confirm_token = "CONFIRM"
        return level, reasons, confirm_token

    def _build_impact_explanation(
        self,
        title: str,
        business_intent: str,
        conn_rec: Dict[str, Any],
        op_subtype: str,
        target_objects: List[str],
        expected_affected: Optional[int],
        table_total: Optional[int],
        affected_pct: Optional[float],
        diff_rows: List[Dict[str, Any]],
        risk_level: str,
        risk_reasons: List[str],
        rollback_sql: str,
        explain_summary: Dict[str, Any],
        sag2_notes: List[str],
    ) -> str:
        targets = ", ".join(target_objects) or "未知对象"
        changed_fields: List[str] = []
        sample_transitions: List[str] = []
        for dr in diff_rows[:5]:
            for f in dr.get("changed_fields", []):
                if f not in changed_fields:
                    changed_fields.append(f)
            if dr.get("changed_fields"):
                f0 = dr["changed_fields"][0]
                before_obj = dr.get("before")
                after_obj = dr.get("after")
                if before_obj is None:
                    sample_transitions.append(f"PK={dr.get('pk')}: 新增记录 `{f0}` = {after_obj.get(f0)!r}" if after_obj else f"PK={dr.get('pk')}: 新增记录")
                elif after_obj is None:
                    sample_transitions.append(f"PK={dr.get('pk')}: 删除记录（`{f0}` = {before_obj.get(f0)!r}）")
                else:
                    b = before_obj.get(f0)
                    a = after_obj.get(f0)
                    sample_transitions.append(f"PK={dr.get('pk')}: `{f0}` {b!r} → {a!r}")

        lines = [
            f"### 1. 变更意图与作用对象",
            f"- **变更标题**：{title}",
            f"- **目标环境**：`{conn_rec['name']}` ({conn_rec['env_tag']} / {conn_rec['db_type']})",
            f"- **操作类型**：`{op_subtype}` → 目标对象 `{targets}`",
        ]
        if business_intent:
            lines.append(f"- **业务背景**：{business_intent}")

        lines.append("")
        lines.append("### 2. 量化影响与修改后数据效果")
        if expected_affected is not None:
            pct_str = f"（占全表 `{table_total}` 行的 `{affected_pct:.1f}%`）" if table_total else ""
            lines.append(f"- **精确影响规模**：预计修改 **`{expected_affected}`** 条记录{pct_str}。")
        else:
            lines.append(f"- **影响规模**：结构/全库级操作（表当前总行数 `{table_total}`）。")

        if changed_fields:
            lines.append(f"- **发生变化的字段**：{', '.join(f'`{f}`' for f in changed_fields)}")
        if sample_transitions:
            lines.append("- **典型变更预览**：")
            for st in sample_transitions:
                lines.append(f"  - {st}")

        if op_subtype == "UPDATE" and expected_affected and expected_affected > 0:
            lines.append("- **业务效果总结**：审核执行后，上述命中记录将被原子更新为新状态/新值；未被 `WHERE` 条件命中的其余记录保持不变。")
        elif op_subtype == "DELETE":
            lines.append("- **业务效果总结**：审核执行后，上述命中记录将从表中移除，可能影响关联子表外键或历史报表统计。")
        elif op_subtype == "INSERT":
            lines.append("- **业务效果总结**：审核执行后，将向目标表新增记录，请注意主键/唯一索引冲突风险。")
        elif op_subtype in ("ALTER", "DROP", "TRUNCATE"):
            lines.append("- **业务效果总结**：该操作属于 DDL 结构/全量级变更，会直接影响依赖此表的应用程序 SQL、视图或外键约束。")

        if explain_summary.get("summary"):
            lines.append(f"- **执行计划评估**：{explain_summary['summary']}")

        if sag2_notes:
            lines.append("")
            lines.append("### 3. 关联业务口径提示（来自 SAG2）")
            for note in sag2_notes[:3]:
                lines.append(f"- {note}")

        lines.append("")
        lines.append("### 4. 风险评级与回滚保障")
        lines.append(f"- **综合风险等级**：**`{risk_level}`**")
        for r in risk_reasons:
            lines.append(f"  - {r}")
        if rollback_sql:
            lines.append("- **回滚保障**：系统已预生成逆向回滚脚本并保存前置快照，执行后如发现业务异常可一键回滚。")
        else:
            lines.append("- **回滚保障**：该操作无自动逆向 SQL（例如 DDL 或无主键），请务必提前备份后再批准！")
        lines.append("- **漂移熔断**：批准执行时若实际受影响行数与预演结果不一致，系统将自动 `ROLLBACK` 中止执行。")

        return "\n".join(lines)

    def _maybe_enrich_with_llm(self, base_explanation: str, diff_rows: List[Dict[str, Any]], col_policies: Dict[str, Dict[str, str]]) -> str:
        llm = self.system_db.get_llm_settings(include_key=True)
        if not llm.get("enabled") or not llm.get("api_key"):
            return base_explanation
        # Strictly mask diff sample values before sending to external LLM!
        masked_samples = []
        for dr in diff_rows[:8]:
            b = dr.get("before") or {}
            a = dr.get("after") or {}
            cols = sorted(set(b.keys()) | set(a.keys()))
            mcols, mrows, _ = apply_policies_to_rows(cols, [b, a], col_policies, mode="AI_VIEW")
            masked_samples.append({"pk": dr.get("pk"), "before": mrows[0], "after": mrows[1], "changed": dr.get("changed_fields")})
        try:
            url = llm["base_url"].rstrip("/") + "/chat/completions"
            resp = httpx.post(
                url,
                headers={"Authorization": f"Bearer {llm['api_key']}"},
                json={
                    "model": llm["model"],
                    "temperature": 0.1,
                    "messages": [
                        {
                            "role": "system",
                            "content": "你是数据库变更审查专家。请用简洁中文在2-3句话内补充说明本次数据库修改的业务效果与潜在注意事项，禁止编造未给出的数字。",
                        },
                        {
                            "role": "user",
                            "content": f"确定性预演报告:\n{base_explanation}\n\n脱敏变更样本:\n{json.dumps(masked_samples, ensure_ascii=False)}",
                        },
                    ],
                },
                timeout=10.0,
            )
            if resp.status_code == 200:
                extra = resp.json()["choices"][0]["message"]["content"].strip()
                if extra:
                    return base_explanation + f"\n\n### 5. 大模型补充业务解读\n{extra}"
        except Exception:
            pass
        return base_explanation

    def propose_mutation(
        self,
        connection_id: str,
        statement: str,
        title: Optional[str] = None,
        business_intent: Optional[str] = None,
        source: str = "HUMAN_PROPOSED",
        sag2_evidence_refs: Optional[List[str]] = None,
        database: Optional[str] = None,
    ) -> Dict[str, Any]:
        conn_rec = self.system_db.get_connection(connection_id, include_password=True)
        if not conn_rec:
            raise ValueError(f"连接不存在: {connection_id}")
        if database and database.strip():
            conn_rec = {**conn_rec, "database_name": database.strip()}

        db_type = conn_rec["db_type"].lower()
        tmap, cmap = self.system_db.get_permissions(connection_id)

        if db_type == "mongodb":
            return self._propose_mongo(conn_rec, statement, tmap, title, business_intent, source, sag2_evidence_refs or [])
        if db_type == "redis":
            return self._propose_redis(conn_rec, statement, tmap, title, business_intent, source, sag2_evidence_refs or [])

        # Relational SQL path
        caller_mode = "AI_PROPOSE_WRITE" if source == "AI_AGENT" else "HUMAN_PROPOSE_WRITE"
        if caller_mode == "HUMAN_PROPOSE_WRITE":
            # Still validate syntax & dangerous clauses; allow human to propose even on NONE tables
            dialect = SQLGuard.map_dialect(db_type)
            raw_clean = statement.strip().rstrip(";")
            try:
                stmt_ast = [s for s in sqlglot.parse(raw_clean, read=dialect) if s][0]
            except Exception:
                # Handle TRUNCATE fallback
                m = re.match(r"^\s*TRUNCATE\s+(?:TABLE\s+)?[\"`]?([A-Za-z0-9_]+)[\"`]?", raw_clean, flags=re.IGNORECASE)
                if not m:
                    raise
                tname = m.group(1).lower()
                return self._build_ddl_proposal(conn_rec, raw_clean, "TRUNCATE", [tname], title, business_intent, source, sag2_evidence_refs or [])
            from app.security.sql_guard import _classify_statement, _extract_tables_and_target
            category, subtype = _classify_statement(stmt_ast)
            all_tables, target_tables = _extract_tables_and_target(stmt_ast)
            if category not in ("DML_WRITE", "DDL_WRITE"):
                raise ValueError(f"当前语句类型为 `{subtype}`，仅 DML/DDL 写操作需要提交变更预演与审批")
            if subtype == "TRUNCATE" and not target_tables:
                m = re.search(r"TRUNCATE\s+(?:TABLE\s+)?[\"`]?([A-Za-z0-9_]+)[\"`]?", raw_clean, flags=re.IGNORECASE)
                if m:
                    target_tables = [m.group(1).lower()]
                    all_tables = target_tables
            ast_info = {
                "category": category,
                "subtype": subtype,
                "tables": all_tables,
                "target_tables": target_tables,
                "ast": stmt_ast,
                "rewritten_sql": raw_clean,
                "dialect": dialect,
            }
        else:
            ast_info = SQLGuard.analyze_and_authorize(
                statement,
                db_type=db_type,
                table_permissions=tmap,
                column_policies=cmap,
                caller_mode="AI_PROPOSE_WRITE",
            )

        op_cat = ast_info["category"]
        op_sub = ast_info["subtype"]
        target_tables = ast_info["target_tables"] or ast_info["tables"]
        clean_sql = ast_info["rewritten_sql"]

        if op_cat == "DDL_WRITE":
            return self._build_ddl_proposal(conn_rec, clean_sql, op_sub, target_tables, title, business_intent, source, sag2_evidence_refs or [])

        return self._build_dml_proposal(
            conn_rec,
            clean_sql,
            ast_info["ast"],
            ast_info["dialect"],
            op_sub,
            target_tables[0],
            cmap.get(target_tables[0].lower(), {}),
            title,
            business_intent,
            source,
            sag2_evidence_refs or [],
        )

    def _build_dml_proposal(
        self,
        conn_rec: Dict[str, Any],
        clean_sql: str,
        stmt_ast: exp.Expression,
        dialect: str,
        op_sub: str,
        target_table: str,
        col_policies: Dict[str, Dict[str, str]],
        title: Optional[str],
        business_intent: Optional[str],
        source: str,
        sag2_refs: List[str],
    ) -> Dict[str, Any]:
        connector = get_connector(conn_rec)
        db_type = conn_rec["db_type"].lower()
        qtable = _quote_ident(target_table, db_type)

        schema = connector.get_object_schema(target_table)
        pk_cols = [c["name"] for c in schema.get("columns", []) if c.get("primary_key")]
        table_total = schema.get("row_count")
        if table_total is None:
            cnt_res = connector.execute_readonly(f"SELECT COUNT(*) AS cnt FROM {qtable}", limit=1)
            table_total = int(cnt_res["rows"][0]["cnt"]) if cnt_res["rows"] else 0

        where_node = stmt_ast.args.get("where")
        has_where = where_node is not None
        where_sql = where_node.sql(dialect=dialect) if has_where else ""

        expected_affected: Optional[int] = 0
        diff_rows: List[Dict[str, Any]] = []
        snapshot_rows: List[Dict[str, Any]] = []
        rollback_lines: List[str] = []
        explain_summary: Dict[str, Any] = {}
        extra_reasons: List[str] = []

        if op_sub == "UPDATE" and isinstance(stmt_ast, exp.Update):
            # 1. Exact affected count
            c_res = connector.execute_readonly(f"SELECT COUNT(*) AS cnt FROM {qtable} {where_sql}", limit=1)
            expected_affected = int(c_res["rows"][0]["cnt"]) if c_res["rows"] else 0
            # 2. Execution plan for WHERE selectivity
            explain_summary = connector.explain_query(f"SELECT * FROM {qtable} {where_sql}")
            # 3. Fetch pre-mutation snapshot rows
            snap_res = connector.execute_readonly(f"SELECT * FROM {qtable} {where_sql}", limit=500)
            snapshot_rows = snap_res["rows"]
            # 4. Simulate SET expressions deterministically
            assignments: List[Tuple[str, exp.Expression]] = []
            for expr in stmt_ast.expressions or []:
                if isinstance(expr, exp.EQ) and isinstance(expr.this, exp.Column):
                    assignments.append((expr.this.name, expr.expression))
            for row in snapshot_rows[:50]:
                after = dict(row)
                changed: List[str] = []
                for cname, rhs in assignments:
                    new_val = _safe_eval_expr(rhs, row)
                    if str(row.get(cname)) != str(new_val):
                        changed.append(cname)
                    after[cname] = new_val
                pk_label = ", ".join(f"{pk}={row.get(pk)}" for pk in pk_cols) if pk_cols else str(row.get(next(iter(row.keys()), "row")))
                diff_rows.append({"pk": pk_label, "before": row, "after": after, "changed_fields": changed})
            # 5. Generate PK-level rollback SQL
            if pk_cols and snapshot_rows:
                for row in snapshot_rows[:500]:
                    set_clauses = ", ".join(
                        f"{_quote_ident(cname, db_type)} = {_sql_literal(row.get(cname))}"
                        for cname, _ in assignments
                    )
                    where_pk = " AND ".join(
                        f"{_quote_ident(pk, db_type)} = {_sql_literal(row.get(pk))}" for pk in pk_cols
                    )
                    rollback_lines.append(f"UPDATE {qtable} SET {set_clauses} WHERE {where_pk};")
            if expected_affected > 500:
                extra_reasons.append(f"快照上限为 500 行，实际影响 {expected_affected} 行，建议先分批修改或做好全库备份")

        elif op_sub == "DELETE" and isinstance(stmt_ast, exp.Delete):
            c_res = connector.execute_readonly(f"SELECT COUNT(*) AS cnt FROM {qtable} {where_sql}", limit=1)
            expected_affected = int(c_res["rows"][0]["cnt"]) if c_res["rows"] else 0
            explain_summary = connector.explain_query(f"SELECT * FROM {qtable} {where_sql}")
            snap_res = connector.execute_readonly(f"SELECT * FROM {qtable} {where_sql}", limit=500)
            snapshot_rows = snap_res["rows"]
            for row in snapshot_rows[:50]:
                pk_label = ", ".join(f"{pk}={row.get(pk)}" for pk in pk_cols) if pk_cols else str(row.get(next(iter(row.keys()), "row")))
                diff_rows.append({"pk": pk_label, "before": row, "after": None, "changed_fields": list(row.keys())})
            if snapshot_rows:
                for row in snapshot_rows[:500]:
                    cols_sql = ", ".join(_quote_ident(c, db_type) for c in row.keys())
                    vals_sql = ", ".join(_sql_literal(v) for v in row.values())
                    rollback_lines.append(f"INSERT INTO {qtable} ({cols_sql}) VALUES ({vals_sql});")

        elif op_sub == "INSERT" and isinstance(stmt_ast, exp.Insert):
            has_where = True
            values_node = stmt_ast.expression
            if isinstance(values_node, exp.Values):
                expected_affected = len(values_node.expressions or [])
                col_names = [c.name for c in (stmt_ast.this.expressions if hasattr(stmt_ast.this, "expressions") else [])]
                for idx, tup in enumerate((values_node.expressions or [])[:20]):
                    row_after: Dict[str, Any] = {}
                    for ci, val_expr in enumerate(tup.expressions or []):
                        cname = col_names[ci] if ci < len(col_names) else f"col_{ci+1}"
                        row_after[cname] = _safe_eval_expr(val_expr, {})
                    diff_rows.append({"pk": f"NEW#{idx+1}", "before": None, "after": row_after, "changed_fields": list(row_after.keys())})
            else:
                expected_affected = 1
                extra_reasons.append("INSERT ... SELECT 语句影响行数以实际执行为准")

        affected_pct = round((expected_affected / table_total) * 100, 2) if (expected_affected is not None and table_total) else 0.0
        risk_level, risk_reasons, confirm_token = self._compute_risk(
            op_category="DML_WRITE",
            op_subtype=op_sub,
            has_where=has_where,
            expected_affected=expected_affected,
            affected_pct=affected_pct,
            uses_full_scan=bool(explain_summary.get("uses_full_scan")),
            env_tag=conn_rec["env_tag"],
            extra_reasons=extra_reasons,
        )

        # Pull concise SAG2 note about the target table's business rules
        sag2_notes: List[str] = []
        try:
            sres = self.sag2_engine.search_multihop(target_table, conn_rec["id"], max_hops=1, top_k=3)
            for ch in sres.get("evidence_chunks", []):
                if ch.get("source_type") == "business_rule":
                    sag2_notes.append(f"规则《{ch['title']}》：{ch['content'].splitlines()[0]}")
                    if ch["chunk_id"] not in sag2_refs:
                        sag2_refs.append(ch["chunk_id"])
        except Exception:
            pass

        prop_title = title or f"{op_sub} `{target_table}` ({expected_affected} 行)"
        rollback_sql = "\n".join(rollback_lines)
        base_expl = self._build_impact_explanation(
            title=prop_title,
            business_intent=business_intent or "",
            conn_rec=conn_rec,
            op_subtype=op_sub,
            target_objects=[target_table],
            expected_affected=expected_affected,
            table_total=table_total,
            affected_pct=affected_pct,
            diff_rows=diff_rows,
            risk_level=risk_level,
            risk_reasons=risk_reasons,
            rollback_sql=rollback_sql,
            explain_summary=explain_summary,
            sag2_notes=sag2_notes,
        )
        final_expl = self._maybe_enrich_with_llm(base_expl, diff_rows, col_policies) if source == "AI_AGENT" else base_expl

        prop = self.system_db.create_proposal(
            {
                "connection_id": conn_rec["id"],
                "title": prop_title,
                "business_intent": business_intent or "",
                "source": source,
                "operation_category": "DML_WRITE",
                "operation_subtype": op_sub,
                "target_objects": [target_table],
                "statement": clean_sql,
                "status": "PENDING_REVIEW",
                "risk_level": risk_level,
                "risk_reasons": risk_reasons,
                "expected_affected_count": expected_affected,
                "table_total_count": table_total,
                "affected_pct": affected_pct,
                "explain_summary": explain_summary,
                "diff_rows": diff_rows,
                "snapshot_rows": snapshot_rows,
                "rollback_sql": rollback_sql,
                "impact_explanation": final_expl,
                "sag2_evidence_refs": sag2_refs,
                "confirm_token_required": confirm_token,
            }
        )
        self.system_db.append_audit_log(
            actor=source,
            action="PROPOSAL_CREATED",
            outcome="PENDING_REVIEW",
            target=f"{target_table} ({prop['id']})",
            connection_id=conn_rec["id"],
            detail={"op": op_sub, "expected_affected": expected_affected, "risk_level": risk_level},
        )
        return prop

    def _build_ddl_proposal(
        self,
        conn_rec: Dict[str, Any],
        clean_sql: str,
        op_sub: str,
        target_tables: List[str],
        title: Optional[str],
        business_intent: Optional[str],
        source: str,
        sag2_refs: List[str],
    ) -> Dict[str, Any]:
        """Static metadata & dependency risk check ONLY — never executes DDL in a dry-run TX!"""
        connector = get_connector(conn_rec)
        tname = target_tables[0] if target_tables else ""
        table_total: Optional[int] = None
        deps: Dict[str, List[str]] = {"views": [], "child_foreign_keys": []}
        extra_reasons = ["DDL 操作在 MySQL/Oracle 中会触发隐式提交，已仅做静态依赖与锁风险评估，未在真实库试跑"]

        if tname and op_sub in ("ALTER", "DROP", "TRUNCATE"):
            try:
                schema = connector.get_object_schema(tname)
                table_total = schema.get("row_count")
            except Exception:
                table_total = None
            if isinstance(connector, SQLiteConnector):
                deps = connector.list_dependent_objects(tname)
                if deps["views"]:
                    extra_reasons.append(f"存在依赖视图: {', '.join(deps['views'])}")
                if deps["child_foreign_keys"]:
                    extra_reasons.append(f"存在引用该表的子表外键: {', '.join(deps['child_foreign_keys'])}")

        risk_level, risk_reasons, confirm_token = self._compute_risk(
            op_category="DDL_WRITE",
            op_subtype=op_sub,
            has_where=False,
            expected_affected=table_total if op_sub in ("DROP", "TRUNCATE") else None,
            affected_pct=100.0 if op_sub in ("DROP", "TRUNCATE") else None,
            uses_full_scan=False,
            env_tag=conn_rec["env_tag"],
            extra_reasons=extra_reasons,
        )
        prop_title = title or f"DDL {op_sub} `{tname}`"
        expl = self._build_impact_explanation(
            title=prop_title,
            business_intent=business_intent or "",
            conn_rec=conn_rec,
            op_subtype=op_sub,
            target_objects=target_tables,
            expected_affected=table_total if op_sub in ("DROP", "TRUNCATE") else None,
            table_total=table_total,
            affected_pct=100.0 if op_sub in ("DROP", "TRUNCATE") else None,
            diff_rows=[],
            risk_level=risk_level,
            risk_reasons=risk_reasons,
            rollback_sql="",
            explain_summary={"summary": f"静态依赖扫描完成：依赖视图 {len(deps['views'])} 个，子表外键 {len(deps['child_foreign_keys'])} 个"},
            sag2_notes=[],
        )
        prop = self.system_db.create_proposal(
            {
                "connection_id": conn_rec["id"],
                "title": prop_title,
                "business_intent": business_intent or "",
                "source": source,
                "operation_category": "DDL_WRITE",
                "operation_subtype": op_sub,
                "target_objects": target_tables,
                "statement": clean_sql,
                "status": "PENDING_REVIEW",
                "risk_level": risk_level,
                "risk_reasons": risk_reasons,
                "expected_affected_count": table_total if op_sub in ("DROP", "TRUNCATE") else None,
                "table_total_count": table_total,
                "affected_pct": 100.0 if op_sub in ("DROP", "TRUNCATE") else None,
                "explain_summary": {"dependencies": deps, "summary": "DDL 静态风险预演（防隐式提交）"},
                "diff_rows": [],
                "snapshot_rows": [],
                "rollback_sql": "",
                "impact_explanation": expl,
                "sag2_evidence_refs": sag2_refs,
                "confirm_token_required": confirm_token,
            }
        )
        self.system_db.append_audit_log(
            actor=source,
            action="DDL_PROPOSAL_CREATED",
            outcome="PENDING_REVIEW",
            target=f"{tname} ({prop['id']})",
            connection_id=conn_rec["id"],
            detail={"op": op_sub, "risk_level": risk_level, "deps": deps},
        )
        return prop

    def _propose_mongo(
        self,
        conn_rec: Dict[str, Any],
        statement: str,
        tmap: Dict[str, str],
        title: Optional[str],
        business_intent: Optional[str],
        source: str,
        sag2_refs: List[str],
    ) -> Dict[str, Any]:
        info = NoSQLGuard.validate_mongo(statement, tmap, caller_mode="AI_PROPOSE_WRITE" if source == "AI_AGENT" else "HUMAN_PROPOSE_WRITE")
        cmd = info["command"]
        coll_name = cmd["collection"]
        op = cmd["op"]
        flt = cmd.get("filter") or {}
        has_where = bool(flt)

        connector = get_connector(conn_rec)
        diff_rows: List[Dict[str, Any]] = []
        affected = 0
        try:
            b = connector.browse_data(coll_name, limit=20, offset=0, where=json.dumps(flt))
            affected = int(b["total_count"])
            for doc in b["rows"][:20]:
                if op in ("updateOne", "updateMany"):
                    after = _apply_mongo_update(doc, cmd.get("update") or {})
                    changed = [k for k in set(doc.keys()) | set(after.keys()) if doc.get(k) != after.get(k)]
                    diff_rows.append({"pk": str(doc.get("_id")), "before": doc, "after": after, "changed_fields": changed})
                elif op in ("deleteOne", "deleteMany"):
                    diff_rows.append({"pk": str(doc.get("_id")), "before": doc, "after": None, "changed_fields": list(doc.keys())})
            if op == "updateOne" and affected > 1:
                affected = 1
        except Exception:
            affected = 1 if op == "insertOne" else 0

        risk_level, risk_reasons, confirm_token = self._compute_risk(
            "NOSQL_WRITE", op, has_where, affected, None, False, conn_rec["env_tag"]
        )
        prop_title = title or f"MongoDB {op} `{coll_name}`"
        expl = self._build_impact_explanation(
            prop_title, business_intent or "", conn_rec, op, [coll_name], affected, None, None, diff_rows, risk_level, risk_reasons, "", {"summary": "MongoDB 内存文档模拟 Diff"}, []
        )
        return self.system_db.create_proposal(
            {
                "connection_id": conn_rec["id"],
                "title": prop_title,
                "business_intent": business_intent or "",
                "source": source,
                "operation_category": "NOSQL_WRITE",
                "operation_subtype": op,
                "target_objects": [coll_name],
                "statement": statement,
                "status": "PENDING_REVIEW",
                "risk_level": risk_level,
                "risk_reasons": risk_reasons,
                "expected_affected_count": affected,
                "diff_rows": diff_rows,
                "impact_explanation": expl,
                "sag2_evidence_refs": sag2_refs,
                "confirm_token_required": confirm_token,
            }
        )

    def _propose_redis(
        self,
        conn_rec: Dict[str, Any],
        statement: str,
        tmap: Dict[str, str],
        title: Optional[str],
        business_intent: Optional[str],
        source: str,
        sag2_refs: List[str],
    ) -> Dict[str, Any]:
        info = NoSQLGuard.validate_redis(statement, tmap, caller_mode="AI_PROPOSE_WRITE" if source == "AI_AGENT" else "HUMAN_PROPOSE_WRITE")
        cmd = info["subtype"]
        parts = info["parts"]
        key = info["target_objects"][0]
        extra_reasons: List[str] = []
        rollback_sql = ""
        diff_rows: List[Dict[str, Any]] = []
        if cmd == "SET" and "KEEPTTL" not in [p.upper() for p in parts] and "EX" not in [p.upper() for p in parts]:
            extra_reasons.append("检测到 Redis `SET` 未携带 `KEEPTTL` 或 `EX` 参数：如果该 Key 原先存在 TTL 过期时间，执行后将会变成永久有效！")
        try:
            connector = get_connector(conn_rec)
            r = connector._client()
            old_type = r.type(key)
            old_ttl = r.ttl(key)
            old_val = connector._read_key_value(r, key) if old_type != "none" else None
            r.close()
            new_val = parts[2] if cmd == "SET" and len(parts) > 2 else None
            diff_rows.append(
                {
                    "pk": key,
                    "before": {"type": old_type, "ttl": old_ttl, "value": old_val},
                    "after": {"type": "string" if cmd == "SET" else "deleted", "ttl": -1 if cmd == "SET" else None, "value": new_val},
                    "changed_fields": ["value", "ttl"],
                }
            )
            if old_type == "string" and old_val is not None:
                ttl_part = f" EX {old_ttl}" if old_ttl and old_ttl > 0 else ""
                rollback_sql = f'SET "{key}" "{old_val}"{ttl_part}'
        except Exception:
            pass

        risk_level, risk_reasons, confirm_token = self._compute_risk(
            "NOSQL_WRITE", cmd, True, 1, None, False, conn_rec["env_tag"], extra_reasons=extra_reasons
        )
        prop_title = title or f"Redis {cmd} `{key}`"
        expl = self._build_impact_explanation(
            prop_title, business_intent or "", conn_rec, cmd, [key], 1, None, None, diff_rows, risk_level, risk_reasons, rollback_sql, {"summary": "Redis TTL 与旧值快照检查"}, []
        )
        return self.system_db.create_proposal(
            {
                "connection_id": conn_rec["id"],
                "title": prop_title,
                "business_intent": business_intent or "",
                "source": source,
                "operation_category": "NOSQL_WRITE",
                "operation_subtype": cmd,
                "target_objects": [key],
                "statement": statement,
                "status": "PENDING_REVIEW",
                "risk_level": risk_level,
                "risk_reasons": risk_reasons,
                "expected_affected_count": 1,
                "diff_rows": diff_rows,
                "rollback_sql": rollback_sql,
                "impact_explanation": expl,
                "sag2_evidence_refs": sag2_refs,
                "confirm_token_required": confirm_token,
            }
        )

    def approve_and_execute(
        self,
        proposal_id: str,
        reviewer: str = "local_admin",
        reviewer_comment: str = "",
        confirm_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        prop = self.system_db.get_proposal(proposal_id)
        if not prop:
            raise ValueError(f"审批单不存在: {proposal_id}")
        if prop["status"] != "PENDING_REVIEW":
            raise ValueError(f"审批单当前状态为 `{prop['status']}`，仅 `PENDING_REVIEW` 状态允许批准执行")

        req_token = prop.get("confirm_token_required")
        if req_token and str(confirm_token or "").strip() != str(req_token).strip():
            raise PermissionError(
                f"高风险变更需二次确认：请输入确认码 `{req_token}` 后再批准执行"
            )

        conn_rec = self.system_db.get_connection(prop["connection_id"], include_password=True)
        if not conn_rec:
            raise ValueError("关联数据库连接已不存在")

        connector = get_connector(conn_rec)
        is_ddl = prop["operation_category"] == "DDL_WRITE"
        expected = prop["expected_affected_count"] if (not is_ddl and prop["operation_subtype"] in ("UPDATE", "DELETE")) else None

        try:
            exec_res = connector.execute_mutation_in_transaction(
                prop["statement"],
                expected_affected=expected,
                is_ddl=is_ddl,
            )
            actual = exec_res.get("affected_rows", 0)
            note = f"事务提交成功：耗时 {exec_res.get('latency_ms')}ms，实际影响 {actual} 行"
            if expected is not None:
                note += f"（与预演 {expected} 行完全一致，漂移校验通过）"
            updated = self.system_db.update_proposal_fields(
                proposal_id,
                {
                    "status": "APPROVED_EXECUTED",
                    "actual_affected_count": actual,
                    "post_verify_note": note,
                    "reviewer": reviewer,
                    "reviewer_comment": reviewer_comment,
                    "executed_at": utc_now_iso(),
                },
            )
            self.system_db.append_audit_log(
                actor=reviewer,
                action="PROPOSAL_APPROVED_EXECUTED",
                outcome="SUCCESS",
                target=proposal_id,
                connection_id=conn_rec["id"],
                detail={"actual_affected": actual, "expected_affected": expected, "comment": reviewer_comment},
            )
            # Archive approved SQL pattern into SAG2
            self.sag2_engine.record_approved_sql(
                conn_rec["id"], prop["title"], prop["statement"], prop["impact_explanation"][:500]
            )
            return updated or prop
        except RowDriftError as dre:
            updated = self.system_db.update_proposal_fields(
                proposal_id,
                {
                    "status": "DRIFT_ABORTED",
                    "actual_affected_count": dre.actual,
                    "error_message": str(dre),
                    "reviewer": reviewer,
                    "reviewer_comment": reviewer_comment,
                },
            )
            self.system_db.append_audit_log(
                actor=reviewer,
                action="PROPOSAL_DRIFT_ABORTED",
                outcome="ROLLBACK",
                target=proposal_id,
                connection_id=conn_rec["id"],
                detail={"expected": dre.expected, "actual": dre.actual},
            )
            return updated or prop
        except Exception as e:
            updated = self.system_db.update_proposal_fields(
                proposal_id,
                {
                    "status": "EXECUTION_FAILED",
                    "error_message": str(e),
                    "reviewer": reviewer,
                    "reviewer_comment": reviewer_comment,
                },
            )
            self.system_db.append_audit_log(
                actor=reviewer,
                action="PROPOSAL_EXECUTION_FAILED",
                outcome="ERROR",
                target=proposal_id,
                connection_id=conn_rec["id"],
                detail={"error": str(e)},
            )
            return updated or prop

    def reject_proposal(self, proposal_id: str, reviewer: str = "local_admin", reviewer_comment: str = "") -> Dict[str, Any]:
        prop = self.system_db.get_proposal(proposal_id)
        if not prop:
            raise ValueError(f"审批单不存在: {proposal_id}")
        if prop["status"] != "PENDING_REVIEW":
            raise ValueError(f"审批单当前状态为 `{prop['status']}`，无法驳回")
        updated = self.system_db.update_proposal_fields(
            proposal_id,
            {"status": "REJECTED", "reviewer": reviewer, "reviewer_comment": reviewer_comment},
        )
        self.system_db.append_audit_log(
            actor=reviewer,
            action="PROPOSAL_REJECTED",
            outcome="REJECTED",
            target=proposal_id,
            connection_id=prop["connection_id"],
            detail={"comment": reviewer_comment},
        )
        return updated or prop

    def rollback_proposal(self, proposal_id: str, reviewer: str = "local_admin", reason: str = "") -> Dict[str, Any]:
        prop = self.system_db.get_proposal(proposal_id)
        if not prop:
            raise ValueError(f"审批单不存在: {proposal_id}")
        if prop["status"] != "APPROVED_EXECUTED":
            raise ValueError("仅已执行 (`APPROVED_EXECUTED`) 的审批单允许回滚")
        rb_sql = (prop.get("rollback_sql") or "").strip()
        if not rb_sql:
            raise ValueError("该审批单没有自动生成的回滚 SQL，请手动恢复")

        conn_rec = self.system_db.get_connection(prop["connection_id"], include_password=True)
        if not conn_rec:
            raise ValueError("关联数据库连接已不存在")
        connector = get_connector(conn_rec)
        exec_res = connector.execute_mutation_in_transaction(rb_sql, expected_affected=None, is_ddl=False)
        updated = self.system_db.update_proposal_fields(
            proposal_id,
            {
                "status": "ROLLED_BACK",
                "post_verify_note": f"已一键回滚：影响 {exec_res.get('affected_rows', 0)} 行，原因: {reason or '人工触发回滚'}",
                "reviewer": reviewer,
                "reviewer_comment": reason or "人工一键回滚",
                "rolled_back_at": utc_now_iso(),
            },
        )
        self.system_db.append_audit_log(
            actor=reviewer,
            action="PROPOSAL_ROLLED_BACK",
            outcome="SUCCESS",
            target=proposal_id,
            connection_id=conn_rec["id"],
            detail={"affected_rows": exec_res.get("affected_rows", 0), "reason": reason},
        )
        return updated or prop
