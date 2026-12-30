"""Comprehensive pytest suite verifying sql-tools security, SAG2, dry-run, drift abort & rollback."""

import sqlite3
import sys
from pathlib import Path

import pytest

ENGINE_DIR = Path(__file__).resolve().parents[1]
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from app.connectors.sqlite_connector import SQLiteConnector
from app.demo.seed_demo import DEMO_CONN_ID, ensure_demo_workspace, seed_demo_sqlite
from app.knowledge.sag2_engine import SAG2Engine, tokenize_for_fts5
from app.review.dry_run_engine import DryRunEngine
from app.security.masker import apply_policies_to_rows, mask_value
from app.security.nosql_guard import NoSQLGuard
from app.security.sql_guard import SecurityViolationError, SQLGuard
from app.store.system_db import SystemDB


@pytest.fixture
def env_ctx(tmp_path: Path):
    sys_db = SystemDB(tmp_path / "system.db")
    demo_path = seed_demo_sqlite(tmp_path / "demo_ecommerce.sqlite")
    sag2 = SAG2Engine(sys_db, tmp_path / "sag2_index.db")

    sys_db.upsert_connection(
        {
            "id": DEMO_CONN_ID,
            "name": "测试电商库",
            "db_type": "sqlite",
            "env_tag": "DEV",
            "database_name": "demo_ecommerce",
            "file_path": str(demo_path),
        }
    )
    sys_db.set_table_permission(DEMO_CONN_ID, "sys_secrets", "NONE", [])
    sys_db.set_table_permission(
        DEMO_CONN_ID,
        "users",
        "READ_DATA",
        [
            {"column_name": "password_hash", "policy": "BLOCK", "mask_type": "HASH"},
            {"column_name": "phone", "policy": "MASK", "mask_type": "PHONE"},
            {"column_name": "id_card", "policy": "MASK", "mask_type": "ID_CARD"},
            {"column_name": "email", "policy": "MASK", "mask_type": "EMAIL"},
            {"column_name": "real_name", "policy": "MASK", "mask_type": "NAME"},
        ],
    )
    sys_db.set_table_permission(DEMO_CONN_ID, "suppliers", "PROPOSE_WRITE", [])
    sys_db.set_table_permission(DEMO_CONN_ID, "products", "PROPOSE_WRITE", [])
    sys_db.set_table_permission(DEMO_CONN_ID, "orders", "PROPOSE_WRITE", [])
    sys_db.set_table_permission(DEMO_CONN_ID, "order_items", "READ_DATA", [])
    sys_db.set_table_permission(DEMO_CONN_ID, "return_records", "READ_DATA", [])
    sys_db.add_virtual_relation(
        DEMO_CONN_ID,
        {
            "source_table": "orders",
            "source_column": "buyer_id",
            "target_table": "users",
            "target_column": "id",
            "relation_type": "N:1",
            "description": "订单关联买家",
        },
    )
    sys_db.upsert_knowledge_doc(
        {
            "connection_id": DEMO_CONN_ID,
            "title": "供应商退货率异常与待复核治理规则",
            "doc_type": "business_rule",
            "tags": ["供应商", "退货率", "待复核"],
            "content": "华东区供应商退货率>=20%需标记 `suppliers.audit_status` = 2（待复核），关联 `return_records` 与 `order_items`。",
        }
    )
    sag2.sync_connection_knowledge(DEMO_CONN_ID)
    dry_run = DryRunEngine(sys_db, sag2)
    return {"sys_db": sys_db, "sag2": sag2, "dry_run": dry_run, "demo_path": demo_path}


def test_demo_schema_and_profiling(env_ctx):
    conn_rec = env_ctx["sys_db"].get_connection(DEMO_CONN_ID, include_password=True)
    connector = SQLiteConnector(conn_rec)
    objs = connector.list_objects()
    names = {o["name"] for o in objs}
    assert {"users", "orders", "suppliers", "products", "return_records", "sys_secrets"}.issubset(names)

    profiles = connector.profile_object("orders")
    status_prof = next(p for p in profiles if p["column"] == "status")
    assert status_prof["total_count"] == 16
    assert status_prof["distinct_count"] >= 4
    assert len(status_prof["top_values"]) > 0


