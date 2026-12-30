"""Zleap SAG2 embedding-free multi-hop knowledge engine (per-database local index + LLM enrichment).

Each database connection gets its own isolated local SQLite FTS5 + Entity-Relation SAG2 database
at `<data_dir>/sag2/<connection_id>.db`, ensuring clean isolation and fast per-database indexing.
"""

import importlib.util
import json
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import httpx

from app.connectors.factory import get_connector
from app.security.masker import apply_policies_to_rows
from app.store.system_db import DEFAULT_DATA_DIR, SystemDB, utc_now_iso

STOPWORDS = {
    "的", "了", "和", "是", "在", "把", "为", "将", "帮", "我", "请", "查", "查询", "一下",
    "有", "哪", "哪些", "什么", "如何", "怎么", "一个", "这个", "那个", "需要", "可以",
    "写", "生成", "脚本", "sql", "语句", "根据", "统计", "获取",
    "the", "and", "for", "with", "from", "select", "where", "table", "into",
}


def tokenize_for_fts5(text: str) -> str:
    """Tokenize mixed Chinese + English/SQL snake_case text for SQLite FTS5 BM25."""
    if not text:
        return ""
    tokens: List[str] = []
    for m in re.finditer(r"[A-Za-z_][A-Za-z0-9_]*|\d+", text):
        raw = m.group(0).lower()
        if len(raw) >= 1 and raw not in STOPWORDS:
            tokens.append(raw)
        if "_" in raw:
            for part in raw.split("_"):
                if len(part) >= 2 and part not in STOPWORDS:
                    tokens.append(part)
    for seg in re.findall(r"[\u4e00-\u9fff]+", text):
        n = len(seg)
        for ch in seg:
            if ch not in STOPWORDS:
                tokens.append(ch)
        for i in range(n - 1):
            bg = seg[i : i + 2]
            if bg not in STOPWORDS:
                tokens.append(bg)
    return " ".join(tokens)


_ZH_EN_QUERY_SYNONYMS: List[Tuple[Tuple[str, ...], Tuple[str, ...]]] = [
    (("余额", "结余"), ("balance", "bal", "ending", "closing", "init")),
    (("期初", "初始"), ("init", "opening", "begin", "initial")),
    (("期末", "结存"), ("end", "ending", "closing")),
    (("月份", "每月", "按月", "月度", "账期", "期间"), ("month", "period", "date", "time", "year")),
    (("金额", "总额", "发生额", "收入", "支出", "费用"), ("amount", "amt", "total", "money", "price", "fee")),
    (("借方", "贷方"), ("debit", "credit")),
    (("凭证", "分录", "记账", "流水", "账单", "明细"), ("voucher", "journal", "entry", "ledger", "trans", "detail", "bill", "flow")),
    (("科目", "账户", "账号"), ("subject", "account", "acct")),
    (("账套", "账簿"), ("book", "ledger")),
    (("合同",), ("contract",)),
    (("订单",), ("order",)),
    (("用户", "客户", "会员"), ("user", "customer", "member", "client")),
    (("组织", "公司", "机构", "部门"), ("org", "organization", "company", "dept")),
    (("供应商",), ("supplier", "vendor")),
    (("商品", "产品", "物料"), ("product", "item", "goods", "material")),
    (("退货", "退款"), ("return", "refund")),
    (("日志", "审计", "记录"), ("log", "audit", "record")),
    (("对话", "会话", "消息"), ("conversation", "chat", "message")),
]


def _has_chinese(text: Optional[str]) -> bool:
    return bool(text and re.search(r"[\u4e00-\u9fff]", text))


def extract_query_terms(query: str) -> List[str]:
    raw_tokens = tokenize_for_fts5(query).split()
    seen: Set[str] = set()
    ordered = sorted(raw_tokens, key=lambda t: (len(t) == 1, -len(t)))
    out: List[str] = []
    for tok in ordered:
        if tok not in seen and re.match(r"^[\u4e00-\u9fffA-Za-z0-9_]+$", tok):
            seen.add(tok)
            out.append(tok)
        if len(out) >= 20:
            break
    # Expand Chinese business terms to common English SQL table/column tokens so BM25 finds English-named tables
    q_low = (query or "").lower()
    for zh_keys, en_keys in _ZH_EN_QUERY_SYNONYMS:
        if any(zk in q_low for zk in zh_keys):
            for ek in en_keys:
                if ek not in seen:
                    seen.add(ek)
                    out.append(ek)
                if len(out) >= 32:
                    break
        if len(out) >= 32:
            break
    return out


def extract_entities(text: str, known_tables: Set[str]) -> List[str]:
    entities: Set[str] = set()
    low = text.lower()
    for t in known_tables:
        if re.search(rf"(?<![a-z0-9_]){re.escape(t)}(?![a-z0-9_])", low):
            entities.add(t)
    for m in re.findall(r"`([a-zA-Z_][a-zA-Z0-9_.]*)`", text):
        token = m.lower()
        entities.add(token)
        if "." in token:
            entities.add(token.split(".", 1)[0])
    for h in re.findall(r"^#+\s+(.+)$", text, flags=re.MULTILINE):
        clean_h = h.strip().lower()[:32]
        if clean_h:
            entities.add(clean_h)
    return sorted(entities)


