"""Local SQLite metadata, policy, review workflow, snapshot & audit store."""

import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_default_data_dir() -> Path:
    env_dir = os.getenv("SQL_TOOLS_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return Path(__file__).resolve().parents[2] / "data"


DEFAULT_DATA_DIR = get_default_data_dir()


class SystemDB:
    """Thread-safe SQLite store for sql-tools governance state."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_DATA_DIR / "system.db"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS connections (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        db_type TEXT NOT NULL,
                        env_tag TEXT NOT NULL DEFAULT 'DEV',
                        host TEXT,
                        port INTEGER,
                        database_name TEXT NOT NULL DEFAULT '',
                        username TEXT DEFAULT '',
                        password TEXT DEFAULT '',
                        file_path TEXT,
                        uri TEXT,
                        options_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS table_permissions (
                        connection_id TEXT NOT NULL,
                        object_name TEXT NOT NULL,
                        access_level TEXT NOT NULL DEFAULT 'NONE',
                        updated_at TEXT NOT NULL,
                        PRIMARY KEY (connection_id, object_name),
                        FOREIGN KEY (connection_id) REFERENCES connections(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS column_policies (
                        connection_id TEXT NOT NULL,
                        object_name TEXT NOT NULL,
                        column_name TEXT NOT NULL,
                        policy TEXT NOT NULL DEFAULT 'PLAIN',
                        mask_type TEXT NOT NULL DEFAULT 'PARTIAL',
                        reason TEXT DEFAULT '',
                        updated_at TEXT NOT NULL,
                        PRIMARY KEY (connection_id, object_name, column_name),
                        FOREIGN KEY (connection_id) REFERENCES connections(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS virtual_relations (
                        id TEXT PRIMARY KEY,
                        connection_id TEXT NOT NULL,
                        source_table TEXT NOT NULL,
                        source_column TEXT NOT NULL,
                        target_table TEXT NOT NULL,
                        target_column TEXT NOT NULL,
                        relation_type TEXT NOT NULL DEFAULT 'N:1',
                        description TEXT DEFAULT '',
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (connection_id) REFERENCES connections(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS knowledge_docs (
                        id TEXT PRIMARY KEY,
                        connection_id TEXT,
                        title TEXT NOT NULL,
                        doc_type TEXT NOT NULL DEFAULT 'business_rule',
                        content TEXT NOT NULL,
                        tags_json TEXT NOT NULL DEFAULT '[]',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS mutation_proposals (
                        id TEXT PRIMARY KEY,
                        connection_id TEXT NOT NULL,
                        title TEXT NOT NULL,
                        business_intent TEXT DEFAULT '',
                        source TEXT NOT NULL DEFAULT 'AI_AGENT',
                        operation_category TEXT NOT NULL,
                        operation_subtype TEXT NOT NULL,
                        target_objects_json TEXT NOT NULL DEFAULT '[]',
                        statement TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'PENDING_REVIEW',
                        risk_level TEXT NOT NULL,
                        risk_reasons_json TEXT NOT NULL DEFAULT '[]',
                        expected_affected_count INTEGER,
                        table_total_count INTEGER,
                        affected_pct REAL,
                        explain_summary_json TEXT NOT NULL DEFAULT '{}',
                        diff_rows_json TEXT NOT NULL DEFAULT '[]',
                        snapshot_rows_json TEXT NOT NULL DEFAULT '[]',
                        rollback_sql TEXT DEFAULT '',
                        impact_explanation TEXT NOT NULL DEFAULT '',
                        sag2_evidence_refs_json TEXT NOT NULL DEFAULT '[]',
                        confirm_token_required TEXT,
                        actual_affected_count INTEGER,
                        post_verify_note TEXT DEFAULT '',
                        reviewer TEXT DEFAULT '',
                        reviewer_comment TEXT DEFAULT '',
                        error_message TEXT DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        executed_at TEXT,
                        rolled_back_at TEXT,
                        FOREIGN KEY (connection_id) REFERENCES connections(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS audit_logs (
                        id TEXT PRIMARY KEY,
                        connection_id TEXT,
                        actor TEXT NOT NULL,
                        action TEXT NOT NULL,
                        target TEXT DEFAULT '',
                        outcome TEXT NOT NULL,
                        detail_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS llm_settings (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        provider TEXT NOT NULL DEFAULT 'openai_compatible',
                        base_url TEXT NOT NULL DEFAULT 'https://api.openai.com/v1',
                        model TEXT NOT NULL DEFAULT 'gpt-4o-mini',
                        api_key TEXT DEFAULT '',
                        decision_model TEXT DEFAULT '',
                        temperature REAL NOT NULL DEFAULT 0.1,
                        enabled INTEGER NOT NULL DEFAULT 0,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS llm_profiles (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        provider_type TEXT NOT NULL DEFAULT 'custom',
                        api_format TEXT NOT NULL DEFAULT 'openai',
                        base_url TEXT NOT NULL,
                        model TEXT NOT NULL,
                        decision_model TEXT DEFAULT '',
                        api_key TEXT DEFAULT '',
                        temperature REAL NOT NULL DEFAULT 0.1,
                        custom_headers_json TEXT NOT NULL DEFAULT '{}',
                        is_active INTEGER NOT NULL DEFAULT 0,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS sync_settings (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        enabled INTEGER NOT NULL DEFAULT 0,
                        sync_dir TEXT NOT NULL DEFAULT '',
                        include_passwords INTEGER NOT NULL DEFAULT 0,
                        include_llm_keys INTEGER NOT NULL DEFAULT 0,
                        include_llm_profiles INTEGER NOT NULL DEFAULT 1,
                        auto_sync_on_start INTEGER NOT NULL DEFAULT 1,
                        auto_sync_on_exit INTEGER NOT NULL DEFAULT 1,
                        encryption_enabled INTEGER NOT NULL DEFAULT 1,
                        passphrase TEXT NOT NULL DEFAULT '',
                        last_sync_at TEXT NOT NULL DEFAULT '',
                        last_sync_status TEXT NOT NULL DEFAULT '',
                        last_sync_message TEXT NOT NULL DEFAULT '',
                        updated_at TEXT NOT NULL
                    );
                    """
                )
                conn.commit()
            finally:
                conn.close()

    # ---------- Connections ----------

    def _row_to_conn(self, row: sqlite3.Row, include_password: bool = False) -> Dict[str, Any]:
        d = {
            "id": row["id"],
            "name": row["name"],
            "db_type": row["db_type"],
            "env_tag": row["env_tag"],
            "host": row["host"],
            "port": row["port"],
            "database_name": row["database_name"],
            "username": row["username"] or "",
            "file_path": row["file_path"],
            "uri": row["uri"],
            "options": json.loads(row["options_json"] or "{}"),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "has_password": bool(row["password"]),
        }
        if include_password:
            d["password"] = row["password"] or ""
        return d

    def upsert_connection(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        now = utc_now_iso()
        conn_id = payload.get("id") or f"conn_{uuid.uuid4().hex[:10]}"
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT password, created_at FROM connections WHERE id = ?", (conn_id,)
                ).fetchone()
                pw = payload.get("password")
                if existing and (pw is None or pw == ""):
                    pw = existing["password"]
                created_at = existing["created_at"] if existing else now
                conn.execute(
                    """
                    INSERT INTO connections
                    (id, name, db_type, env_tag, host, port, database_name, username, password, file_path, uri, options_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name=excluded.name,
                        db_type=excluded.db_type,
                        env_tag=excluded.env_tag,
                        host=excluded.host,
                        port=excluded.port,
                        database_name=excluded.database_name,
                        username=excluded.username,
                        password=excluded.password,
                        file_path=excluded.file_path,
                        uri=excluded.uri,
                        options_json=excluded.options_json,
                        updated_at=excluded.updated_at
                    """,
                    (
                        conn_id,
                        payload["name"],
                        payload["db_type"],
                        payload.get("env_tag", "DEV"),
                        payload.get("host"),
                        payload.get("port"),
                        payload.get("database_name", ""),
                        payload.get("username", ""),
                        pw or "",
                        payload.get("file_path"),
                        payload.get("uri"),
                        json.dumps(payload.get("options") or {}, ensure_ascii=False),
                        created_at,
                        now,
                    ),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM connections WHERE id = ?", (conn_id,)).fetchone()
                return self._row_to_conn(row, include_password=False)
            finally:
                conn.close()

    def list_connections(self) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM connections ORDER BY created_at ASC").fetchall()
                return [self._row_to_conn(r, include_password=False) for r in rows]
            finally:
                conn.close()

    def get_connection(self, conn_id: str, include_password: bool = False) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM connections WHERE id = ?", (conn_id,)).fetchone()
                if not row:
                    return None
                return self._row_to_conn(row, include_password=include_password)
            finally:
                conn.close()

    def rename_connection(self, conn_id: str, new_name: str) -> Optional[Dict[str, Any]]:
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE connections SET name = ?, updated_at = ? WHERE id = ?",
                    (new_name, now, conn_id),
                )
                if cur.rowcount == 0:
                    return None
                conn.commit()
                row = conn.execute("SELECT * FROM connections WHERE id = ?", (conn_id,)).fetchone()
                return self._row_to_conn(row, include_password=False)
            finally:
                conn.close()

    def duplicate_connection(self, conn_id: str, new_name: Optional[str] = None) -> Optional[Dict[str, Any]]:
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                src = conn.execute("SELECT * FROM connections WHERE id = ?", (conn_id,)).fetchone()
                if not src:
                    return None
                existing_names = {
                    r["name"] for r in conn.execute("SELECT name FROM connections").fetchall()
                }
                base_name = (new_name or "").strip()
                if base_name:
                    candidate = base_name
                else:
                    candidate = f"{src['name']} (副本)"
                    if candidate in existing_names:
                        idx = 2
                        while f"{src['name']} (副本 {idx})" in existing_names:
                            idx += 1
                        candidate = f"{src['name']} (副本 {idx})"

                new_id = f"conn_{uuid.uuid4().hex[:10]}"
                conn.execute(
                    """
                    INSERT INTO connections
                    (id, name, db_type, env_tag, host, port, database_name, username, password, file_path, uri, options_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_id,
                        candidate,
                        src["db_type"],
                        src["env_tag"],
                        src["host"],
                        src["port"],
                        src["database_name"],
                        src["username"],
                        src["password"],
                        src["file_path"],
                        src["uri"],
                        src["options_json"],
                        now,
                        now,
                    ),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM connections WHERE id = ?", (new_id,)).fetchone()
                return self._row_to_conn(row, include_password=False)
            finally:
                conn.close()

    def delete_connection(self, conn_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM connections WHERE id = ?", (conn_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # ---------- Permissions ----------

    def get_permissions(self, conn_id: str) -> Tuple[Dict[str, str], Dict[str, Dict[str, Dict[str, str]]]]:
        """Returns (table_permissions_map, column_policies_map)."""
        with self._lock:
            conn = self._connect()
            try:
                trows = conn.execute(
                    "SELECT object_name, access_level FROM table_permissions WHERE connection_id = ?",
                    (conn_id,),
                ).fetchall()
                tmap = {r["object_name"].lower(): r["access_level"] for r in trows}

                crows = conn.execute(
                    "SELECT object_name, column_name, policy, mask_type, reason FROM column_policies WHERE connection_id = ?",
                    (conn_id,),
                ).fetchall()
                cmap: Dict[str, Dict[str, Dict[str, str]]] = {}
                for r in crows:
                    tkey = r["object_name"].lower()
                    ckey = r["column_name"].lower()
                    cmap.setdefault(tkey, {})[ckey] = {
                        "column_name": r["column_name"],
                        "policy": r["policy"],
                        "mask_type": r["mask_type"],
                        "reason": r["reason"] or "",
                    }
                return tmap, cmap
            finally:
                conn.close()

    def set_table_permission(
        self,
        conn_id: str,
        object_name: str,
        access_level: str,
        columns: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO table_permissions (connection_id, object_name, access_level, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(connection_id, object_name) DO UPDATE SET
                        access_level=excluded.access_level,
                        updated_at=excluded.updated_at
                    """,
                    (conn_id, object_name, access_level, now),
                )
                if columns is not None:
                    conn.execute(
                        "DELETE FROM column_policies WHERE connection_id = ? AND lower(object_name) = lower(?)",
                        (conn_id, object_name),
                    )
                    for col in columns:
                        conn.execute(
                            """
                            INSERT INTO column_policies
                            (connection_id, object_name, column_name, policy, mask_type, reason, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                conn_id,
                                object_name,
                                col["column_name"],
                                col.get("policy", "PLAIN"),
                                col.get("mask_type", "PARTIAL"),
                                col.get("reason", ""),
                                now,
                            ),
                        )
                conn.commit()
            finally:
                conn.close()

    # ---------- Virtual Relations ----------

    def list_virtual_relations(self, conn_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM virtual_relations WHERE connection_id = ? ORDER BY created_at ASC",
                    (conn_id,),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def add_virtual_relation(self, conn_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        rel_id = data.get("id") or f"rel_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO virtual_relations
                    (id, connection_id, source_table, source_column, target_table, target_column, relation_type, description, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rel_id,
                        conn_id,
                        data["source_table"],
                        data["source_column"],
                        data["target_table"],
                        data["target_column"],
                        data.get("relation_type", "N:1"),
                        data.get("description", ""),
                        now,
                    ),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM virtual_relations WHERE id = ?", (rel_id,)).fetchone()
                return dict(row)
            finally:
                conn.close()

    def delete_virtual_relation(self, rel_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM virtual_relations WHERE id = ?", (rel_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # ---------- Knowledge Docs ----------

    def list_knowledge_docs(self, conn_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if conn_id:
                    rows = conn.execute(
                        "SELECT * FROM knowledge_docs WHERE connection_id = ? OR connection_id IS NULL ORDER BY updated_at DESC",
                        (conn_id,),
                    ).fetchall()
                else:
                    rows = conn.execute("SELECT * FROM knowledge_docs ORDER BY updated_at DESC").fetchall()
                out = []
                for r in rows:
                    d = dict(r)
                    d["tags"] = json.loads(d.pop("tags_json", "[]") or "[]")
                    out.append(d)
                return out
            finally:
                conn.close()

    def upsert_knowledge_doc(self, data: Dict[str, Any]) -> Dict[str, Any]:
        doc_id = data.get("id") or f"doc_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute("SELECT created_at FROM knowledge_docs WHERE id = ?", (doc_id,)).fetchone()
                created_at = existing["created_at"] if existing else now
                conn.execute(
                    """
                    INSERT INTO knowledge_docs (id, connection_id, title, doc_type, content, tags_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        connection_id=excluded.connection_id,
                        title=excluded.title,
                        doc_type=excluded.doc_type,
                        content=excluded.content,
                        tags_json=excluded.tags_json,
                        updated_at=excluded.updated_at
                    """,
                    (
                        doc_id,
                        data.get("connection_id"),
                        data["title"],
                        data.get("doc_type", "business_rule"),
                        data["content"],
                        json.dumps(data.get("tags") or [], ensure_ascii=False),
                        created_at,
                        now,
                    ),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM knowledge_docs WHERE id = ?", (doc_id,)).fetchone()
                d = dict(row)
                d["tags"] = json.loads(d.pop("tags_json", "[]") or "[]")
                return d
            finally:
                conn.close()

    def delete_knowledge_doc(self, doc_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM knowledge_docs WHERE id = ?", (doc_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # ---------- Mutation Proposals ----------

    def _row_to_proposal(self, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "connection_id": row["connection_id"],
            "title": row["title"],
            "business_intent": row["business_intent"],
            "source": row["source"],
            "operation_category": row["operation_category"],
            "operation_subtype": row["operation_subtype"],
            "target_objects": json.loads(row["target_objects_json"] or "[]"),
            "statement": row["statement"],
            "status": row["status"],
            "risk_level": row["risk_level"],
            "risk_reasons": json.loads(row["risk_reasons_json"] or "[]"),
            "expected_affected_count": row["expected_affected_count"],
            "table_total_count": row["table_total_count"],
            "affected_pct": row["affected_pct"],
            "explain_summary": json.loads(row["explain_summary_json"] or "{}"),
            "diff_rows": json.loads(row["diff_rows_json"] or "[]"),
            "snapshot_row_count": len(json.loads(row["snapshot_rows_json"] or "[]")),
            "rollback_sql": row["rollback_sql"] or "",
            "impact_explanation": row["impact_explanation"] or "",
            "sag2_evidence_refs": json.loads(row["sag2_evidence_refs_json"] or "[]"),
            "confirm_token_required": row["confirm_token_required"],
            "actual_affected_count": row["actual_affected_count"],
            "post_verify_note": row["post_verify_note"] or "",
            "reviewer": row["reviewer"] or "",
            "reviewer_comment": row["reviewer_comment"] or "",
            "error_message": row["error_message"] or "",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "executed_at": row["executed_at"],
            "rolled_back_at": row["rolled_back_at"],
        }

    def create_proposal(self, data: Dict[str, Any]) -> Dict[str, Any]:
        prop_id = data.get("id") or f"prop_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO mutation_proposals (
                        id, connection_id, title, business_intent, source,
                        operation_category, operation_subtype, target_objects_json,
                        statement, status, risk_level, risk_reasons_json,
                        expected_affected_count, table_total_count, affected_pct,
                        explain_summary_json, diff_rows_json, snapshot_rows_json,
                        rollback_sql, impact_explanation, sag2_evidence_refs_json,
                        confirm_token_required, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        prop_id,
                        data["connection_id"],
                        data["title"],
                        data.get("business_intent", ""),
                        data.get("source", "AI_AGENT"),
                        data["operation_category"],
                        data["operation_subtype"],
                        json.dumps(data.get("target_objects") or [], ensure_ascii=False),
                        data["statement"],
                        data.get("status", "PENDING_REVIEW"),
                        data["risk_level"],
                        json.dumps(data.get("risk_reasons") or [], ensure_ascii=False),
                        data.get("expected_affected_count"),
                        data.get("table_total_count"),
                        data.get("affected_pct"),
                        json.dumps(data.get("explain_summary") or {}, ensure_ascii=False),
                        json.dumps(data.get("diff_rows") or [], ensure_ascii=False, default=str),
                        json.dumps(data.get("snapshot_rows") or [], ensure_ascii=False, default=str),
                        data.get("rollback_sql", ""),
                        data.get("impact_explanation", ""),
                        json.dumps(data.get("sag2_evidence_refs") or [], ensure_ascii=False),
                        data.get("confirm_token_required"),
                        now,
                        now,
                    ),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM mutation_proposals WHERE id = ?", (prop_id,)).fetchone()
                return self._row_to_proposal(row)
            finally:
                conn.close()

    def get_proposal(self, prop_id: str, include_snapshot: bool = False) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM mutation_proposals WHERE id = ?", (prop_id,)).fetchone()
                if not row:
                    return None
                res = self._row_to_proposal(row)
                if include_snapshot:
                    res["snapshot_rows"] = json.loads(row["snapshot_rows_json"] or "[]")
                return res
            finally:
                conn.close()

    def list_proposals(self, conn_id: Optional[str] = None, status: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                clauses = []
                params: List[Any] = []
                if conn_id:
                    clauses.append("connection_id = ?")
                    params.append(conn_id)
                if status:
                    clauses.append("status = ?")
                    params.append(status)
                where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
                rows = conn.execute(
                    f"SELECT * FROM mutation_proposals {where} ORDER BY created_at DESC",
                    params,
                ).fetchall()
                return [self._row_to_proposal(r) for r in rows]
            finally:
                conn.close()

    def update_proposal_fields(self, prop_id: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        allowed = {
            "status",
            "actual_affected_count",
            "post_verify_note",
            "reviewer",
            "reviewer_comment",
            "error_message",
            "executed_at",
            "rolled_back_at",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        updates["updated_at"] = utc_now_iso()
        set_sql = ", ".join(f"{k} = ?" for k in updates.keys())
        params = list(updates.values()) + [prop_id]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(f"UPDATE mutation_proposals SET {set_sql} WHERE id = ?", params)
                conn.commit()
                row = conn.execute("SELECT * FROM mutation_proposals WHERE id = ?", (prop_id,)).fetchone()
                return self._row_to_proposal(row) if row else None
            finally:
                conn.close()

    # ---------- Audit Logs ----------

    def append_audit_log(
        self,
        actor: str,
        action: str,
        outcome: str,
        target: str = "",
        connection_id: Optional[str] = None,
        detail: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        log_id = f"aud_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO audit_logs (id, connection_id, actor, action, target, outcome, detail_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        log_id,
                        connection_id,
                        actor,
                        action,
                        target,
                        outcome,
                        json.dumps(detail or {}, ensure_ascii=False, default=str),
                        now,
                    ),
                )
                conn.commit()
                return {
                    "id": log_id,
                    "connection_id": connection_id,
                    "actor": actor,
                    "action": action,
                    "target": target,
                    "outcome": outcome,
                    "detail": detail or {},
                    "created_at": now,
                }
            finally:
                conn.close()

    def list_audit_logs(self, conn_id: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if conn_id:
                    rows = conn.execute(
                        "SELECT * FROM audit_logs WHERE connection_id = ? ORDER BY created_at DESC LIMIT ?",
                        (conn_id, limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT ?", (limit,)
                    ).fetchall()
                out = []
                for r in rows:
                    d = dict(r)
                    d["detail"] = json.loads(d.pop("detail_json", "{}") or "{}")
                    out.append(d)
                return out
            finally:
                conn.close()

    # ---------- LLM Settings & Multi-Provider Profiles ----------

    def list_llm_profiles(self, include_key: bool = False) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM llm_profiles ORDER BY is_active DESC, updated_at DESC").fetchall()
                out: List[Dict[str, Any]] = []
                for r in rows:
                    item: Dict[str, Any] = {
                        "id": r["id"],
                        "name": r["name"],
                        "provider_type": r["provider_type"],
                        "api_format": r["api_format"],
                        "base_url": r["base_url"],
                        "model": r["model"],
                        "decision_model": r["decision_model"] or "",
                        "temperature": float(r["temperature"]),
                        "custom_headers": json.loads(r["custom_headers_json"] or "{}"),
                        "is_active": bool(r["is_active"]),
                        "has_api_key": bool(r["api_key"]),
                    }
                    if include_key:
                        item["api_key"] = r["api_key"] or ""
                    out.append(item)
                return out
            finally:
                conn.close()

    def upsert_llm_profile(self, data: Dict[str, Any]) -> Dict[str, Any]:
        now = utc_now_iso()
        pid = data.get("id") or f"llm_{uuid.uuid4().hex[:8]}"
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute("SELECT api_key FROM llm_profiles WHERE id = ?", (pid,)).fetchone()
                api_key = data.get("api_key")
                if existing and (api_key is None or api_key == ""):
                    api_key = existing["api_key"]
                is_active = 1 if data.get("is_active") else 0
                if is_active:
                    conn.execute("UPDATE llm_profiles SET is_active = 0")
                conn.execute(
                    """
                    INSERT INTO llm_profiles
                    (id, name, provider_type, api_format, base_url, model, decision_model, api_key, temperature, custom_headers_json, is_active, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name=excluded.name,
                        provider_type=excluded.provider_type,
                        api_format=excluded.api_format,
                        base_url=excluded.base_url,
                        model=excluded.model,
                        decision_model=excluded.decision_model,
                        api_key=excluded.api_key,
                        temperature=excluded.temperature,
                        custom_headers_json=excluded.custom_headers_json,
                        is_active=excluded.is_active,
                        updated_at=excluded.updated_at
                    """,
                    (
                        pid,
                        data["name"],
                        data.get("provider_type", "custom"),
                        data.get("api_format", "openai"),
                        data["base_url"],
                        data["model"],
                        data.get("decision_model") or "",
                        api_key or "",
                        float(data.get("temperature", 0.1)),
                        json.dumps(data.get("custom_headers") or {}, ensure_ascii=False),
                        is_active,
                        now,
                    ),
                )
                if is_active:
                    conn.execute(
                        """
                        INSERT INTO llm_settings (id, provider, base_url, model, api_key, decision_model, temperature, enabled, updated_at)
                        VALUES (1, ?, ?, ?, ?, ?, ?, 1, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            provider=excluded.provider,
                            base_url=excluded.base_url,
                            model=excluded.model,
                            api_key=excluded.api_key,
                            decision_model=excluded.decision_model,
                            temperature=excluded.temperature,
                            enabled=1,
                            updated_at=excluded.updated_at
                        """,
                        (
                            data.get("provider_type", "custom"),
                            data["base_url"],
                            data["model"],
                            api_key or "",
                            data.get("decision_model") or "",
                            float(data.get("temperature", 0.1)),
                            now,
                        ),
                    )
                conn.commit()
            finally:
                conn.close()
        return next(p for p in self.list_llm_profiles(include_key=False) if p["id"] == pid)

    def delete_llm_profile(self, pid: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM llm_profiles WHERE id = ?", (pid,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def activate_llm_profile(self, pid: str) -> Optional[Dict[str, Any]]:
        profiles = self.list_llm_profiles(include_key=True)
        target = next((p for p in profiles if p["id"] == pid), None)
        if not target:
            return None
        target["is_active"] = True
        self.upsert_llm_profile(target)
        return self.get_llm_settings(include_key=False)

    def get_llm_settings(self, include_key: bool = False) -> Dict[str, Any]:
        profiles = self.list_llm_profiles(include_key=include_key)
        active_prof = next((p for p in profiles if p["is_active"]), None)
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM llm_settings WHERE id = 1").fetchone()
                env_key = os.getenv("OPENAI_API_KEY", "")
                if not row:
                    base: Dict[str, Any] = {
                        "provider": active_prof["provider_type"] if active_prof else "openai_compatible",
                        "api_format": active_prof["api_format"] if active_prof else "openai",
                        "base_url": active_prof["base_url"] if active_prof else os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"),
                        "model": active_prof["model"] if active_prof else os.getenv("SQL_TOOLS_MODEL", "gpt-4o-mini"),
                        "decision_model": active_prof["decision_model"] if active_prof else "",
                        "temperature": active_prof["temperature"] if active_prof else 0.1,
                        "custom_headers": active_prof["custom_headers"] if active_prof else {},
                        "enabled": bool(active_prof or env_key),
                        "has_api_key": bool((active_prof and active_prof.get("has_api_key")) or env_key),
                        "active_profile_id": active_prof["id"] if active_prof else None,
                        "profiles": self.list_llm_profiles(include_key=False),
                    }
                    if include_key:
                        base["api_key"] = (active_prof.get("api_key") if active_prof else "") or env_key
                    return base
                key = (active_prof.get("api_key") if active_prof else "") or row["api_key"] or env_key
                res: Dict[str, Any] = {
                    "provider": active_prof["provider_type"] if active_prof else row["provider"],
                    "api_format": active_prof["api_format"] if active_prof else "openai",
                    "base_url": active_prof["base_url"] if active_prof else row["base_url"],
                    "model": active_prof["model"] if active_prof else row["model"],
                    "decision_model": (active_prof["decision_model"] if active_prof else row["decision_model"]) or "",
                    "temperature": float(active_prof["temperature"] if active_prof else row["temperature"]),
                    "custom_headers": active_prof["custom_headers"] if active_prof else {},
                    "enabled": bool(row["enabled"]),
                    "has_api_key": bool(key),
                    "active_profile_id": active_prof["id"] if active_prof else None,
                    "profiles": self.list_llm_profiles(include_key=False),
                }
                if include_key:
                    res["api_key"] = key
                return res
            finally:
                conn.close()

    def save_llm_settings(self, data: Dict[str, Any]) -> Dict[str, Any]:
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute("SELECT api_key FROM llm_settings WHERE id = 1").fetchone()
                api_key = data.get("api_key")
                if existing and api_key is None:
                    api_key = existing["api_key"]
                conn.execute(
                    """
                    INSERT INTO llm_settings (id, provider, base_url, model, api_key, decision_model, temperature, enabled, updated_at)
                    VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        provider=excluded.provider,
                        base_url=excluded.base_url,
                        model=excluded.model,
                        api_key=excluded.api_key,
                        decision_model=excluded.decision_model,
                        temperature=excluded.temperature,
                        enabled=excluded.enabled,
                        updated_at=excluded.updated_at
                    """,
                    (
                        data.get("provider", "openai_compatible"),
                        data.get("base_url", "https://api.openai.com/v1"),
                        data.get("model", "gpt-4o-mini"),
                        api_key or "",
                        data.get("decision_model") or "",
                        float(data.get("temperature", 0.1)),
                        1 if data.get("enabled") else 0,
                        now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_llm_settings(include_key=False)

    # ---------- Sync Settings & Snapshot Export / Merge ----------

    def get_sync_settings(self, include_passphrase: bool = False) -> Dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM sync_settings WHERE id = 1").fetchone()
                if not row:
                    res: Dict[str, Any] = {
                        "enabled": False,
                        "sync_dir": "",
                        "include_passwords": False,
                        "include_llm_keys": False,
                        "include_llm_profiles": True,
                        "auto_sync_on_start": True,
                        "auto_sync_on_exit": True,
                        "encryption_enabled": True,
                        "has_passphrase": False,
                        "last_sync_at": "",
                        "last_sync_status": "",
                        "last_sync_message": "",
                        "updated_at": "",
                    }
                    if include_passphrase:
                        res["passphrase"] = ""
                    return res
                res = {
                    "enabled": bool(row["enabled"]),
                    "sync_dir": row["sync_dir"] or "",
                    "include_passwords": bool(row["include_passwords"]),
                    "include_llm_keys": bool(row["include_llm_keys"]),
                    "include_llm_profiles": bool(row["include_llm_profiles"]),
                    "auto_sync_on_start": bool(row["auto_sync_on_start"]),
                    "auto_sync_on_exit": bool(row["auto_sync_on_exit"]),
                    "encryption_enabled": bool(row["encryption_enabled"]),
                    "has_passphrase": bool(row["passphrase"]),
                    "last_sync_at": row["last_sync_at"] or "",
                    "last_sync_status": row["last_sync_status"] or "",
                    "last_sync_message": row["last_sync_message"] or "",
                    "updated_at": row["updated_at"] or "",
                }
                if include_passphrase:
                    res["passphrase"] = row["passphrase"] or ""
                return res
            finally:
                conn.close()

    def save_sync_settings(self, data: Dict[str, Any]) -> Dict[str, Any]:
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute("SELECT * FROM sync_settings WHERE id = 1").fetchone()
                passphrase = data.get("passphrase")
                if passphrase is None:
                    passphrase = existing["passphrase"] if existing else ""
                last_sync_at = existing["last_sync_at"] if existing else ""
                last_sync_status = existing["last_sync_status"] if existing else ""
                last_sync_message = existing["last_sync_message"] if existing else ""
                conn.execute(
                    """
                    INSERT INTO sync_settings (
                        id, enabled, sync_dir, include_passwords, include_llm_keys,
                        include_llm_profiles, auto_sync_on_start, auto_sync_on_exit,
                        encryption_enabled, passphrase, last_sync_at, last_sync_status,
                        last_sync_message, updated_at
                    )
                    VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        enabled=excluded.enabled,
                        sync_dir=excluded.sync_dir,
                        include_passwords=excluded.include_passwords,
                        include_llm_keys=excluded.include_llm_keys,
                        include_llm_profiles=excluded.include_llm_profiles,
                        auto_sync_on_start=excluded.auto_sync_on_start,
                        auto_sync_on_exit=excluded.auto_sync_on_exit,
                        encryption_enabled=excluded.encryption_enabled,
                        passphrase=excluded.passphrase,
                        updated_at=excluded.updated_at
                    """,
                    (
                        1 if data.get("enabled") else 0,
                        (data.get("sync_dir") or "").strip(),
                        1 if data.get("include_passwords") else 0,
                        1 if data.get("include_llm_keys") else 0,
                        1 if data.get("include_llm_profiles", True) else 0,
                        1 if data.get("auto_sync_on_start", True) else 0,
                        1 if data.get("auto_sync_on_exit", True) else 0,
                        1 if data.get("encryption_enabled", True) else 0,
                        passphrase or "",
                        last_sync_at,
                        last_sync_status,
                        last_sync_message,
                        now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_sync_settings(include_passphrase=False)

    def record_sync_result(self, status: str, message: str) -> None:
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute("SELECT id FROM sync_settings WHERE id = 1").fetchone()
                if existing:
                    conn.execute(
                        "UPDATE sync_settings SET last_sync_at = ?, last_sync_status = ?, last_sync_message = ?, updated_at = ? WHERE id = 1",
                        (now, status, message, now),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO sync_settings (id, last_sync_at, last_sync_status, last_sync_message, updated_at)
                        VALUES (1, ?, ?, ?, ?)
                        """,
                        (now, status, message, now),
                    )
                conn.commit()
            finally:
                conn.close()

    def export_sync_payload(
        self,
        include_passwords: bool = False,
        include_llm_profiles: bool = True,
        include_llm_keys: bool = False,
    ) -> Dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                conn_rows = conn.execute("SELECT * FROM connections ORDER BY created_at ASC").fetchall()
                connections = [self._row_to_conn(r, include_password=include_passwords) for r in conn_rows]
                if not include_passwords:
                    for c in connections:
                        c.pop("password", None)

                tp_rows = conn.execute("SELECT * FROM table_permissions").fetchall()
                table_permissions = [dict(r) for r in tp_rows]

                cp_rows = conn.execute("SELECT * FROM column_policies").fetchall()
                column_policies = [dict(r) for r in cp_rows]

                rel_rows = conn.execute("SELECT * FROM virtual_relations").fetchall()
                virtual_relations = [dict(r) for r in rel_rows]

                doc_rows = conn.execute("SELECT * FROM knowledge_docs ORDER BY created_at ASC").fetchall()
                knowledge_docs = [
                    {
                        "id": r["id"],
                        "connection_id": r["connection_id"],
                        "title": r["title"],
                        "doc_type": r["doc_type"],
                        "content": r["content"],
                        "tags": json.loads(r["tags_json"] or "[]"),
                        "created_at": r["created_at"],
                        "updated_at": r["updated_at"],
                    }
                    for r in doc_rows
                ]

                llm_profiles: List[Dict[str, Any]] = []
                if include_llm_profiles:
                    prof_rows = conn.execute("SELECT * FROM llm_profiles ORDER BY updated_at ASC").fetchall()
                    for r in prof_rows:
                        item: Dict[str, Any] = {
                            "id": r["id"],
                            "name": r["name"],
                            "provider_type": r["provider_type"],
                            "api_format": r["api_format"],
                            "base_url": r["base_url"],
                            "model": r["model"],
                            "decision_model": r["decision_model"] or "",
                            "temperature": float(r["temperature"]),
                            "custom_headers": json.loads(r["custom_headers_json"] or "{}"),
                            "is_active": bool(r["is_active"]),
                            "updated_at": r["updated_at"],
                        }
                        if include_llm_keys:
                            item["api_key"] = r["api_key"] or ""
                        llm_profiles.append(item)

                return {
                    "connections": connections,
                    "table_permissions": table_permissions,
                    "column_policies": column_policies,
                    "virtual_relations": virtual_relations,
                    "knowledge_docs": knowledge_docs,
                    "llm_profiles": llm_profiles,
                }
            finally:
                conn.close()

    def merge_sync_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Merge incoming sync payload into local SQLite using Last-Write-Wins by updated_at."""
        stats = {
            "connections_merged": 0,
            "permissions_merged": 0,
            "relations_merged": 0,
            "docs_merged": 0,
            "llm_profiles_merged": 0,
            "affected_connection_ids": [],
        }
        affected_conns = set()
        now = utc_now_iso()

        with self._lock:
            conn = self._connect()
            try:
                # 1. Connections
                for c in payload.get("connections") or []:
                    cid = c.get("id")
                    if not cid:
                        continue
                    inc_upd = c.get("updated_at") or now
                    existing = conn.execute("SELECT updated_at, password, created_at FROM connections WHERE id = ?", (cid,)).fetchone()
                    if existing and (existing["updated_at"] or "") > inc_upd:
                        continue
                    pw = c.get("password")
                    if existing and not pw:
                        pw = existing["password"]
                    created_at = existing["created_at"] if existing else (c.get("created_at") or now)
                    conn.execute(
                        """
                        INSERT INTO connections
                        (id, name, db_type, env_tag, host, port, database_name, username, password, file_path, uri, options_json, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            name=excluded.name,
                            db_type=excluded.db_type,
                            env_tag=excluded.env_tag,
                            host=excluded.host,
                            port=excluded.port,
                            database_name=excluded.database_name,
                            username=excluded.username,
                            password=excluded.password,
                            file_path=excluded.file_path,
                            uri=excluded.uri,
                            options_json=excluded.options_json,
                            updated_at=excluded.updated_at
                        """,
                        (
                            cid,
                            c.get("name") or cid,
                            c.get("db_type") or "sqlite",
                            c.get("env_tag") or "DEV",
                            c.get("host"),
                            c.get("port"),
                            c.get("database_name") or "",
                            c.get("username") or "",
                            pw or "",
                            c.get("file_path"),
                            c.get("uri"),
                            json.dumps(c.get("options") or {}, ensure_ascii=False),
                            created_at,
                            inc_upd,
                        ),
                    )
                    stats["connections_merged"] += 1
                    affected_conns.add(cid)

                valid_conn_ids = {r["id"] for r in conn.execute("SELECT id FROM connections").fetchall()}

                # 2. Table permissions
                for tp in payload.get("table_permissions") or []:
                    cid = tp.get("connection_id")
                    obj = tp.get("object_name")
                    if not cid or not obj or cid not in valid_conn_ids:
                        continue
                    inc_upd = tp.get("updated_at") or now
                    existing = conn.execute(
                        "SELECT updated_at FROM table_permissions WHERE connection_id = ? AND object_name = ?",
                        (cid, obj),
                    ).fetchone()
                    if existing and (existing["updated_at"] or "") > inc_upd:
                        continue
                    conn.execute(
                        """
                        INSERT INTO table_permissions (connection_id, object_name, access_level, updated_at)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(connection_id, object_name) DO UPDATE SET
                            access_level=excluded.access_level,
                            updated_at=excluded.updated_at
                        """,
                        (cid, obj, tp.get("access_level") or "NONE", inc_upd),
                    )
                    stats["permissions_merged"] += 1
                    affected_conns.add(cid)

                # 3. Column policies
                for cp in payload.get("column_policies") or []:
                    cid = cp.get("connection_id")
                    obj = cp.get("object_name")
                    col = cp.get("column_name")
                    if not cid or not obj or not col or cid not in valid_conn_ids:
                        continue
                    inc_upd = cp.get("updated_at") or now
                    existing = conn.execute(
                        "SELECT updated_at FROM column_policies WHERE connection_id = ? AND object_name = ? AND column_name = ?",
                        (cid, obj, col),
                    ).fetchone()
                    if existing and (existing["updated_at"] or "") > inc_upd:
                        continue
                    conn.execute(
                        """
                        INSERT INTO column_policies (connection_id, object_name, column_name, policy, mask_type, reason, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(connection_id, object_name, column_name) DO UPDATE SET
                            policy=excluded.policy,
                            mask_type=excluded.mask_type,
                            reason=excluded.reason,
                            updated_at=excluded.updated_at
                        """,
                        (
                            cid,
                            obj,
                            col,
                            cp.get("policy") or "PLAIN",
                            cp.get("mask_type") or "PARTIAL",
                            cp.get("reason") or "",
                            inc_upd,
                        ),
                    )
                    stats["permissions_merged"] += 1
                    affected_conns.add(cid)

                # 4. Virtual relations
                for rel in payload.get("virtual_relations") or []:
                    rid = rel.get("id")
                    cid = rel.get("connection_id")
                    if not rid or not cid or cid not in valid_conn_ids:
                        continue
                    conn.execute(
                        """
                        INSERT INTO virtual_relations
                        (id, connection_id, source_table, source_column, target_table, target_column, relation_type, description, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            source_table=excluded.source_table,
                            source_column=excluded.source_column,
                            target_table=excluded.target_table,
                            target_column=excluded.target_column,
                            relation_type=excluded.relation_type,
                            description=excluded.description
                        """,
                        (
                            rid,
                            cid,
                            rel.get("source_table") or "",
                            rel.get("source_column") or "",
                            rel.get("target_table") or "",
                            rel.get("target_column") or "",
                            rel.get("relation_type") or "N:1",
                            rel.get("description") or "",
                            rel.get("created_at") or now,
                        ),
                    )
                    stats["relations_merged"] += 1
                    affected_conns.add(cid)

                # 5. Knowledge docs
                for doc in payload.get("knowledge_docs") or []:
                    did = doc.get("id")
                    if not did:
                        continue
                    inc_upd = doc.get("updated_at") or now
                    existing = conn.execute("SELECT updated_at, created_at FROM knowledge_docs WHERE id = ?", (did,)).fetchone()
                    if existing and (existing["updated_at"] or "") > inc_upd:
                        continue
                    created_at = existing["created_at"] if existing else (doc.get("created_at") or now)
                    conn.execute(
                        """
                        INSERT INTO knowledge_docs (id, connection_id, title, doc_type, content, tags_json, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            connection_id=excluded.connection_id,
                            title=excluded.title,
                            doc_type=excluded.doc_type,
                            content=excluded.content,
                            tags_json=excluded.tags_json,
                            updated_at=excluded.updated_at
                        """,
                        (
                            did,
                            doc.get("connection_id"),
                            doc.get("title") or "未命名文档",
                            doc.get("doc_type") or "business_rule",
                            doc.get("content") or "",
                            json.dumps(doc.get("tags") or [], ensure_ascii=False),
                            created_at,
                            inc_upd,
                        ),
                    )
                    stats["docs_merged"] += 1
                    if doc.get("connection_id"):
                        affected_conns.add(doc["connection_id"])

                # 6. LLM profiles
                has_active_local = conn.execute("SELECT id FROM llm_profiles WHERE is_active = 1 LIMIT 1").fetchone() is not None
                for prof in payload.get("llm_profiles") or []:
                    pid = prof.get("id")
                    if not pid:
                        continue
                    inc_upd = prof.get("updated_at") or now
                    existing = conn.execute("SELECT updated_at, api_key, is_active FROM llm_profiles WHERE id = ?", (pid,)).fetchone()
                    if existing and (existing["updated_at"] or "") > inc_upd:
                        continue
                    api_key = prof.get("api_key")
                    if existing and not api_key:
                        api_key = existing["api_key"]
                    is_active = existing["is_active"] if existing else (1 if (prof.get("is_active") and not has_active_local) else 0)
                    if is_active:
                        has_active_local = True
                    conn.execute(
                        """
                        INSERT INTO llm_profiles
                        (id, name, provider_type, api_format, base_url, model, decision_model, api_key, temperature, custom_headers_json, is_active, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            name=excluded.name,
                            provider_type=excluded.provider_type,
                            api_format=excluded.api_format,
                            base_url=excluded.base_url,
                            model=excluded.model,
                            decision_model=excluded.decision_model,
                            api_key=excluded.api_key,
                            temperature=excluded.temperature,
                            custom_headers_json=excluded.custom_headers_json,
                            is_active=excluded.is_active,
                            updated_at=excluded.updated_at
                        """,
                        (
                            pid,
                            prof.get("name") or pid,
                            prof.get("provider_type") or "custom",
                            prof.get("api_format") or "openai",
                            prof.get("base_url") or "",
                            prof.get("model") or "",
                            prof.get("decision_model") or "",
                            api_key or "",
                            float(prof.get("temperature", 0.1)),
                            json.dumps(prof.get("custom_headers") or {}, ensure_ascii=False),
                            is_active,
                            inc_upd,
                        ),
                    )
                    stats["llm_profiles_merged"] += 1

                conn.commit()
            finally:
                conn.close()

        stats["affected_connection_ids"] = sorted(affected_conns)
        return stats