def test_sql_guard_security_and_cte_exemption(env_ctx):
    tmap, cmap = env_ctx["sys_db"].get_permissions(DEMO_CONN_ID)

    # NONE table must be blocked
    with pytest.raises(SecurityViolationError) as exc1:
        SQLGuard.analyze_and_authorize("SELECT * FROM sys_secrets", "sqlite", tmap, cmap, "AI_READ")
    assert exc1.value.code == "TABLE_PERMISSION_DENIED"

    # BLOCK column must be blocked
    with pytest.raises(SecurityViolationError) as exc2:
        SQLGuard.analyze_and_authorize("SELECT id, password_hash FROM users", "sqlite", tmap, cmap, "AI_READ")
    assert exc2.value.code == "BLOCKED_COLUMN_ACCESS"

    # Direct write in AI_READ mode must be blocked
    with pytest.raises(SecurityViolationError) as exc3:
        SQLGuard.analyze_and_authorize("UPDATE orders SET status = 4 WHERE id = 1", "sqlite", tmap, cmap, "AI_READ")
    assert exc3.value.code == "WRITE_NOT_ALLOWED"

    # CTE query must NOT treat CTE alias `valid_orders` as an unauthorized table
    res = SQLGuard.analyze_and_authorize(
        "WITH valid_orders AS (SELECT id, buyer_id, total_amount FROM orders WHERE status IN (2, 3)) "
        "SELECT o.id, u.username FROM valid_orders o JOIN users u ON o.buyer_id = u.id",
        "sqlite",
        tmap,
        cmap,
        "AI_READ",
    )
    assert res["category"] == "READ"
    assert "valid_orders" not in res["tables"]
    assert "LIMIT" in res["rewritten_sql"].upper()

    # Dynamic masking must strip password_hash and mask phone/id_card/email/real_name
    cols, rows, notes = apply_policies_to_rows(
        ["id", "real_name", "phone", "id_card", "email", "password_hash"],
        [{"id": 1, "real_name": "陈伟", "phone": "13810002345", "id_card": "310104199002153418", "email": "chen.wei@example.com", "password_hash": "secret"}],
        cmap["users"],
        mode="AI_VIEW",
    )
    assert "password_hash" not in cols
    assert rows[0]["phone"] == "138****2345"
    assert rows[0]["real_name"] == "陈*"
    assert "***@" in rows[0]["email"]
    assert len(notes) == 5


def test_sag2_multihop_excludes_none_and_finds_linked_schemas(env_ctx):
    tok = tokenize_for_fts5("华东区退货率 return_records")
    assert "华东" in tok
    assert "return_records" in tok
    assert "return" in tok

    res = env_ctx["sag2"].search_multihop("华东区供应商退货率异常待复核", DEMO_CONN_ID, max_hops=2, top_k=6)
    assert res["backend_mode"] == "sag2_per_db_fts5_multihop"
    assert env_ctx["sag2"].db_file_for(DEMO_CONN_ID).exists()
    assert len(res["hops"]) >= 2

    # SAG2 itself can synthesize a grounded SQL script from retrieved evidence
    scripts = env_ctx["sag2"].synthesize_script_from_sag2("统计 suppliers 数量", DEMO_CONN_ID, res)
    assert len(scripts) >= 1
    assert "SELECT" in scripts[0]["script"].upper()
    refs = {c["source_ref"] for c in res["evidence_chunks"]}
    assert "suppliers" in refs or "return_records" in refs
    # Ensure NONE table never leaks into SAG2 results
    assert "sys_secrets" not in refs
    all_text = "\n".join(c["content"] for c in res["evidence_chunks"])
    assert "password_hash" not in all_text


def test_dry_run_diff_approval_and_rollback(env_ctx):
    dry_run: DryRunEngine = env_ctx["dry_run"]
    demo_path: Path = env_ctx["demo_path"]

    # Create proposal
    prop = dry_run.propose_mutation(
        connection_id=DEMO_CONN_ID,
        statement="UPDATE orders SET status = 4, remark = '超时关闭' WHERE status = 1 AND is_deleted = 0 AND created_at < '2026-11-01'",
        title="关闭历史超时订单",
        business_intent="清理 11 月前待支付订单",
        source="AI_AGENT",
    )
    assert prop["status"] == "PENDING_REVIEW"
    assert prop["expected_affected_count"] == 4
    assert len(prop["diff_rows"]) == 4
    assert "status" in prop["diff_rows"][0]["changed_fields"]
    assert "修改后" in prop["impact_explanation"]
    assert prop["rollback_sql"] != ""

    # DB must NOT be modified while PENDING_REVIEW
    conn = sqlite3.connect(str(demo_path))
    still_pending = conn.execute("SELECT COUNT(*) FROM orders WHERE status = 1 AND created_at < '2026-11-01'").fetchone()[0]
    conn.close()
    assert still_pending == 4

    # Approve & execute
    executed = dry_run.approve_and_execute(
        prop["id"], reviewer="qa_reviewer", reviewer_comment="核对无误", confirm_token=prop.get("confirm_token_required")
    )
    assert executed["status"] == "APPROVED_EXECUTED"
    assert executed["actual_affected_count"] == 4

    conn = sqlite3.connect(str(demo_path))
    closed_cnt = conn.execute("SELECT COUNT(*) FROM orders WHERE status = 4 AND remark = '超时关闭'").fetchone()[0]
    conn.close()
    assert closed_cnt == 4

    # 1-click rollback must restore exact original status=1
    rolled = dry_run.rollback_proposal(prop["id"], reviewer="qa_reviewer", reason="测试回滚")
    assert rolled["status"] == "ROLLED_BACK"
    conn = sqlite3.connect(str(demo_path))
    restored_cnt = conn.execute("SELECT COUNT(*) FROM orders WHERE status = 1 AND created_at < '2026-11-01'").fetchone()[0]
    conn.close()
    assert restored_cnt == 4