def _safe_filename(conn_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", conn_id)


class SAG2Engine:
    """Per-database local SAG2 multi-hop retrieval & LLM-enriched knowledge engine."""

    def __init__(self, system_db: SystemDB, index_dir: Optional[Path] = None) -> None:
        self.system_db = system_db
        if index_dir is not None:
            p = Path(index_dir)
            # Backwards-compatible if a test passes a .db file path instead of directory
            self.index_dir = p.parent / "sag2" if p.suffix == ".db" else p
        else:
            self.index_dir = DEFAULT_DATA_DIR / "sag2"
        self.index_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.has_zleap_sdk = importlib.util.find_spec("zleap") is not None
        self.external_endpoint = os.getenv("SAG2_ENDPOINT", "").strip()

    @property
    def backend_mode(self) -> str:
        if self.external_endpoint:
            return "sag2_external_endpoint"
        if self.has_zleap_sdk:
            return "zleap_sag_sdk"
        return "sag2_per_db_fts5_multihop"

    def db_file_for(self, connection_id: str, database: Optional[str] = None) -> Path:
        base = _safe_filename(connection_id)
        if database and database.strip():
            return self.index_dir / f"sag2_{base}__{_safe_filename(database.strip())}.db"
        return self.index_dir / f"sag2_{base}.db"

    def delete_connection_knowledge(self, connection_id: str) -> Dict[str, Any]:
        """Physically delete ALL local SAG2 SQLite index files for this connection (including per-DB files)."""
        removed_files: List[str] = []
        prefix = f"sag2_{_safe_filename(connection_id)}"
        with self._lock:
            for p in list(self.index_dir.glob(f"{prefix}*")):
                if p.is_file():
                    try:
                        p.unlink()
                        removed_files.append(str(p))
                    except Exception:
                        pass
        removed_docs = 0
        for doc in self.system_db.list_knowledge_docs(connection_id):
            if doc.get("connection_id") == connection_id:
                if self.system_db.delete_knowledge_doc(doc["id"]):
                    removed_docs += 1
        return {"removed_files": removed_files, "removed_docs": removed_docs}

    def _connect(self, connection_id: str, database: Optional[str] = None) -> sqlite3.Connection:
        path = self.db_file_for(connection_id, database)
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        self._ensure_schema(conn)
        return conn

    def _ensure_schema(self, conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sag2_chunks (
                chunk_id TEXT PRIMARY KEY,
                connection_id TEXT NOT NULL,
                source_type TEXT NOT NULL,
                source_ref TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                entities_json TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS sag2_fts USING fts5(
                chunk_id UNINDEXED,
                connection_id UNINDEXED,
                title_tok,
                content_tok,
                tokenize='unicode61'
            );

            CREATE TABLE IF NOT EXISTS sag2_chunk_entities (
                chunk_id TEXT NOT NULL,
                connection_id TEXT NOT NULL,
                entity TEXT NOT NULL,
                PRIMARY KEY (chunk_id, entity)
            );

            CREATE INDEX IF NOT EXISTS idx_sag2_ce_entity
                ON sag2_chunk_entities(connection_id, entity);

            CREATE TABLE IF NOT EXISTS sag2_edges (
                connection_id TEXT NOT NULL,
                src_entity TEXT NOT NULL,
                dst_entity TEXT NOT NULL,
                edge_label TEXT NOT NULL,
                PRIMARY KEY (connection_id, src_entity, dst_entity, edge_label)
            );
            """
        )

    def _clear_index(self, conn: sqlite3.Connection) -> None:
        conn.execute("DELETE FROM sag2_fts")
        conn.execute("DELETE FROM sag2_chunk_entities")
        conn.execute("DELETE FROM sag2_edges")
        conn.execute("DELETE FROM sag2_chunks")

    def _insert_chunk(
        self,
        conn: sqlite3.Connection,
        chunk_id: str,
        connection_id: str,
        source_type: str,
        source_ref: str,
        title: str,
        content: str,
        entities: List[str],
    ) -> None:
        now = utc_now_iso()
        conn.execute(
            """
            INSERT OR REPLACE INTO sag2_chunks
            (chunk_id, connection_id, source_type, source_ref, title, content, entities_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (chunk_id, connection_id, source_type, source_ref, title, content, json.dumps(entities, ensure_ascii=False), now),
        )
        conn.execute(
            "INSERT INTO sag2_fts (chunk_id, connection_id, title_tok, content_tok) VALUES (?, ?, ?, ?)",
            (chunk_id, connection_id, tokenize_for_fts5(title), tokenize_for_fts5(content)),
        )
        for ent in entities:
            conn.execute(
                "INSERT OR IGNORE INTO sag2_chunk_entities (chunk_id, connection_id, entity) VALUES (?, ?, ?)",
                (chunk_id, connection_id, ent.lower()),
            )

    def sync_connection_knowledge(self, connection_id: str, database: Optional[str] = None) -> Dict[str, Any]:
        """Rebuild dedicated local SAG2 index for this database (reads tables directly unless explicitly set to NONE)."""
        t0 = time.perf_counter()
        conn_rec = self.system_db.get_connection(connection_id, include_password=True)
        if not conn_rec:
            raise ValueError(f"连接不存在: {connection_id}")
        if database and database.strip():
            conn_rec = {**conn_rec, "database_name": database.strip()}

        tmap, cmap = self.system_db.get_permissions(connection_id)
        connector = get_connector(conn_rec)

        objects: List[Dict[str, Any]] = []
        try:
            objects = [o for o in connector.list_objects() if o.get("object_type") in ("table", "view", "collection", "key_prefix")]
        except Exception:
            objects = []

        authorized_names: List[str] = []
        authorized_set: Set[str] = set()
        for obj in objects:
            name = obj["name"]
            lvl = tmap.get(name.lower(), "READ_DATA")
            if lvl != "NONE":
                authorized_names.append(name)
                authorized_set.add(name.lower())

        active_db = (database or conn_rec.get("database_name") or "").strip()
        active_db_low = active_db.lower()
        expected_profile_id = f"doc_auto_profile_{connection_id}_{_safe_filename(active_db)}" if active_db else ""

        def _doc_matches_active_db(doc: Dict[str, Any]) -> bool:
            if not active_db_low:
                return True
            doc_id = str(doc.get("id") or "")
            doc_type = str(doc.get("doc_type") or "")
            tags_low = [str(t).strip().lower() for t in (doc.get("tags") or [])]

            # Explicit db:<name> tag scopes any business_rule / approved_sql to that exact DB
            db_tags = [t[3:] for t in tags_low if t.startswith("db:") and len(t) > 3]
            if db_tags:
                return active_db_low in db_tags

            # Auto-generated schema profile docs MUST strictly match the active database only
            if doc_type == "data_profile" or doc_id.startswith(f"doc_auto_profile_{connection_id}_"):
                if expected_profile_id and doc_id == expected_profile_id:
                    return True
                return active_db_low in tags_low
            return True

        docs = [d for d in self.system_db.list_knowledge_docs(connection_id) if _doc_matches_active_db(d)]
        virtual_rels = self.system_db.list_virtual_relations(connection_id)

        indexed_schemas = 0
        indexed_docs = 0
        indexed_edges = 0

        with self._lock:
            idx_conn = self._connect(connection_id, database)
            try:
                self._clear_index(idx_conn)

                # 1. Index tables (omitting explicitly BLOCKed columns)
                for tname in authorized_names:
                    try:
                        schema = connector.get_object_schema(tname)
                    except Exception:
                        continue
                    lvl = tmap.get(tname.lower(), "READ_DATA")
                    t_col_pol = cmap.get(tname.lower(), {})
                    t_comment = (schema.get("comment") or "").strip()
                    t_ts = (schema.get("tablespace") or "").strip()
                    meta_line = f"对象类型: {schema.get('object_type', 'table')} | 当前行数: {schema.get('row_count')}"
                    if t_ts:
                        meta_line += f" | 表空间: {t_ts}"
                    if t_comment:
                        meta_line += f" | 表注释: {t_comment}"
                    lines = [
                        f"# 表结构卡片: `{tname}` (授权级别: {lvl})",
                        meta_line,
                        "## 可见字段列表",
                    ]
                    entities: Set[str] = {tname.lower()}
                    for col in schema.get("columns", []):
                        cname = col["name"]
                        pol = t_col_pol.get(cname.lower(), {}).get("policy", "PLAIN")
                        if pol == "BLOCK":
                            continue
                        pk_flag = " [PK]" if col.get("primary_key") else ""
                        mask_flag = f" [需脱敏:{t_col_pol[cname.lower()].get('mask_type')}]" if pol == "MASK" else ""
                        lines.append(
                            f"- `{tname}.{cname}` ({col.get('data_type')}){pk_flag}{mask_flag} {col.get('comment') or ''}"
                        )
                        entities.add(cname.lower())
                        entities.add(f"{tname.lower()}.{cname.lower()}")

                    fks = schema.get("foreign_keys", [])
                    if fks:
                        lines.append("## 物理外键关联")
                        for fk in fks:
                            to_tbl = fk["to_table"].lower()
                            if to_tbl in authorized_set:
                                lines.append(
                                    f"- `{tname}.{fk['from_column']}` -> `{fk['to_table']}.{fk['to_column']}`"
                                )
                                idx_conn.execute(
                                    "INSERT OR IGNORE INTO sag2_edges VALUES (?, ?, ?, ?)",
                                    (connection_id, tname.lower(), to_tbl, f"FK:{fk['from_column']}->{fk['to_column']}"),
                                )
                                idx_conn.execute(
                                    "INSERT OR IGNORE INTO sag2_edges VALUES (?, ?, ?, ?)",
                                    (connection_id, to_tbl, tname.lower(), f"REF_BY:{tname}.{fk['from_column']}"),
                                )
                                indexed_edges += 1
                                entities.add(to_tbl)

                    content = "\n".join(lines)
                    self._insert_chunk(
                        idx_conn,
                        chunk_id=f"schema:{connection_id}:{tname.lower()}",
                        connection_id=connection_id,
                        source_type="schema",
                        source_ref=tname,
                        title=f"表结构 {tname} ({lvl})",
                        content=content,
                        entities=sorted(entities),
                    )
                    indexed_schemas += 1

                # 2. Index virtual foreign keys
                for rel in virtual_rels:
                    src = rel["source_table"].lower()
                    dst = rel["target_table"].lower()
                    if src not in authorized_set or dst not in authorized_set:
                        continue
                    rel_text = (
                        f"逻辑外键关系: `{rel['source_table']}.{rel['source_column']}` "
                        f"关联 `{rel['target_table']}.{rel['target_column']}` ({rel['relation_type']}). "
                        f"{rel.get('description', '')}"
                    )
                    self._insert_chunk(
                        idx_conn,
                        chunk_id=f"rel:{rel['id']}",
                        connection_id=connection_id,
                        source_type="virtual_relation",
                        source_ref=rel["id"],
                        title=f"关联关系 {rel['source_table']} -> {rel['target_table']}",
                        content=rel_text,
                        entities=[src, dst, f"{src}.{rel['source_column'].lower()}", f"{dst}.{rel['target_column'].lower()}"],
                    )
                    idx_conn.execute(
                        "INSERT OR IGNORE INTO sag2_edges VALUES (?, ?, ?, ?)",
                        (connection_id, src, dst, f"VIRTUAL:{rel['source_column']}->{rel['target_column']}"),
                    )
                    idx_conn.execute(
                        "INSERT OR IGNORE INTO sag2_edges VALUES (?, ?, ?, ?)",
                        (connection_id, dst, src, f"VIRTUAL_REF:{src}.{rel['source_column']}"),
                    )
                    indexed_edges += 1

                # 3. Index business knowledge docs, LLM-built profiles & approved SQL
                for doc in docs:
                    ents = extract_entities(doc["title"] + "\n" + doc["content"], authorized_set)
                    for tag in doc.get("tags", []):
                        ents.append(str(tag).lower())
                    self._insert_chunk(
                        idx_conn,
                        chunk_id=f"doc:{doc['id']}",
                        connection_id=connection_id,
                        source_type=doc.get("doc_type", "business_rule"),
                        source_ref=doc["id"],
                        title=doc["title"],
                        content=doc["content"],
                        entities=sorted(set(ents)),
                    )
                    indexed_docs += 1

                idx_conn.commit()
            finally:
                idx_conn.close()

        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        return {
            "connection_id": connection_id,
            "database": database or conn_rec.get("database_name") or "",
            "index_file": str(self.db_file_for(connection_id, database)),
            "backend_mode": self.backend_mode,
            "indexed_schemas": indexed_schemas,
            "indexed_docs": indexed_docs,
            "indexed_edges": indexed_edges,
            "excluded_none_tables": len(objects) - len(authorized_names),
            "latency_ms": latency_ms,
        }

    def reindex_offline_knowledge(self, connection_id: str, database: Optional[str] = None) -> Dict[str, Any]:
        """Re-index locally stored virtual relations & knowledge docs without connecting to the remote DB."""
        conn_rec = self.system_db.get_connection(connection_id, include_password=False)
        if not conn_rec:
            return {"connection_id": connection_id, "indexed_docs": 0, "indexed_edges": 0}
        rels = self.system_db.list_virtual_relations(connection_id)
        docs = self.system_db.list_knowledge_docs(connection_id)
        if not rels and not docs:
            return {"connection_id": connection_id, "indexed_docs": 0, "indexed_edges": 0}

        indexed_docs = 0
        indexed_edges = 0
        with self._lock:
            idx_conn = self._connect(connection_id, database)
            try:
                for rel in rels:
                    src = rel["source_table"].lower()
                    dst = rel["target_table"].lower()
                    rel_text = (
                        f"虚拟业务关联: {rel['source_table']}.{rel['source_column']} "
                        f"({rel['relation_type']}) -> {rel['target_table']}.{rel['target_column']}。"
                        f"说明: {rel.get('description', '')}"
                    )
                    self._insert_chunk(
                        idx_conn,
                        chunk_id=f"rel:{rel['id']}",
                        connection_id=connection_id,
                        source_type="virtual_relation",
                        source_ref=rel["id"],
                        title=f"关联关系 {rel['source_table']} -> {rel['target_table']}",
                        content=rel_text,
                        entities=[src, dst, f"{src}.{rel['source_column'].lower()}", f"{dst}.{rel['target_column'].lower()}"],
                    )
                    idx_conn.execute(
                        "INSERT OR IGNORE INTO sag2_edges VALUES (?, ?, ?, ?)",
                        (connection_id, src, dst, f"VIRTUAL:{rel['source_column']}->{rel['target_column']}"),
                    )
                    idx_conn.execute(
                        "INSERT OR IGNORE INTO sag2_edges VALUES (?, ?, ?, ?)",
                        (connection_id, dst, src, f"VIRTUAL_REF:{src}.{rel['source_column']}"),
                    )
                    indexed_edges += 1

                for doc in docs:
                    ents = [str(tag).lower() for tag in doc.get("tags", [])]
                    self._insert_chunk(
                        idx_conn,
                        chunk_id=f"doc:{doc['id']}",
                        connection_id=connection_id,
                        source_type=doc.get("doc_type", "business_rule"),
                        source_ref=doc["id"],
                        title=doc["title"],
                        content=doc["content"],
                        entities=sorted(set(ents)),
                    )
                    indexed_docs += 1

                idx_conn.commit()
            finally:
                idx_conn.close()
        return {"connection_id": connection_id, "indexed_docs": indexed_docs, "indexed_edges": indexed_edges}

    def get_index_stats(self, connection_id: str, database: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            conn = self._connect(connection_id, database)
            try:
                total_chunks = conn.execute("SELECT COUNT(*) FROM sag2_chunks").fetchone()[0]
                by_type = {
                    r["source_type"]: r["cnt"]
                    for r in conn.execute("SELECT source_type, COUNT(*) AS cnt FROM sag2_chunks GROUP BY source_type").fetchall()
                }
                edges = conn.execute("SELECT COUNT(*) FROM sag2_edges").fetchone()[0]
                return {
                    "connection_id": connection_id,
                    "database": database or "",
                    "index_file": str(self.db_file_for(connection_id, database)),
                    "backend_mode": self.backend_mode,
                    "total_chunks": total_chunks,
                    "by_type": by_type,
                    "total_edges": edges,
                }
            finally:
                conn.close()

    def search_multihop(
        self,
        query: str,
        connection_id: str,
        max_hops: int = 2,
        top_k: int = 6,
        database: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Execute embedding-free BM25 Hop-1 + Entity/Relation Graph Hop-2 retrieval on this DB's local SAG2."""
        t0 = time.perf_counter()
        conn_rec = self.system_db.get_connection(connection_id, include_password=False)
        eff_db = (database or (conn_rec.get("database_name") if conn_rec else "") or "").strip() or None
        expected_profile_id = f"doc_auto_profile_{connection_id}_{_safe_filename(eff_db)}" if eff_db else ""
        tmap, _ = self.system_db.get_permissions(connection_id)

        eff_db_low = (eff_db or "").lower()

        def _is_chunk_allowed(row: sqlite3.Row) -> bool:
            if row["source_type"] == "schema":
                return tmap.get(row["source_ref"].lower(), "READ_DATA") != "NONE"
            # Strictly prevent cross-database profile leakage even on legacy index files
            if expected_profile_id and (
                row["source_type"] == "data_profile"
                or str(row["source_ref"] or "").startswith(f"doc_auto_profile_{connection_id}_")
            ):
                return str(row["source_ref"] or "") == expected_profile_id
            # Strictly enforce database-level isolation for business_rule / approved_sql / feedback docs
            if eff_db_low:
                try:
                    ents_low = [str(e).strip().lower() for e in json.loads(row["entities_json"] or "[]")]
                except Exception:
                    ents_low = []
                db_tags = [e[3:] for e in ents_low if e.startswith("db:") and len(e) > 3]
                if db_tags and eff_db_low not in db_tags:
                    return False
                m_db = re.search(r"适用数据库[：:]\s*`([^`]+)`", row["content"] or "")
                if m_db and m_db.group(1).strip().lower() != eff_db_low:
                    return False
            return True

        terms = extract_query_terms(query)
        hops: List[Dict[str, Any]] = []
        collected: Dict[str, Dict[str, Any]] = {}
        activated_entities: Set[str] = set()

        with self._lock:
            conn = self._connect(connection_id, eff_db)
            try:
                cnt = conn.execute("SELECT COUNT(*) FROM sag2_chunks").fetchone()[0]
                if cnt == 0:
                    conn.close()
                    self.sync_connection_knowledge(connection_id, database=eff_db)
                    conn = self._connect(connection_id, eff_db)

                # Hop 1: FTS5 BM25 lexical matching
                if terms:
                    fts_expr = " OR ".join(f'"{t}"' for t in terms)
                    rows = conn.execute(
                        """
                        SELECT c.*, -bm25(sag2_fts, 0.0, 0.0, 3.0, 1.0) AS raw_score
                        FROM sag2_fts
                        JOIN sag2_chunks c ON c.chunk_id = sag2_fts.chunk_id
                        WHERE sag2_fts MATCH ?
                        ORDER BY raw_score DESC
                        LIMIT ?
                        """,
                        (fts_expr, max(top_k, 8)),
                    ).fetchall()
                    for r in rows:
                        if not _is_chunk_allowed(r):
                            continue
                        ents = json.loads(r["entities_json"] or "[]")
                        cid = r["chunk_id"]
                        score = float(r["raw_score"] or 0.0)
                        if r["source_type"] in ("business_rule", "data_profile"):
                            score *= 1.25
                        collected[cid] = {
                            "chunk_id": cid,
                            "source_type": r["source_type"],
                            "source_ref": r["source_ref"],
                            "title": r["title"],
                            "content": r["content"],
                            "score": round(score, 4),
                            "hop": 1,
                            "entities": ents,
                        }

                hop1_sorted = sorted(collected.values(), key=lambda x: -x["score"])[: max(4, top_k)]
                hop1_seed_entities: Set[str] = set()
                for c in hop1_sorted:
                    hop1_seed_entities.update(e.lower() for e in c["entities"])
                activated_entities.update(hop1_seed_entities)
                hops.append(
                    {
                        "hop": 1,
                        "query_terms": terms[:12],
                        "activated_entities": sorted(hop1_seed_entities)[:16],
                        "chunk_ids": [c["chunk_id"] for c in hop1_sorted],
                        "note": f"本地独立 SAG2 BM25 词法粗筛命中 {len(hop1_sorted)} 条证据",
                    }
                )

                # Hop 2+: Entity-Relation Multi-Hop Expansion
                current_entities = set(hop1_seed_entities)
                for hop_num in range(2, max(1, max_hops) + 1):
                    if not current_entities:
                        break
                    placeholders = ",".join("?" for _ in current_entities)
                    edge_rows = conn.execute(
                        f"SELECT src_entity, dst_entity, edge_label FROM sag2_edges WHERE src_entity IN ({placeholders})",
                        sorted(current_entities),
                    ).fetchall()
                    expanded_entities = set(current_entities)
                    for er in edge_rows:
                        expanded_entities.add(er["dst_entity"].lower())

                    ph2 = ",".join("?" for _ in expanded_entities)
                    cand_rows = conn.execute(
                        f"""
                        SELECT c.*, COUNT(ce.entity) AS overlap
                        FROM sag2_chunk_entities ce
                        JOIN sag2_chunks c ON c.chunk_id = ce.chunk_id
                        WHERE ce.entity IN ({ph2})
                        GROUP BY c.chunk_id
                        ORDER BY (CASE WHEN c.source_type='schema' THEN 1 ELSE 0 END) DESC, overlap DESC
                        LIMIT 12
                        """,
                        sorted(expanded_entities),
                    ).fetchall()

                    new_ids: List[str] = []
                    next_entities: Set[str] = set()
                    for r in cand_rows:
                        cid = r["chunk_id"]
                        if cid in collected or not _is_chunk_allowed(r):
                            continue
                        ents = json.loads(r["entities_json"] or "[]")
                        dec_score = round(float(r["overlap"]) * 0.65, 4)
                        collected[cid] = {
                            "chunk_id": cid,
                            "source_type": r["source_type"],
                            "source_ref": r["source_ref"],
                            "title": r["title"],
                            "content": r["content"],
                            "score": dec_score,
                            "hop": hop_num,
                            "entities": ents,
                        }
                        new_ids.append(cid)
                        next_entities.update(e.lower() for e in ents)
                        if len(new_ids) >= top_k:
                            break

                    activated_entities.update(expanded_entities)
                    hops.append(
                        {
                            "hop": hop_num,
                            "query_terms": sorted(expanded_entities - current_entities)[:10] or sorted(current_entities)[:10],
                            "activated_entities": sorted(expanded_entities)[:20],
                            "chunk_ids": new_ids,
                            "note": f"沿实体与外键/虚拟关系图谱扩展，新增 {len(new_ids)} 条关联表结构/规则证据",
                        }
                    )
                    current_entities = next_entities - activated_entities
                    if not new_ids:
                        break
            finally:
                conn.close()

        evidence = sorted(
            collected.values(),
            key=lambda x: (x["hop"] == 1, x["score"]),
            reverse=True,
        )[: max(top_k, 8)]

        return {
            "query": query,
            "backend_mode": self.backend_mode,
            "index_file": str(self.db_file_for(connection_id, eff_db)),
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
            "hops": hops,
            "activated_entities": sorted(activated_entities)[:25],
            "evidence_chunks": evidence,
        }

    def record_approved_sql(self, connection_id: str, title: str, sql: str, explanation: str) -> None:
        self.system_db.upsert_knowledge_doc(
            {
                "connection_id": connection_id,
                "title": f"[已审核历史] {title}",
                "doc_type": "approved_sql",
                "tags": ["approved_sql", "历史变更"],
                "content": f"## 已人工审核通过的变更方案\n```sql\n{sql}\n```\n\n### 效果说明\n{explanation}",
            }
        )
        try:
            self.sync_connection_knowledge(connection_id)
        except Exception:
            pass

    def record_copilot_feedback(
        self,
        connection_id: str,
        rating: str,
        user_query: str,
        assistant_reply: str = "",
        sql: Optional[str] = None,
        correction_note: Optional[str] = None,
        database: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Persist human thumbs-up (verified exemplar) or thumbs-down (correction rule) into the active DB's knowledge base."""
        conn_rec = self.system_db.get_connection(connection_id, include_password=False)
        eff_db = (database or (conn_rec.get("database_name") if conn_rec else "") or "").strip()
        short_q = user_query.strip().replace("\n", " ")[:28]
        tags: List[str] = []
        if eff_db:
            tags.append(f"db:{eff_db}")

        if rating == "good":
            tags.extend(["正向反馈", "已验证SQL", "approved_sql"])
            sql_block = f"```sql\n{sql.strip()}\n```\n\n" if sql and sql.strip() else ""
            doc = self.system_db.upsert_knowledge_doc(
                {
                    "connection_id": connection_id,
                    "title": f"[正例学习] {short_q}",
                    "doc_type": "approved_sql",
                    "tags": tags,
                    "content": (
                        f"## 用户认可的高质量问答与 SQL\n"
                        f"- **原始需求**：{user_query.strip()}\n"
                        + (f"- **适用数据库**：`{eff_db}`\n\n" if eff_db else "\n")
                        + sql_block
                        + (f"### 回答要点\n{assistant_reply.strip()[:800]}" if assistant_reply.strip() else "")
                    ),
                }
            )
            learned_msg = "已记录为正例并加入当前库知识库，后续类似问题将优先参考此写法。"
        else:
            tags.extend(["纠偏反馈", "避坑规则"])
            wrong_sql = f"```sql\n{sql.strip()}\n```\n\n" if sql and sql.strip() else ""
            note = (correction_note or "").strip() or "用户标记该回答/SQL 不符合需求，后续遇到同类问题需重新核对真实表结构与字段含义。"
            doc = self.system_db.upsert_knowledge_doc(
                {
                    "connection_id": connection_id,
                    "title": f"[纠偏规则] {short_q}",
                    "doc_type": "business_rule",
                    "tags": tags,
                    "content": (
                        f"## 负向反馈与纠偏规则（避免再次犯错）\n"
                        f"- **原始需求**：{user_query.strip()}\n"
                        + (f"- **适用数据库**：`{eff_db}`\n" if eff_db else "")
                        + f"- **人工纠偏说明**：{note}\n\n"
                        + (f"### 此前不符合需求的 SQL（请勿照搬）\n{wrong_sql}" if wrong_sql else "")
                    ),
                }
            )
            learned_msg = "已记录纠偏规则并同步到当前库知识库，后续生成 SQL 时会自动避开该错误。"

        sync_res = self.sync_connection_knowledge(connection_id, database=eff_db or None)
        self.system_db.append_audit_log(
            actor="HUMAN_FEEDBACK",
            action=f"COPILOT_FEEDBACK_{rating.upper()}",
            outcome="LEARNED",
            target=short_q,
            connection_id=connection_id,
            detail={"database": eff_db, "doc_id": doc["id"], "has_correction": bool(correction_note)},
        )
        return {"ok": True, "rating": rating, "doc": doc, "message": learned_msg, "sync": sync_res}

    MAX_SCHEMA_TABLES = 80
    MAX_COLS_PER_TABLE = 40
    MAX_LLM_SCHEMA_PROMPT_CHARS = 10000

    def _enrich_profile_with_llm(self, conn_rec: Dict[str, Any], raw_profile_md: str) -> Tuple[str, Optional[str]]:
        """Call configured LLM (OpenAI-compat or Anthropic) to synthesize business semantics from schema & relations only."""
        llm = self.system_db.get_llm_settings(include_key=True)
        can_call = llm.get("enabled") and (
            llm.get("api_key") or "localhost" in llm.get("base_url", "") or "127.0.0.1" in llm.get("base_url", "")
        )
        if not can_call:
            return "", None

        prompt = (
            f"请分析以下数据库 `{conn_rec['name']}` ({conn_rec['db_type']}) 的表结构、字段、索引与表关系元数据（不含表内行数据），"
            "输出精炼的 Markdown 知识补充（供本地知识库后续检索与写 SQL 使用），包含：\n"
            "1. 核心业务域与各表职责；\n"
            "2. 关键表间关联 JOIN 路径说明；\n"
            "3. 3~5 条常用分析查询 SQL 模板（严格使用给出的表名和字段名，优先命中索引）。\n\n"
            f"{raw_profile_md[:self.MAX_LLM_SCHEMA_PROMPT_CHARS]}"
        )
        try:
            headers: Dict[str, str] = {
                "Content-Type": "application/json",
                "Connection": "close",
                "Accept-Encoding": "identity",
                **(llm.get("custom_headers") or {}),
            }
            with httpx.Client(http2=False, timeout=httpx.Timeout(90.0, connect=15.0)) as client:
                if llm.get("api_format") == "anthropic":
                    headers["x-api-key"] = llm.get("api_key") or ""
                    if llm.get("api_key"):
                        headers["Authorization"] = f"Bearer {llm['api_key']}"
                    headers["anthropic-version"] = "2023-06-01"
                    base = llm["base_url"].rstrip("/")
                    url = base if base.endswith("/messages") else (base + "/messages" if base.endswith("/v1") else base + "/v1/messages")
                    resp = client.post(
                        url,
                        headers=headers,
                        json={
                            "model": llm["model"],
                            "max_tokens": 1800,
                            "temperature": 0.1,
                            "messages": [{"role": "user", "content": prompt}],
                        },
                    )
                    if resp.status_code == 200:
                        blocks = resp.json().get("content") or []
                        text = "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
                        return text, llm["model"]
                else:
                    if llm.get("api_key"):
                        headers["Authorization"] = f"Bearer {llm['api_key']}"
                    parts: List[str] = []
                    try:
                        with client.stream(
                            "POST",
                            llm["base_url"].rstrip("/") + "/chat/completions",
                            headers=headers,
                            json={
                                "model": llm["model"],
                                "temperature": 0.1,
                                "stream": True,
                                "messages": [
                                    {"role": "system", "content": "你是资深数据库架构师与 SQL 优化专家。"},
                                    {"role": "user", "content": prompt},
                                ],
                            },
                        ) as resp:
                            if resp.status_code == 200:
                                ctype = (resp.headers.get("content-type") or "").lower()
                                if "text/event-stream" not in ctype and "application/json" in ctype:
                                    data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                                    text = data["choices"][0]["message"]["content"].strip()
                                    return text, llm["model"]
                                for line in resp.iter_lines():
                                    s = (line or "").strip()
                                    if not s.startswith("data:"):
                                        continue
                                    ds = s[5:].strip()
                                    if ds == "[DONE]":
                                        break
                                    try:
                                        ch = json.loads(ds)
                                        delta = (ch.get("choices") or [{}])[0].get("delta") or {}
                                        if delta.get("content"):
                                            parts.append(str(delta["content"]))
                                    except Exception:
                                        continue
                    except Exception:
                        pass
                    if parts:
                        return "".join(parts).strip(), llm["model"]
        except Exception:
            pass
        return "", None

    def build_data_knowledge_from_db(
        self,
        connection_id: str,
        use_llm: bool = True,
        database: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Extract schema-only metadata (tables, columns, indexes, foreign keys & relations; NO row data) with context limits."""
        t0 = time.perf_counter()
        conn_rec = self.system_db.get_connection(connection_id, include_password=True)
        if not conn_rec:
            raise ValueError(f"连接不存在: {connection_id}")
        if database and database.strip():
            conn_rec = {**conn_rec, "database_name": database.strip()}

        tmap, cmap = self.system_db.get_permissions(connection_id)
        connector = get_connector(conn_rec)
        all_objects = [
            o for o in connector.list_objects() if o.get("object_type") in ("table", "view", "collection", "key_prefix")
        ]

        # Directly read all tables unless explicitly excluded with NONE, respecting context table limit
        authorized_objs = [o for o in all_objects if tmap.get(o["name"].lower(), "READ_DATA") != "NONE"]
        truncated_tables = max(0, len(authorized_objs) - self.MAX_SCHEMA_TABLES)
        scoped_objs = authorized_objs[: self.MAX_SCHEMA_TABLES]
        authorized_set = {o["name"].lower() for o in scoped_objs}

        existing_rels = self.system_db.list_virtual_relations(connection_id)
        existing_rel_keys = {
            (r["source_table"].lower(), r["source_column"].lower(), r["target_table"].lower())
            for r in existing_rels
        }

        db_label = conn_rec.get("database_name") or conn_rec["name"]
        sections: List[str] = [
            f"# 数据库表结构与关系知识：{conn_rec['name']} / {db_label} ({conn_rec['db_type']})",
            (
                f"构建时间：`{utc_now_iso()[:19].replace('T', ' ')}` · "
                f"已采集表/视图：**{len(scoped_objs)}** 个"
                + (f"（受上下文限制截断，共 {len(authorized_objs)} 个）" if truncated_tables else "")
                + " · 仅包含表信息、字段、索引与表关系（不含表内行数据）。"
            ),
            "",
        ]
        learned_tables: List[Dict[str, Any]] = []
        explicit_relations: List[str] = []
        discovered_joins: List[str] = []
        optimization_hints: List[str] = []

        for obj in scoped_objs:
            tname = obj["name"]
            obj_type = obj.get("object_type", "table")
            lvl = tmap.get(tname.lower(), "READ_DATA")
            t_cpol = cmap.get(tname.lower(), {})
            try:
                schema = connector.get_object_schema(tname)
            except Exception:
                continue

            cols = schema.get("columns", [])
            indexes = schema.get("indexes", [])
            fks = schema.get("foreign_keys", [])
            indexed_cols: Set[str] = set()
            for idx in indexes:
                for ic in idx.get("columns", []):
                    indexed_cols.add(ic.lower())
            for c in cols:
                if c.get("primary_key"):
                    indexed_cols.add(c["name"].lower())

            # Filter out BLOCK columns & apply per-table column limit for context budget
            visible_cols = [c for c in cols if t_cpol.get(c["name"].lower(), {}).get("policy", "PLAIN") != "BLOCK"]
            scoped_cols = visible_cols[: self.MAX_COLS_PER_TABLE]
            omitted_cols = max(0, len(visible_cols) - self.MAX_COLS_PER_TABLE)

            t_comment = (schema.get("comment") or obj.get("comment") or "").strip()
            t_ts = (schema.get("tablespace") or obj.get("tablespace") or "").strip()
            missing_col_comments = sum(1 for c in visible_cols if not _has_chinese(c.get("comment")))

            header_extra: List[str] = [f"{len(visible_cols)} 列"]
            if t_ts:
                header_extra.append(f"表空间: {t_ts}")
            if t_comment:
                header_extra.append(t_comment)
            sections.append(f"## {obj_type.upper()} `{tname}`（{' · '.join(header_extra)}）")
            col_parts: List[str] = []
            for c in scoped_cols:
                flags: List[str] = []
                if c.get("primary_key"):
                    flags.append("PK")
                elif c["name"].lower() in indexed_cols:
                    flags.append("IDX")
                if c.get("nullable") is False:
                    flags.append("NOT NULL")
                flag_str = f" [{'/'.join(flags)}]" if flags else ""
                c_cmt = (c.get("comment") or "").strip()
                cmt_str = f" — {c_cmt}" if c_cmt else ""
                col_parts.append(f"`{c['name']}` ({c.get('data_type', 'TEXT')}{flag_str}{cmt_str})")
            if omitted_cols:
                col_parts.append(f"... 其余 {omitted_cols} 列已省略")
            sections.append(f"- **字段**：{', '.join(col_parts) if col_parts else '暂无字段元数据'}")

            if indexes:
                idx_desc = ", ".join(f"`{i['name']}({','.join(i['columns'])})`" for i in indexes[:8])
                sections.append(f"- **索引**：{idx_desc}")
            else:
                optimization_hints.append(f"表 `{tname}` 暂无二级索引，高频过滤/关联列建议视查询情况补充索引")

            if fks:
                fk_strs = [f"`{tname}.{fk['from_column']}` -> `{fk['to_table']}.{fk['to_column']}`" for fk in fks]
                sections.append(f"- **物理外键**：{'; '.join(fk_strs)}")
                explicit_relations.extend(fk_strs)

            # Infer logical joins from *_id naming convention
            for c in visible_cols:
                cname = c["name"].lower()
                if cname.endswith("_id") and cname != "id":
                    stem = cname[:-3]
                    candidates = [stem, stem + "s", stem + "es"]
                    for cand in candidates:
                        if cand in authorized_set and cand != tname.lower():
                            fk_exists = any(
                                fk["from_column"].lower() == cname and fk["to_table"].lower() == cand for fk in fks
                            )
                            if not fk_exists and (tname.lower(), cname, cand) not in existing_rel_keys:
                                discovered_joins.append(f"`{tname}.{c['name']}` -> `{cand}.id`（字段命名推断）")
                            break

            sections.append("")
            learned_tables.append(
                {
                    "table": tname,
                    "access_level": lvl,
                    "column_count": len(visible_cols),
                    "indexed_columns": sorted(indexed_cols),
                    "foreign_key_count": len(fks),
                    "has_chinese_comment": _has_chinese(t_comment),
                    "missing_col_comments": missing_col_comments,
                }
            )

        tables_no_zh = [t["table"] for t in learned_tables if not t.get("has_chinese_comment")]
        total_cols_cnt = sum(t.get("column_count", 0) for t in learned_tables)
        missing_cols_cnt = sum(t.get("missing_col_comments", 0) for t in learned_tables)
        comment_warning = ""
        if learned_tables and (len(tables_no_zh) > 0 or missing_cols_cnt > 0):
            comment_warning = (
                f"检测到 {len(tables_no_zh)}/{len(learned_tables)} 张表缺少中文表注释、"
                f"{missing_cols_cnt}/{total_cols_cnt} 列缺少中文字段注释；建议在数据库补充注释或在知识库中录入业务口径，以显著提升 AI 生成 SQL 准确率。"
            )
            sections.append("## 元数据注释缺失提示")
            sections.append(f"- {comment_warning}")
            sections.append("")

        if existing_rels:
            sections.append("## 已配置的逻辑表关系")
            for r in existing_rels:
                note = f"（{r['description']}）" if r.get("description") else ""
                sections.append(
                    f"- `{r['source_table']}.{r['source_column']}` -> `{r['target_table']}.{r['target_column']}`{note}"
                )
            sections.append("")

        if discovered_joins:
            sections.append("## 自动推断的潜在表关联")
            for dj in discovered_joins[:25]:
                sections.append(f"- {dj}")
            sections.append("")

        if optimization_hints:
            sections.append("## 索引与查询建议")
            for h in optimization_hints[:8]:
                sections.append(f"- {h}")
            sections.append("")

        raw_md = "\n".join(sections)
        llm_used: Optional[str] = None
        if use_llm and learned_tables:
            enriched_md, llm_used = self._enrich_profile_with_llm(conn_rec, raw_md)
            if enriched_md:
                raw_md = raw_md + "\n## 大模型语义增强与常用查询模板\n" + enriched_md

        doc_id = f"doc_auto_profile_{connection_id}_{_safe_filename(db_label)}"
        doc = self.system_db.upsert_knowledge_doc(
            {
                "id": doc_id,
                "connection_id": connection_id,
                "title": f"[表结构知识] {db_label}" + (f" (LLM: {llm_used})" if llm_used else ""),
                "doc_type": "data_profile",
                "tags": ["表结构", "表关系", "字段元数据", db_label, conn_rec["db_type"]],
                "content": raw_md,
            }
        )
        sync_res = self.sync_connection_knowledge(connection_id, database=database)
        self.system_db.append_audit_log(
            actor="AI_KNOWLEDGE_BUILDER",
            action="BUILD_LOCAL_SAG2",
            outcome="SUCCESS",
            target=conn_rec["name"],
            connection_id=connection_id,
            detail={
                "tables_learned": len(learned_tables),
                "truncated_tables": truncated_tables,
                "includes_row_data": False,
                "llm_used": llm_used,
                "index_file": sync_res["index_file"],
            },
        )
        return {
            "ok": True,
            "doc": doc,
            "llm_used": llm_used,
            "index_file": sync_res["index_file"],
            "learned_tables": learned_tables,
            "discovered_joins": discovered_joins,
            "optimization_hints": optimization_hints[:8],
            "context_limits": {
                "max_tables": self.MAX_SCHEMA_TABLES,
                "max_cols_per_table": self.MAX_COLS_PER_TABLE,
                "max_llm_prompt_chars": self.MAX_LLM_SCHEMA_PROMPT_CHARS,
                "truncated_tables": truncated_tables,
                "includes_row_data": False,
            },
            "sag2_sync": sync_res,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
        }

    def synthesize_script_from_sag2(
        self,
        query: str,
        connection_id: str,
        sag2_res: Dict[str, Any],
        database: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Synthesize intent-aware, schema-grounded SQL scripts from retrieved knowledge & active database."""
        scripts: List[Dict[str, Any]] = []
        chunks = sag2_res.get("evidence_chunks") or []
        conn_rec = self.system_db.get_connection(connection_id, include_password=True)
        if not conn_rec or not chunks:
            return scripts

        # 1. Extract any verified SQL code blocks directly from retrieved docs/profiles/approved_sql
        for ch in chunks:
            for m in re.findall(r"```sql\s*([\s\S]*?)```", ch.get("content", ""), flags=re.IGNORECASE):
                sql_txt = m.strip()
                if sql_txt and not any(s["script"] == sql_txt for s in scripts):
                    is_write = bool(re.match(r"^\s*(UPDATE|DELETE|INSERT|ALTER|DROP|TRUNCATE)\b", sql_txt, flags=re.IGNORECASE))
                    scripts.append(
                        {
                            "title": f"知识库命中模板：{ch['title']}",
                            "script": sql_txt,
                            "source": "sag2_evidence",
                            "is_write": is_write,
                            "explanation": f"从本地知识库证据 `{ch['title']}` (Hop {ch['hop']}) 直接匹配提取。",
                        }
                    )
                if len(scripts) >= 2:
                    break

        # 2. Score candidate tables in the active database against the user's intent
        schema_tables = [c["source_ref"] for c in chunks if c.get("source_type") == "schema" and c.get("source_ref")]
        eff_conn = dict(conn_rec)
        if database:
            eff_conn["database_name"] = database
        connector = get_connector(eff_conn)
        tmap, cmap = self.system_db.get_permissions(connection_id)
        db_type = (conn_rec.get("db_type") or "sqlite").lower()

        # Pull bulk metadata for the active database (fast single query on Postgres/MySQL)
        bulk_meta: Dict[str, List[Dict[str, Any]]] = {}
        try:
            for t in connector.get_bulk_autocomplete_meta():
                tname = t.get("name")
                if tname:
                    bulk_meta[tname.lower()] = t.get("columns", [])
        except Exception:
            pass

        candidate_names: List[str] = []
        seen_names: set = set()
        for tn in schema_tables:
            low = tn.lower()
            if low not in seen_names:
                seen_names.add(low)
                candidate_names.append(tn)
        for tn_low in list(bulk_meta.keys())[:25]:
            if tn_low not in seen_names:
                seen_names.add(tn_low)
                candidate_names.append(tn_low)

        if not candidate_names:
            return scripts[:3]

        is_monthly = any(k in query for k in ("按月", "每月", "月份", "月度", "monthly", "month"))
        is_daily = any(k in query for k in ("按天", "每天", "按日", "每日", "daily"))
        is_yearly = any(k in query for k in ("按年", "每年", "年度", "yearly"))
        wants_time_bucket = is_monthly or is_daily or is_yearly
        is_agg = wants_time_bucket or any(
            k in query for k in ("统计", "汇总", "总数", "数量", "平均", "求和", "分组", "余额", "总额", "金额", "count", "sum", "group")
        )
        is_update = any(k in query for k in ("修改", "更新", "改成", "改为", "设置", "update"))
        is_delete = any(k in query for k in ("删除", "清理", "移除", "delete"))

        semantic_hints: List[Tuple[Tuple[str, ...], Tuple[str, ...]]] = [
            (("余额", "结余", "balance"), ("balance", "bal", "ending_balance", "closing_balance", "remain", "amount", "debit", "credit")),
            (("金额", "总额", "收入", "支出", "借方", "贷方", "费用"), ("amount", "amt", "debit", "credit", "total", "money", "price", "fee", "balance")),
            (("凭证", "分录", "流水", "账单", "明细", "交易"), ("journal", "entry", "voucher", "ledger", "trans", "trade", "bill", "flow", "detail")),
            (("科目", "账户", "账号"), ("subject", "account", "acct", "wallet")),
            (("订单",), ("order",)),
            (("用户", "客户", "会员"), ("user", "customer", "member", "client")),
            (("组织", "公司", "机构", "部门"), ("org", "organization", "company", "dept")),
        ]
        target_keywords: List[str] = []
        for zh_keys, en_keys in semantic_hints:
            if any(zk in query.lower() for zk in zh_keys):
                target_keywords.extend(en_keys)

        date_col_hints = ("period", "month", "year_month", "acct_month", "biz_date", "entry_date", "voucher_date", "trans_date", "posting_date", "trade_date", "date", "created_at", "updated_at", "time")
        date_type_hints = ("DATE", "TIME", "TIMESTAMP")

        def _score_table(tn: str, cols: List[Dict[str, Any]]) -> Tuple[int, Optional[str], Optional[str], bool]:
            score = 0
            tn_low = tn.lower()
            if tn_low in {s.lower() for s in schema_tables}:
                score += 2
            for kw in target_keywords:
                if kw in tn_low:
                    score += 5

            best_date_col: Optional[str] = None
            best_date_is_period = False
            best_date_score = 0
            best_metric_col: Optional[str] = None
            best_metric_score = 0

            for c in cols:
                cn = c["name"]
                cn_low = cn.lower()
                if cmap.get(tn_low, {}).get(cn_low, {}).get("policy", "PLAIN") == "BLOCK":
                    continue
                dt = (c.get("data_type") or "").upper()

                m_score = 0
                for kw in target_keywords:
                    if kw == cn_low:
                        m_score += 10
                    elif kw in cn_low:
                        m_score += 6
                if any(t in dt for t in ("REAL", "FLOAT", "DEC", "NUM", "DOUBLE", "MONEY")):
                    m_score += 4
                elif "INT" in dt and not cn_low.endswith("id") and not c.get("primary_key"):
                    m_score += 1
                if cn_low.endswith("_id") or cn_low == "id" or c.get("primary_key"):
                    m_score = 0
                if m_score > best_metric_score:
                    best_metric_score = m_score
                    best_metric_col = cn

                d_score = 0
                is_period_str = False
                is_audit_ts = any(
                    k in cn_low
                    for k in ("created_date", "created_at", "create_time", "modified_date", "updated_at", "update_time", "gmt_create", "gmt_modified", "last_message_at")
                )
                if any(k in cn_low for k in ("year_period", "acct_period", "fiscal_period", "year_month", "acct_month", "bill_month", "stat_month", "period", "month")):
                    d_score = 20
                    if not any(t in dt for t in date_type_hints):
                        is_period_str = True
                elif is_audit_ts:
                    # Audit timestamps are strictly last resort (never beat business period/date columns!)
                    d_score = 3
                elif any(k in cn_low for k in ("biz_date", "entry_date", "voucher_date", "trans_date", "trade_date", "posting_date", "order_date", "pay_date", "bill_date", "statement_date")):
                    d_score = 13
                elif any(t in dt for t in date_type_hints):
                    d_score = 8
                elif any(k in cn_low for k in date_col_hints):
                    d_score = 5
                if d_score > best_date_score:
                    best_date_score = d_score
                    best_date_col = cn
                    best_date_is_period = is_period_str

            score += best_metric_score
            if wants_time_bucket and best_date_col:
                score += best_date_score + 5
            if is_agg and best_metric_col:
                score += 4
            return score, best_date_col, best_metric_col, best_date_is_period

        best_choice: Optional[Tuple[int, str, List[Dict[str, Any]], Optional[str], Optional[str], bool]] = None
        for tn in candidate_names[:20]:
            cols = bulk_meta.get(tn.lower())
            if not cols:
                try:
                    cols = connector.get_object_schema(tn).get("columns", [])
                except Exception:
                    cols = []
            sc_val, d_col, m_col, is_per = _score_table(tn, cols)
            if best_choice is None or sc_val > best_choice[0]:
                best_choice = (sc_val, tn, cols, d_col, m_col, is_per)

        if not best_choice:
            return scripts[:3]

        _, primary_tbl, primary_cols, date_col, metric_col, date_is_period = best_choice
        visible_cols = [
            c["name"]
            for c in primary_cols
            if cmap.get(primary_tbl.lower(), {}).get(c["name"].lower(), {}).get("policy", "PLAIN") != "BLOCK"
        ]
        col_expr = ", ".join(visible_cols[:8]) if visible_cols else "*"

        def _time_bucket_expr(col_name: str, is_period_str: bool) -> Tuple[str, str]:
            if is_period_str:
                return f"t1.{col_name}", "stat_period"
            if is_daily:
                alias = "stat_date"
                if db_type in ("postgres", "oracle"):
                    return f"TO_CHAR(t1.{col_name}, 'YYYY-MM-DD')", alias
                if db_type == "mysql":
                    return f"DATE_FORMAT(t1.{col_name}, '%Y-%m-%d')", alias
                if db_type == "mssql":
                    return f"FORMAT(t1.{col_name}, 'yyyy-MM-dd')", alias
                return f"strftime('%Y-%m-%d', t1.{col_name})", alias
            if is_yearly:
                alias = "stat_year"
                if db_type in ("postgres", "oracle"):
                    return f"TO_CHAR(t1.{col_name}, 'YYYY')", alias
                if db_type == "mysql":
                    return f"DATE_FORMAT(t1.{col_name}, '%Y')", alias
                if db_type == "mssql":
                    return f"FORMAT(t1.{col_name}, 'yyyy')", alias
                return f"strftime('%Y', t1.{col_name})", alias
            alias = "stat_month"
            if db_type in ("postgres", "oracle"):
                return f"TO_CHAR(t1.{col_name}, 'YYYY-MM')", alias
            if db_type == "mysql":
                return f"DATE_FORMAT(t1.{col_name}, '%Y-%m')", alias
            if db_type == "mssql":
                return f"FORMAT(t1.{col_name}, 'yyyy-MM')", alias
            return f"strftime('%Y-%m', t1.{col_name})", alias

        if is_update:
            pk = next((c["name"] for c in primary_cols if c.get("primary_key")), visible_cols[0] if visible_cols else "id")
            set_col = metric_col or next((c for c in visible_cols if c != pk), pk)
            sql_gen = f"UPDATE {primary_tbl}\nSET {set_col} = <新值>\nWHERE {pk} = <目标主键>;"
            scripts.append(
                {
                    "title": f"更新脚本草稿 (`{primary_tbl}`)",
                    "script": sql_gen,
                    "source": "sag2_synthesized",
                    "is_write": True,
                    "explanation": f"基于 `{primary_tbl}` 表结构与主键 `{pk}` 自动生成，请填入目标条件后提交人工审核。",
                }
            )
        elif is_delete:
            pk = next((c["name"] for c in primary_cols if c.get("primary_key")), visible_cols[0] if visible_cols else "id")
            sql_gen = f"DELETE FROM {primary_tbl}\nWHERE {pk} = <目标主键>;"
            scripts.append(
                {
                    "title": f"删除脚本草稿 (`{primary_tbl}`)",
                    "script": sql_gen,
                    "source": "sag2_synthesized",
                    "is_write": True,
                    "explanation": f"基于 `{primary_tbl}` 主键 `{pk}` 生成，必须带 WHERE 条件并提交审核。",
                }
            )
        elif wants_time_bucket and date_col:
            bucket_expr, bucket_alias = _time_bucket_expr(date_col, date_is_period)
            metric_select = (
                f",\n  ROUND(SUM(COALESCE(t1.{metric_col}, 0)), 2) AS total_{metric_col}"
                if metric_col
                else ""
            )
            sql_gen = (
                f"SELECT\n"
                f"  {bucket_expr} AS {bucket_alias},\n"
                f"  COUNT(*) AS record_count{metric_select}\n"
                f"FROM {primary_tbl} t1\n"
                f"WHERE t1.{date_col} IS NOT NULL\n"
                f"GROUP BY {bucket_expr}\n"
                f"ORDER BY {bucket_alias} ASC;"
            )
            scripts.append(
                {
                    "title": f"按时间维度统计脚本 (`{primary_tbl}`)",
                    "script": sql_gen,
                    "source": "sag2_synthesized",
                    "is_write": False,
                    "explanation": f"已根据需求自动匹配表 `{primary_tbl}` 的时间列 `{date_col}`"
                    + (f" 与数值列 `{metric_col}`" if metric_col else "")
                    + " 生成分组聚合 SQL。",
                }
            )
        elif is_agg and visible_cols:
            grp = next((c for c in visible_cols if any(k in c.lower() for k in ("status", "region", "type", "category", "grade", "subject", "account"))), visible_cols[0])
            agg_expr = "COUNT(*) AS cnt" + (f", ROUND(SUM(COALESCE(t1.{metric_col}, 0)), 2) AS total_{metric_col}" if metric_col else "")
            sql_gen = f"SELECT t1.{grp}, {agg_expr}\nFROM {primary_tbl} t1\nGROUP BY t1.{grp}\nORDER BY cnt DESC\nLIMIT 50;"
            scripts.append(
                {
                    "title": f"分组统计脚本 (`{primary_tbl}`)",
                    "script": sql_gen,
                    "source": "sag2_synthesized",
                    "is_write": False,
                    "explanation": f"结合检索到的表 `{primary_tbl}` 字段自动生成的分组聚合脚本。",
                }
            )
        else:
            sql_gen = f"SELECT {col_expr}\nFROM {primary_tbl}\nLIMIT 100;"
            scripts.append(
                {
                    "title": f"参考查询脚本 (`{primary_tbl}`)",
                    "script": sql_gen,
                    "source": "sag2_synthesized",
                    "is_write": False,
                    "explanation": f"结合表 `{primary_tbl}` 结构自动生成的安全只读查询脚本。",
                }
            )
        return scripts[:3]
