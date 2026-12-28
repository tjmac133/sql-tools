"""CopilotAgent: OpenAI-compatible Tool-Calling loop + smart local SAG2-grounded fallback.

SECURITY INVARIANT:
The agent NEVER receives a tool that writes directly to a database.
It can ONLY call:
1. search_sag2_knowledge
2. execute_authorized_readonly_query (SQLGuard + Masker)
3. propose_data_modification (DryRunEngine -> PENDING_REVIEW)
"""

import json
import re
from typing import Any, Dict, List, Optional

import httpx

from app.connectors.factory import get_connector
from app.knowledge.sag2_engine import SAG2Engine
from app.review.dry_run_engine import DryRunEngine
from app.security.masker import apply_policies_to_rows
from app.security.sql_guard import SecurityViolationError, SQLGuard
from app.store.system_db import SystemDB

AGENT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "inspect_table_schema",
            "description": "查看当前数据库中 1~6 张指定表的完整字段结构、数据类型、主键、索引、物理外键以及表/字段中文注释（不读取表内行数据）。写 SQL 前如果不确定字段名或类型，必须先调用此工具核查。",
            "parameters": {
                "type": "object",
                "properties": {
                    "tables": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "要查看结构的表名列表（来自当前库表目录，最多 6 张）",
                    }
                },
                "required": ["tables"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_sag2_knowledge",
            "description": "搜索当前数据库的本地知识库（表结构、外键关系、业务口径、正例学习与纠偏规则）。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "中文或 SQL 关键词查询"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "execute_authorized_readonly_query",
            "description": "在当前数据库上执行单条只读 SELECT 查询并验证 SQL 是否可执行（经过授权拦截和敏感字段脱敏，返回给上下文最多 20 行）。严禁写操作。",
            "parameters": {
                "type": "object",
                "properties": {"sql": {"type": "string", "description": "单条只读 SELECT SQL"}},
                "required": ["sql"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_data_modification",
            "description": "提交数据或结构修改提案。系统会执行确定性预演计算影响行数与 Before/After Diff，并生成《修改后效果说明》交由人工审核，不会直接执行修改。",
            "parameters": {
                "type": "object",
                "properties": {
                    "sql": {"type": "string", "description": "单条 DML 或 DDL 修改 SQL"},
                    "title": {"type": "string", "description": "简短变更标题"},
                    "business_intent": {"type": "string", "description": "业务原因与修改目标说明"},
                },
                "required": ["sql", "title", "business_intent"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "build_database_data_knowledge",
            "description": "采集当前数据库的表结构、字段、索引与表关系元数据（不含行数据），更新当前库本地知识库。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]


class CopilotAgent:
    def __init__(self, system_db: SystemDB, sag2_engine: SAG2Engine, dry_run_engine: DryRunEngine) -> None:
        self.system_db = system_db
        self.sag2_engine = sag2_engine
        self.dry_run_engine = dry_run_engine

    def _run_inspect_schema_tool(
        self,
        connection_id: str,
        tables: List[str],
        database: Optional[str] = None,
    ) -> Dict[str, Any]:
        conn_rec = self.system_db.get_connection(connection_id, include_password=True)
        if not conn_rec:
            return {"ok": False, "error": "连接不存在"}
        eff_conn = dict(conn_rec)
        if database:
            eff_conn["database_name"] = database
        tmap, cmap = self.system_db.get_permissions(connection_id)
        connector = get_connector(eff_conn)
        results: List[Dict[str, Any]] = []
        for raw_t in (tables or [])[:6]:
            tname = str(raw_t).strip().strip('"').strip("`")
            if not tname:
                continue
            if tmap.get(tname.lower(), "READ_DATA") == "NONE":
                results.append({"table": tname, "error": "该表已被设为 NONE 禁止 AI 访问"})
                continue
            try:
                sc = connector.get_object_schema(tname)
                t_cpol = cmap.get(tname.lower(), {})
                cols = [
                    {
                        "name": c["name"],
                        "type": c.get("data_type", ""),
                        "pk": bool(c.get("primary_key")),
                        "nullable": bool(c.get("nullable", True)),
                        "comment": c.get("comment") or "",
                    }
                    for c in sc.get("columns", [])[:50]
                    if t_cpol.get(c["name"].lower(), {}).get("policy", "PLAIN") != "BLOCK"
                ]
                results.append(
                    {
                        "table": sc.get("name", tname),
                        "comment": sc.get("comment") or "",
                        "tablespace": sc.get("tablespace") or "",
                        "columns": cols,
                        "indexes": sc.get("indexes", [])[:10],
                        "foreign_keys": sc.get("foreign_keys", [])[:15],
                    }
                )
            except Exception as e:
                results.append({"table": tname, "error": str(e)})
        return {"ok": True, "database": eff_conn.get("database_name") or "", "db_type": eff_conn.get("db_type"), "schemas": results}

    def _run_readonly_tool(self, connection_id: str, sql: str, database: Optional[str] = None) -> Dict[str, Any]:
        conn_rec = self.system_db.get_connection(connection_id, include_password=True)
        if not conn_rec:
            return {"ok": False, "error": "连接不存在"}
        tmap, cmap = self.system_db.get_permissions(connection_id)
        try:
            check = SQLGuard.analyze_and_authorize(
                sql,
                db_type=conn_rec["db_type"],
                table_permissions=tmap,
                column_policies=cmap,
                caller_mode="AI_READ",
            )
            eff_conn = dict(conn_rec)
            if database:
                eff_conn["database_name"] = database
            connector = get_connector(eff_conn)
            raw = connector.execute_readonly(check["rewritten_sql"], limit=100)
            cols, rows, masked_notes = apply_policies_to_rows(
                raw["columns"], raw["rows"], check["masked_columns_in_scope"], mode="AI_VIEW"
            )
            self.system_db.append_audit_log(
                actor="AI_AGENT",
                action="AI_READ_QUERY",
                outcome="ALLOWED",
                target=",".join(check["tables"]),
                connection_id=connection_id,
                detail={"sql": check["rewritten_sql"], "row_count": len(rows), "masked": masked_notes},
            )
            return {
                "ok": True,
                "sql": check["rewritten_sql"],
                "columns": cols,
                "rows": rows,
                "row_count": len(rows),
                "masked_notes": masked_notes,
            }
        except SecurityViolationError as sve:
            self.system_db.append_audit_log(
                actor="AI_AGENT",
                action="AI_READ_QUERY_BLOCKED",
                outcome="BLOCKED",
                target=sql[:80],
                connection_id=connection_id,
                detail={"code": sve.code, "reason": str(sve)},
            )
            return {"ok": False, "blocked": True, "code": sve.code, "error": str(sve)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _run_propose_tool(
        self,
        connection_id: str,
        sql: str,
        title: str,
        business_intent: str,
        sag2_refs: List[str],
    ) -> Dict[str, Any]:
        try:
            prop = self.dry_run_engine.propose_mutation(
                connection_id=connection_id,
                statement=sql,
                title=title,
                business_intent=business_intent,
                source="AI_AGENT",
                sag2_evidence_refs=sag2_refs,
            )
            return {"ok": True, "proposal": prop}
        except SecurityViolationError as sve:
            self.system_db.append_audit_log(
                actor="AI_AGENT",
                action="AI_PROPOSAL_BLOCKED",
                outcome="BLOCKED",
                target=sql[:80],
                connection_id=connection_id,
                detail={"code": sve.code, "reason": str(sve)},
            )
            return {"ok": False, "blocked": True, "code": sve.code, "error": str(sve)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def chat(
        self,
        connection_id: str,
        message: str,
        history: Optional[List[Dict[str, str]]] = None,
        database: Optional[str] = None,
    ) -> Dict[str, Any]:
        # Always ground with SAG2 multi-hop search first
        sag2_res = self.sag2_engine.search_multihop(message, connection_id, max_hops=2, top_k=6, database=database)
        sag2_refs = [c["chunk_id"] for c in sag2_res.get("evidence_chunks", [])]

        llm = self.system_db.get_llm_settings(include_key=True)
        can_call_external = llm.get("enabled") and (
            llm.get("api_key") or "localhost" in llm.get("base_url", "") or "127.0.0.1" in llm.get("base_url", "")
        )
        if can_call_external:
            try:
                return self._chat_with_llm(connection_id, message, history or [], sag2_res, sag2_refs, llm, database=database)
            except Exception as e:
                fallback = self._chat_local_planner(connection_id, message, sag2_res, sag2_refs, database=database)
                fallback["reply"] = f"> 外部大模型调用失败（已切换至本地智能规划器）：{e}\n\n" + fallback["reply"]
                return fallback

        return self._chat_local_planner(connection_id, message, sag2_res, sag2_refs, database=database)

    def _post_llm_json(
        self,
        url: str,
        headers: Dict[str, str],
        payload: Dict[str, Any],
        timeout_sec: float = 120.0,
    ) -> Dict[str, Any]:
        """Resilient OpenAI-compatible HTTP/1.1 client using SSE streaming first.

        Using `stream=True` prevents reverse proxies/LLM relays from dropping silent TCP connections
        (`incomplete chunked read`) during long model generation, and tolerates peers that close
        the connection immediately after sending `[DONE]` without a trailing chunk terminator.
        """
        req_headers = dict(headers)
        req_headers.setdefault("Connection", "close")
        req_headers.setdefault("Accept-Encoding", "identity")
        stream_payload = {**payload, "stream": True}
        last_err: Optional[Exception] = None

        for attempt in range(2):
            content_parts: List[str] = []
            tool_calls_acc: Dict[int, Dict[str, Any]] = {}
            got_any_chunk = False
            try:
                with httpx.Client(
                    http2=False,
                    timeout=httpx.Timeout(timeout_sec, connect=15.0, read=timeout_sec, write=30.0),
                ) as client:
                    with client.stream("POST", url, headers=req_headers, json=stream_payload) as resp:
                        if resp.status_code >= 400:
                            err_body = resp.read().decode("utf-8", errors="ignore")[:300]
                            raise RuntimeError(f"HTTP {resp.status_code}: {err_body}")
                        ctype = (resp.headers.get("content-type") or "").lower()
                        # If gateway ignored stream=True and returned plain JSON
                        if "text/event-stream" not in ctype and "application/json" in ctype:
                            raw = resp.read().decode("utf-8", errors="ignore")
                            return json.loads(raw)

                        for line in resp.iter_lines():
                            if not line:
                                continue
                            s = line.strip()
                            if not s.startswith("data:"):
                                continue
                            data_str = s[5:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                chunk = json.loads(data_str)
                            except Exception:
                                continue
                            got_any_chunk = True
                            choices = chunk.get("choices") or []
                            if not choices:
                                continue
                            delta = choices[0].get("delta") or choices[0].get("message") or {}
                            if delta.get("content"):
                                content_parts.append(str(delta["content"]))
                            for tc in delta.get("tool_calls") or []:
                                idx = int(tc.get("index", 0))
                                acc = tool_calls_acc.setdefault(
                                    idx,
                                    {"id": tc.get("id") or f"call_{idx}", "type": "function", "function": {"name": "", "arguments": ""}},
                                )
                                if tc.get("id"):
                                    acc["id"] = tc["id"]
                                fn = tc.get("function") or {}
                                if fn.get("name"):
                                    acc["function"]["name"] += str(fn["name"])
                                if fn.get("arguments"):
                                    acc["function"]["arguments"] += str(fn["arguments"])
            except (httpx.RemoteProtocolError, httpx.ReadTimeout, httpx.ConnectError, httpx.ReadError) as exc:
                # If peer closed cleanly after delivering tokens (common incomplete chunked read at EOF), keep our result!
                if got_any_chunk and (content_parts or tool_calls_acc):
                    pass
                else:
                    last_err = exc
                    if attempt == 0:
                        continue
                    raise

            msg_obj: Dict[str, Any] = {"role": "assistant", "content": "".join(content_parts)}
            if tool_calls_acc:
                msg_obj["tool_calls"] = [tool_calls_acc[k] for k in sorted(tool_calls_acc.keys())]
            if msg_obj["content"] or msg_obj.get("tool_calls"):
                return {"choices": [{"message": msg_obj}]}
            if attempt == 0:
                # Fallback to non-streaming POST on second attempt if SSE yielded empty
                stream_payload = {**payload, "stream": False}
                continue
        raise last_err or RuntimeError("LLM returned empty response")

    def _chat_with_llm(
        self,
        connection_id: str,
        message: str,
        history: List[Dict[str, str]],
        sag2_res: Dict[str, Any],
        sag2_refs: List[str],
        llm: Dict[str, Any],
        database: Optional[str] = None,
    ) -> Dict[str, Any]:
        # Bound context length per chunk so OpenAI-compatible gateways don't drop oversized requests
        context_parts: List[str] = []
        total_chars = 0
        for c in sag2_res.get("evidence_chunks", [])[:6]:
            snippet = (c.get("content") or "")[:2000]
            block = f"[{c['source_type']}|Hop {c['hop']}] {c['title']}\n{snippet}"
            if total_chars + len(block) > 9000:
                break
            context_parts.append(block)
            total_chars += len(block)
        context_text = "\n\n".join(context_parts)

        # Inject a compact full-database table directory (table name + comment) within context budget
        # so the LLM sees ALL tables in the active DB (including multi-schema Postgres & Oracle tablespaces)
        table_dir_text = ""
        missing_comment_tip = ""
        try:
            conn_rec = self.system_db.get_connection(connection_id, include_password=True)
            if conn_rec:
                eff_conn = dict(conn_rec)
                if database:
                    eff_conn["database_name"] = database
                tmap, _ = self.system_db.get_permissions(connection_id)
                objs = [
                    o
                    for o in get_connector(eff_conn).list_objects()
                    if o.get("object_type") in ("table", "view", "collection")
                    and tmap.get(o["name"].lower(), "READ_DATA") != "NONE"
                ]
                dir_lines: List[str] = []
                no_zh_cnt = 0
                for o in objs[:120]:
                    cmt = (o.get("comment") or "").strip()
                    if not re.search(r"[\u4e00-\u9fff]", cmt):
                        no_zh_cnt += 1
                    ts = (o.get("tablespace") or "").strip()
                    extra = f" ({cmt})" if cmt else ""
                    if ts:
                        extra += f" [表空间:{ts}]"
                    dir_lines.append(f"- {o['name']}{extra}")
                if dir_lines:
                    joined = "\n".join(dir_lines)[:2800]
                    table_dir_text = f"\n\n### 当前库表目录总览（共 {len(objs)} 张，按需对照）\n{joined}"
                if len(objs) >= 3 and no_zh_cnt / len(objs) >= 0.5:
                    missing_comment_tip = (
                        f"注意：当前库有 {no_zh_cnt}/{len(objs)} 张表缺少中文注释，若生成的 SQL 表/字段与实际业务含义有偏差，"
                        "请补充表/字段注释或在下方点击「👎 差」录入纠偏规则。"
                    )
        except Exception:
            pass

        active_db_label = database or "当前默认库"
        conn_meta = self.system_db.get_connection(connection_id, include_password=False)
        db_dialect = (conn_meta.get("db_type") if conn_meta else "sql") or "sql"
        messages: List[Dict[str, Any]] = [
            {
                "role": "system",
                "content": (
                    f"你是资深数据库架构师与 sql-tools AI 助手。当前唯一目标数据库：`{active_db_label}`，数据库方言：`{db_dialect}`（严禁跨库引用或臆造不存在的表和字段）。\n"
                    "编写 SQL 时必须严格执行以下 4 步闭环：\n"
                    "1. 【定位真实表】：先对照下方「当前库表目录总览」与「知识库证据」（优先复用 `[正例学习]`、严格遵守 `[纠偏规则]`），挑选最相关的 1~4 张真实表。\n"
                    "2. 【核查精确字段】：若未看到目标表的完整字段名/数据类型/注释，**必须先调用 `inspect_table_schema`** 查看精确字段与外键关系，绝不凭空猜测字段名或数据类型；做按月/按期统计时，**优先使用业务账期列（如 `year_period`/`acct_period`/`year_month`）或业务日期列（如 `voucher_date`/`biz_date`），严禁用审计时间戳（`created_date`/`modified_date`/`updated_at`）替代账期**。\n"
                    "3. 【试跑自检纠错】：对于查询/统计需求，写出 SQL 后**务必先调用 `execute_authorized_readonly_query` 试运行验证**（带合理 LIMIT）；若执行报错（如字段不存在、方言函数/类型不匹配）或结果异常，请根据真实错误信息**立即修正并重新验证**，直到运行成功。\n"
                    "4. 【安全写库护栏】：你没有任何直接写库权限；遇到修改/删除/建表需求时，先只读查清目标数据，再调用 `propose_data_modification` 提交人工审核提案。\n"
                    "最终回复请简明说明业务口径与关联逻辑，并将已验证可执行的 SQL 放入 ```sql 代码块中。\n"
                    + (f"提示：{missing_comment_tip}\n" if missing_comment_tip else "")
                    + f"{table_dir_text}\n\n### 检索命中的详细表结构与规则\n{context_text}"
                ),
            }
        ]
        for h in history[-6:]:
            messages.append({"role": h.get("role", "user"), "content": (h.get("content") or "")[:1500]})
        messages.append({"role": "user", "content": message})

        url = llm["base_url"].rstrip("/") + "/chat/completions"
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if llm.get("custom_headers"):
            headers.update(llm["custom_headers"])
        if llm.get("api_key"):
            headers["Authorization"] = f"Bearer {llm['api_key']}"

        # Support Anthropic native Messages API if api_format == 'anthropic'
        if llm.get("api_format") == "anthropic":
            return self._chat_with_anthropic(
                connection_id,
                message,
                history,
                sag2_res,
                sag2_refs,
                llm,
                messages[0]["content"],
                database=database,
            )

        query_results: List[Dict[str, Any]] = []
        proposals: List[Dict[str, Any]] = []
        blocked_events: List[Dict[str, Any]] = []
        final_reply = ""
        use_tools = True

        for _ in range(6):
            payload: Dict[str, Any] = {
                "model": llm["model"],
                "temperature": llm.get("temperature", 0.1),
                "stream": False,
                "messages": messages,
            }
            if use_tools:
                payload["tools"] = AGENT_TOOLS

            try:
                data = self._post_llm_json(url, headers, payload, timeout_sec=90.0)
            except Exception:
                if use_tools:
                    # Some OpenAI-compatible gateways/models drop chunked connections on tool-calling payloads;
                    # retry cleanly without tools so the LLM still answers with accurate SQL!
                    use_tools = False
                    payload.pop("tools", None)
                    data = self._post_llm_json(url, headers, payload, timeout_sec=90.0)
                else:
                    raise

            msg = data["choices"][0]["message"]
            messages.append(msg)
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                final_reply = msg.get("content") or ""
                break

            for tc in tool_calls:
                fn_name = tc["function"]["name"]
                args = json.loads(tc["function"].get("arguments") or "{}")
                if fn_name == "inspect_table_schema":
                    out = self._run_inspect_schema_tool(connection_id, args.get("tables") or [], database=database)
                elif fn_name == "search_sag2_knowledge":
                    out = self.sag2_engine.search_multihop(args.get("query", message), connection_id, max_hops=2, top_k=5, database=database)
                elif fn_name == "execute_authorized_readonly_query":
                    out = self._run_readonly_tool(connection_id, args.get("sql", ""), database=database)
                    if out.get("ok"):
                        query_results.append(out)
                        # Cap rows returned into LLM context to protect context window
                        tool_out = {
                            "ok": True,
                            "sql": out["sql"],
                            "columns": out["columns"],
                            "row_count": out["row_count"],
                            "rows_sample_for_context": out["rows"][:20],
                            "truncated_in_context": max(0, len(out["rows"]) - 20),
                        }
                    else:
                        if out.get("blocked"):
                            blocked_events.append(out)
                        tool_out = out
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "content": json.dumps(tool_out, ensure_ascii=False, default=str)[:3000],
                        }
                    )
                    continue
                elif fn_name == "propose_data_modification":
                    out = self._run_propose_tool(
                        connection_id,
                        args.get("sql", ""),
                        args.get("title", "AI 数据修改提案"),
                        args.get("business_intent", message),
                        sag2_refs,
                    )
                    if out.get("ok"):
                        proposals.append(out["proposal"])
                    elif out.get("blocked"):
                        blocked_events.append(out)
                elif fn_name == "build_database_data_knowledge":
                    out = self.sag2_engine.build_data_knowledge_from_db(connection_id, use_llm=True, database=database)
                else:
                    out = {"ok": False, "error": f"未知工具: {fn_name}"}
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": json.dumps(out, ensure_ascii=False, default=str)[:4000],
                    }
                )

        return {
            "mode": f"llm:{llm['model']}",
            "reply": final_reply or "已完成检索与处理，请查看下方的查询结果或待审核变更单。",
            "sag2_trace": sag2_res,
            "generated_scripts": self._extract_scripts_from_reply(final_reply, sag2_res, connection_id, message, database=database),
            "query_results": query_results,
            "proposals": proposals,
            "blocked_events": blocked_events,
        }

    def _chat_with_anthropic(
        self,
        connection_id: str,
        message: str,
        history: List[Dict[str, str]],
        sag2_res: Dict[str, Any],
        sag2_refs: List[str],
        llm: Dict[str, Any],
        sys_prompt: str,
        database: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Native Anthropic /v1/messages adapter with strict per-database scoping & tool calling."""
        base = llm["base_url"].rstrip("/")
        if base.endswith("/messages"):
            url = base
        elif base.endswith("/v1"):
            url = base + "/messages"
        else:
            url = base + "/v1/messages"
        headers: Dict[str, str] = {
            "Content-Type": "application/json",
            "Connection": "close",
            "Accept-Encoding": "identity",
            "x-api-key": llm.get("api_key") or "",
            "anthropic-version": "2023-06-01",
        }
        if llm.get("api_key"):
            headers["Authorization"] = f"Bearer {llm['api_key']}"
        if llm.get("custom_headers"):
            headers.update(llm["custom_headers"])

        anthropic_tools = [
            {
                "name": t["function"]["name"],
                "description": t["function"]["description"],
                "input_schema": t["function"]["parameters"],
            }
            for t in AGENT_TOOLS
        ]
        messages: List[Dict[str, Any]] = [
            {"role": h.get("role", "user"), "content": (h.get("content") or "")[:1500]} for h in history[-6:]
        ]
        messages.append({"role": "user", "content": message})

        query_results: List[Dict[str, Any]] = []
        proposals: List[Dict[str, Any]] = []
        blocked_events: List[Dict[str, Any]] = []
        final_reply = ""

        for _ in range(6):
            with httpx.Client(http2=False, timeout=httpx.Timeout(90.0, connect=15.0)) as client:
                resp = client.post(
                    url,
                    headers=headers,
                    json={
                        "model": llm["model"],
                        "max_tokens": 2048,
                        "temperature": llm.get("temperature", 0.1),
                        "system": sys_prompt,
                        "messages": messages,
                        "tools": anthropic_tools,
                    },
                )
            resp.raise_for_status()
            data = resp.json()
            blocks = data.get("content") or []
            messages.append({"role": "assistant", "content": blocks})

            tool_uses = [b for b in blocks if b.get("type") == "tool_use"]
            texts = [b.get("text", "") for b in blocks if b.get("type") == "text"]
            if not tool_uses:
                final_reply = "\n".join(texts).strip()
                break

            tool_results = []
            for tu in tool_uses:
                fn = tu["name"]
                args = tu.get("input") or {}
                if fn == "inspect_table_schema":
                    tool_out = self._run_inspect_schema_tool(connection_id, args.get("tables") or [], database=database)
                elif fn == "search_sag2_knowledge":
                    out = self.sag2_engine.search_multihop(
                        args.get("query", message), connection_id, max_hops=2, top_k=5, database=database
                    )
                    tool_out: Dict[str, Any] = out
                elif fn == "execute_authorized_readonly_query":
                    out = self._run_readonly_tool(connection_id, args.get("sql", ""), database=database)
                    if out.get("ok"):
                        query_results.append(out)
                        tool_out = {
                            "ok": True,
                            "sql": out["sql"],
                            "columns": out["columns"],
                            "row_count": out["row_count"],
                            "rows_sample_for_context": out["rows"][:20],
                            "truncated_in_context": max(0, len(out["rows"]) - 20),
                        }
                    else:
                        if out.get("blocked"):
                            blocked_events.append(out)
                        tool_out = out
                elif fn == "propose_data_modification":
                    out = self._run_propose_tool(
                        connection_id, args.get("sql", ""), args.get("title", "AI 变更提案"), args.get("business_intent", message), sag2_refs
                    )
                    if out.get("ok"):
                        proposals.append(out["proposal"])
                    elif out.get("blocked"):
                        blocked_events.append(out)
                    tool_out = out
                elif fn == "build_database_data_knowledge":
                    tool_out = self.sag2_engine.build_data_knowledge_from_db(connection_id, use_llm=True, database=database)
                else:
                    tool_out = {"ok": False, "error": f"未知工具: {fn}"}
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": tu["id"],
                        "content": json.dumps(tool_out, ensure_ascii=False, default=str)[:3000],
                    }
                )
            messages.append({"role": "user", "content": tool_results})

        return {
            "mode": f"anthropic:{llm['model']}",
            "reply": final_reply or "已完成检索与处理，请查看下方结果或审核单。",
            "sag2_trace": sag2_res,
            "generated_scripts": self._extract_scripts_from_reply(final_reply, sag2_res, connection_id, message, database=database),
            "query_results": query_results,
            "proposals": proposals,
            "blocked_events": blocked_events,
        }

    def _extract_scripts_from_reply(
        self,
        reply: str,
        sag2_res: Dict[str, Any],
        connection_id: str,
        user_query: str,
        database: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        scripts: List[Dict[str, Any]] = []
        for idx, block in enumerate(re.findall(r"```(?:sql|json|redis)?\s*([\s\S]*?)```", reply or "", flags=re.IGNORECASE)):
            code = block.strip()
            if not code:
                continue
            is_write = bool(re.match(r"^\s*(UPDATE|DELETE|INSERT|ALTER|DROP|TRUNCATE)\b", code, flags=re.IGNORECASE))
            scripts.append(
                {
                    "title": f"大模型生成脚本 #{idx + 1}",
                    "script": code,
                    "source": "llm_with_sag2",
                    "is_write": is_write,
                    "explanation": "由大模型结合本地知识库生成，可直接打开到 SQL 工作台或提交预演审批。",
                }
            )
        if not scripts:
            scripts = self.sag2_engine.synthesize_script_from_sag2(user_query, connection_id, sag2_res, database=database)
        return scripts

    def _chat_local_planner(
        self,
        connection_id: str,
        message: str,
        sag2_res: Dict[str, Any],
        sag2_refs: List[str],
        database: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Deterministic offline SAG2-grounded planner so every flow works with zero API key."""
        low = message.lower()
        query_results: List[Dict[str, Any]] = []
        proposals: List[Dict[str, Any]] = []
        blocked_events: List[Dict[str, Any]] = []

        # Case 0: Learn DB data & build SAG2 data knowledge
        if any(k in message for k in ("建立数据知识", "构建数据知识", "表结构知识", "学习当前库", "学习数据库", "分析数据库", "分析当前数据库", "构建知识")):
            built = self.sag2_engine.build_data_knowledge_from_db(connection_id, use_llm=True, database=database)
            tbl_lines = [
                f"- `{t['table']}`（{t['access_level']}，{t['row_count']} 行，索引列: `{','.join(t['indexed_columns']) or '无'}`，提取枚举分布 {t['enum_count']} 列，脱敏样本 {t['sampled_rows']} 行）"
                for t in built["learned_tables"]
            ]
            hints = built.get("optimization_hints") or []
            hint_block = "\n".join(f"- {h}" for h in hints[:4]) if hints else "- 当前高频过滤列索引覆盖良好"
            reply = (
                f"已完成**当前数据库实时数据学习并写入本地知识库**（耗时 `{built['latency_ms']} ms`）：\n\n"
                "### 已沉淀的数据画像表\n"
                + "\n".join(tbl_lines)
                + "\n\n### 后续 SQL 优化建议\n"
                + hint_block
                + "\n\n后续让我写 SQL 或优化慢查询时，我会自动结合这些真实数据分布、枚举值、索引和脱敏样本生成更精准的 SQL。"
            )
            return {
                "mode": "local_sag2_planner",
                "reply": reply,
                "sag2_trace": self.sag2_engine.search_multihop("数据分布 SQL优化", connection_id, max_hops=2, top_k=6, database=database),
                "query_results": query_results,
                "proposals": proposals,
                "blocked_events": blocked_events,
            }

        # Case 1: Raw SELECT / WITH query pasted in chat -> run through SQLGuard + Masker
        if re.match(r"^\s*(SELECT|WITH)\b", message, flags=re.IGNORECASE):
            qres = self._run_readonly_tool(connection_id, message.strip())
            if qres.get("ok"):
                query_results.append(qres)
                mask_txt = f"（已本地脱敏列：{', '.join(qres['masked_notes'])}）" if qres.get("masked_notes") else ""
                reply = f"已在授权范围内完成只读查询，返回 **{qres['row_count']}** 行{mask_txt}。"
            else:
                blocked_events.append(qres)
                reply = f"查询被安全网关拦截：`{qres.get('error')}`"
            return {
                "mode": "local_sag2_planner",
                "reply": reply,
                "sag2_trace": sag2_res,
                "query_results": query_results,
                "proposals": proposals,
                "blocked_events": blocked_events,
            }

        # Case 2: Raw SQL mutation pasted in chat -> Dry-Run + Pending Human Review
        if re.match(r"^\s*(UPDATE|DELETE|INSERT|ALTER|DROP|TRUNCATE)\b", message, flags=re.IGNORECASE):
            pres = self._run_propose_tool(connection_id, message.strip(), "AI 助手提交的 SQL 变更提案", "通过 AI 助手提交预演审批", sag2_refs)
            if pres.get("ok"):
                proposals.append(pres["proposal"])
                reply = (
                    "已拦截该写操作并**完成确定性预演（未写入数据库）**。\n\n"
                    f"已生成待审批单 **`{pres['proposal']['id']}`**（风险等级：`{pres['proposal']['risk_level']}`），"
                    "请在下方审核卡片核对影响行数、Before/After Diff 与《修改后业务效果说明》，人工批准后才会生效。"
                )
            else:
                blocked_events.append(pres)
                reply = f"变更提案被安全网关拦截：`{pres.get('error')}`"
            return {
                "mode": "local_sag2_planner",
                "reply": reply,
                "sag2_trace": sag2_res,
                "query_results": query_results,
                "proposals": proposals,
                "blocked_events": blocked_events,
            }

        # Default: local knowledge engine synthesizes grounded scripts from retrieved evidence
        sag2_scripts = self.sag2_engine.synthesize_script_from_sag2(message, connection_id, sag2_res, database=database)
        ev_titles = [f"`{c['title']}` (Hop {c['hop']})" for c in sag2_res.get("evidence_chunks", [])[:5]]
        script_note = (
            f"已由 **本地知识库引擎**结合命中的表结构与知识直接生成 **{len(sag2_scripts)} 条参考脚本**（见下方脚本卡片，可一键打开到 SQL 工作台或提交审批）。"
            if sag2_scripts
            else "当前本地知识库尚未检索到相关表结构，请先点击「用大模型构建知识库」或「学习当前库数据」。"
        )
        return {
            "mode": "local_sag2_planner",
            "reply": (
                f"已完成 **本地知识库多跳检索**（耗时 `{sag2_res['latency_ms']} ms`），命中知识：{'、'.join(ev_titles) or '暂无'}\n\n"
                f"{script_note}\n\n"
                "如需更复杂的自然语言多轮推理与 SQL 生成，可在右上角 **「模型」** 中配置大模型供应商。"
            ),
            "sag2_trace": sag2_res,
            "generated_scripts": sag2_scripts,
            "query_results": query_results,
            "proposals": proposals,
            "blocked_events": blocked_events,
        }