def test_critical_delete_without_where_and_drift_abort(env_ctx):
    dry_run: DryRunEngine = env_ctx["dry_run"]
    demo_path: Path = env_ctx["demo_path"]

    # Missing WHERE on DELETE must be CRITICAL and require confirm_token
    danger = dry_run.propose_mutation(
        connection_id=DEMO_CONN_ID,
        statement="DELETE FROM orders",
        title="危险全表删除测试",
        source="AI_AGENT",
    )
    assert danger["risk_level"] == "CRITICAL"
    assert danger["confirm_token_required"] == "16"
    with pytest.raises(PermissionError):
        dry_run.approve_and_execute(danger["id"], reviewer="qa", confirm_token="wrong")

    # Drift abort protection: create proposal affecting 1 row, mutate DB behind the scenes, then approve
    prop = dry_run.propose_mutation(
        connection_id=DEMO_CONN_ID,
        statement="UPDATE suppliers SET grade = 'C' WHERE region = '华东'",
        title="测试行数漂移熔断",
        source="AI_AGENT",
    )
    assert prop["expected_affected_count"] == 2

    # Insert an extra row matching WHERE region='华东' before human approves!
    conn = sqlite3.connect(str(demo_path))
    conn.execute(
        "INSERT INTO suppliers VALUES (99, 'SUP-DRIFT', '临时新增供应商', '华东', '13800000099', 1, 'B', '', '2026-12-28')"
    )
    conn.commit()
    conn.close()

    aborted = dry_run.approve_and_execute(prop["id"], reviewer="qa", confirm_token=prop.get("confirm_token_required"))
    assert aborted["status"] == "DRIFT_ABORTED"
    assert aborted["actual_affected_count"] == 3

    # Verify transaction rolled back (grade must remain unchanged!)
    conn = sqlite3.connect(str(demo_path))
    grades = conn.execute("SELECT COUNT(*) FROM suppliers WHERE grade = 'C'").fetchone()[0]
    conn.close()
    assert grades == 0


def test_nosql_guard_isolation():
    perms = {"orders": "READ_DATA", "sessions:*": "PROPOSE_WRITE"}

    # MongoDB read allowed, $out blocked
    ok_m = NoSQLGuard.validate_mongo('{"collection": "orders", "op": "find", "filter": {}}', perms, "AI_READ")
    assert ok_m["category"] == "READ"
    with pytest.raises(SecurityViolationError):
        NoSQLGuard.validate_mongo(
            '{"collection": "orders", "op": "aggregate", "pipeline": [{"$out": "dump"}]}',
            perms,
            "AI_READ",
        )
    with pytest.raises(SecurityViolationError):
        NoSQLGuard.validate_mongo('{"collection": "orders", "op": "deleteMany", "filter": {}}', perms, "AI_READ")

    # Redis KEYS blocked, GET allowed, SET blocked in AI_READ, allowed in AI_PROPOSE_WRITE
    with pytest.raises(SecurityViolationError):
        NoSQLGuard.validate_redis("KEYS *", perms, "AI_READ")
    ok_r = NoSQLGuard.validate_redis("GET sessions:u1", perms, "AI_READ")
    assert ok_r["category"] == "READ"
    with pytest.raises(SecurityViolationError):
        NoSQLGuard.validate_redis("SET sessions:u1 abc", perms, "AI_READ")
    prop_r = NoSQLGuard.validate_redis("SET sessions:u1 abc", perms, "AI_PROPOSE_WRITE")
    assert prop_r["category"] == "NOSQL_WRITE"


def test_llm_multi_provider_profiles_and_data_knowledge_builder(env_ctx):
    sys_db: SystemDB = env_ctx["sys_db"]
    sag2: SAG2Engine = env_ctx["sag2"]

    # Multi-provider profile save, switch & delete
    p1 = sys_db.upsert_llm_profile(
        {
            "name": "DeepSeek 生产",
            "provider_type": "deepseek",
            "api_format": "openai",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "api_key": "sk-test-1",
            "is_active": True,
        }
    )
    p2 = sys_db.upsert_llm_profile(
        {
            "name": "自建 Claude 代理",
            "provider_type": "anthropic",
            "api_format": "anthropic",
            "base_url": "https://api.anthropic.com/v1",
            "model": "claude-sonnet-4-20250514",
            "api_key": "sk-ant-test",
            "is_active": False,
        }
    )
    assert len(sys_db.list_llm_profiles()) == 2
    s1 = sys_db.get_llm_settings()
    assert s1["active_profile_id"] == p1["id"]
    assert s1["model"] == "deepseek-chat"

    s2 = sys_db.activate_llm_profile(p2["id"])
    assert s2["active_profile_id"] == p2["id"]
    assert s2["api_format"] == "anthropic"

    # Build schema-only knowledge from DB metadata (excluding NONE & BLOCK, NO row data!)
    built = sag2.build_data_knowledge_from_db(DEMO_CONN_ID)
    assert built["ok"] is True
    assert built["context_limits"]["includes_row_data"] is False
    learned_names = {t["table"] for t in built["learned_tables"]}
    assert "orders" in learned_names
    assert "sys_secrets" not in learned_names
    doc_content = built["doc"]["content"]
    assert "password_hash" not in doc_content
    assert "13810002345" not in doc_content  # NO row data in knowledge base!
    assert "138****2345" not in doc_content  # NO sampled rows in knowledge base!
    assert "字段" in doc_content

    # Knowledge search should now retrieve the newly built schema profile knowledge
    search = sag2.search_multihop("orders 表结构 表关系", DEMO_CONN_ID, max_hops=2, top_k=6)
    assert any(c["source_type"] == "data_profile" for c in search["evidence_chunks"])

    # Deleting connection must also delete its dedicated local sag2_*.db file and scoped docs
    sag2_file = sag2.db_file_for(DEMO_CONN_ID)
    assert sag2_file.exists()
    cleanup = sag2.delete_connection_knowledge(DEMO_CONN_ID)
    assert len(cleanup["removed_files"]) >= 1
    assert not sag2_file.exists()
    assert sys_db.delete_connection(DEMO_CONN_ID) is True
    assert sys_db.get_connection(DEMO_CONN_ID) is None


def test_connection_rename_and_duplicate(env_ctx):
    sys_db: SystemDB = env_ctx["sys_db"]

    src = sys_db.upsert_connection(
        {
            "name": "生产主库",
            "db_type": "mysql",
            "env_tag": "PROD",
            "host": "10.0.0.8",
            "port": 3306,
            "database_name": "shop",
            "username": "readonly",
            "password": "secret-password",
        }
    )

    # Rename connection without losing password or connection settings
    renamed = sys_db.rename_connection(src["id"], "生产只读库")
    assert renamed is not None
    assert renamed["name"] == "生产只读库"
    full_after_rename = sys_db.get_connection(src["id"], include_password=True)
    assert full_after_rename is not None
    assert full_after_rename["password"] == "secret-password"

    # Duplicate connection preserves config & password and assigns unique suffix
    dup1 = sys_db.duplicate_connection(src["id"])
    assert dup1 is not None
    assert dup1["id"] != src["id"]
    assert dup1["name"] == "生产只读库 (副本)"
    assert dup1["host"] == "10.0.0.8"
    assert dup1["port"] == 3306
    assert dup1["database_name"] == "shop"
    assert dup1["has_password"] is True
    full_dup1 = sys_db.get_connection(dup1["id"], include_password=True)
    assert full_dup1 is not None
    assert full_dup1["password"] == "secret-password"

    # Second duplicate increments suffix cleanly
    dup2 = sys_db.duplicate_connection(src["id"])
    assert dup2 is not None
    assert dup2["name"] == "生产只读库 (副本 2)"


def test_encrypted_folder_sync_push_and_pull(env_ctx, tmp_path):
    from app.store.sync_manager import SyncManager

    src_db: SystemDB = env_ctx["sys_db"]
    src_sag2: SAG2Engine = env_ctx["sag2"]
    sync_dir = tmp_path / "baidu_sync_folder"

    # Seed an extra connection with password + a knowledge doc on Device A
    c = src_db.upsert_connection(
        {
            "name": "报表明细库",
            "db_type": "mysql",
            "env_tag": "PROD",
            "host": "10.0.1.9",
            "port": 3306,
            "database_name": "bi_dw",
            "username": "bi_ro",
            "password": "top-secret-password",
        }
    )
    src_db.upsert_knowledge_doc(
        {
            "connection_id": c["id"],
            "title": "GMV 口径规范",
            "doc_type": "business_rule",
            "content": "GMV 必须剔除测试订单与退款单。",
            "tags": ["gmv", "bi"],
        }
    )

    # Configure encrypted sync (without passwords) on Device A and push
    src_db.save_sync_settings(
        {
            "enabled": True,
            "sync_dir": str(sync_dir),
            "include_passwords": False,
            "include_llm_profiles": True,
            "include_llm_keys": False,
            "encryption_enabled": True,
            "passphrase": "my-sync-passphrase",
        }
    )
    mgr_a = SyncManager(src_db, src_sag2)
    push_res = mgr_a.push()
    assert push_res["ok"] is True
    assert push_res["encrypted"] is True
    assert (sync_dir / "sql-tools-sync.json").exists()
    raw_text = (sync_dir / "sql-tools-sync.json").read_text(encoding="utf-8")
    assert "top-secret-password" not in raw_text
    assert "GMV 必须剔除" not in raw_text  # ciphertext only!

    # Device B (fresh SystemDB + SAG2Engine) pulls from the same sync folder
    dst_db = SystemDB(tmp_path / "device_b_system.db")
    dst_sag2 = SAG2Engine(dst_db, index_dir=tmp_path / "device_b_sag2")
    dst_db.save_sync_settings(
        {
            "enabled": True,
            "sync_dir": str(sync_dir),
            "encryption_enabled": True,
            "passphrase": "wrong-passphrase",
        }
    )
    mgr_b = SyncManager(dst_db, dst_sag2)

    # Wrong passphrase must fail cleanly
    with pytest.raises(ValueError, match="解密失败"):
        mgr_b.pull()

    # Correct passphrase merges connections & docs and rebuilds offline SAG2 index
    dst_db.save_sync_settings(
        {
            "enabled": True,
            "sync_dir": str(sync_dir),
            "encryption_enabled": True,
            "passphrase": "my-sync-passphrase",
        }
    )
    pull_res = mgr_b.pull()
    assert pull_res["ok"] is True
    assert pull_res["found"] is True
    synced_conn = dst_db.get_connection(c["id"], include_password=True)
    assert synced_conn is not None
    assert synced_conn["name"] == "报表明细库"
    assert synced_conn["password"] == ""  # include_passwords was False
    docs_b = dst_db.list_knowledge_docs(c["id"])
    assert any(d["title"] == "GMV 口径规范" for d in docs_b)
    # Offline SAG2 index must already be searchable
    search_b = dst_sag2.search_multihop("GMV 口径", c["id"], max_hops=1, top_k=5)
    assert len(search_b["evidence_chunks"]) >= 1


def test_split_sql_statements_and_execute_mutation(env_ctx):
    from app.connectors.base import split_sql_statements
    from app.connectors.factory import get_connector

    script = """
    -- comment with ; semicolon
    UPDATE orders SET remark = 'a;b;''c' WHERE id = 1;
    /* block ; comment */
    CREATE FUNCTION foo() RETURNS void AS $$
    BEGIN
      PERFORM 1;
      PERFORM 2;
    END;
    $$ LANGUAGE plpgsql;
    """
    stmts = split_sql_statements(script)
    assert len(stmts) == 2
    assert "'a;b;''c'" in stmts[0]
    assert "PERFORM 2;" in stmts[1]

    # Verify BaseConnector.execute_mutation works end-to-end with semicolons inside string literals
    sys_db: SystemDB = env_ctx["sys_db"]
    conn_rec = sys_db.get_connection(DEMO_CONN_ID, include_password=True)
    connector = get_connector(conn_rec)
    res = connector.execute_mutation("UPDATE orders SET remark = 'alpha;beta' WHERE id = 1;")
    assert res["ok"] is True
    assert res["affected_rows"] == 1
    row = connector.execute_readonly("SELECT remark FROM orders WHERE id = 1", limit=1)["rows"][0]
    assert row["remark"] == "alpha;beta"




