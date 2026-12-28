"""Idempotent demo database, permissions, virtual relations & SAG2 docs seeder."""

import sqlite3
from pathlib import Path
from typing import Optional

from app.store.system_db import DEFAULT_DATA_DIR, SystemDB

DEMO_CONN_ID = "conn_demo_ecommerce"


def seed_demo_sqlite(db_path: Optional[Path] = None) -> Path:
    target = Path(db_path) if db_path else DEFAULT_DATA_DIR / "demo_ecommerce.sqlite"
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and target.stat().st_size > 0:
        # Ensure schema exists without wiping user edits
        conn = sqlite3.connect(str(target))
        try:
            cnt = conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='orders'"
            ).fetchone()[0]
            if cnt > 0:
                return target
        finally:
            conn.close()

    conn = sqlite3.connect(str(target))
    try:
        conn.executescript(
            """
            DROP TABLE IF EXISTS return_records;
            DROP TABLE IF EXISTS order_items;
            DROP TABLE IF EXISTS orders;
            DROP TABLE IF EXISTS products;
            DROP TABLE IF EXISTS suppliers;
            DROP TABLE IF EXISTS users;
            DROP TABLE IF EXISTS sys_secrets;

            CREATE TABLE sys_secrets (
                id INTEGER PRIMARY KEY,
                secret_key TEXT NOT NULL,
                secret_value TEXT NOT NULL,
                env TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                username TEXT NOT NULL UNIQUE,
                real_name TEXT NOT NULL,
                phone TEXT NOT NULL,
                id_card TEXT NOT NULL,
                email TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                region TEXT NOT NULL,
                tier TEXT NOT NULL,
                is_internal_test INTEGER NOT NULL DEFAULT 0,
                is_deleted INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE suppliers (
                id INTEGER PRIMARY KEY,
                supplier_code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                region TEXT NOT NULL,
                contact_phone TEXT NOT NULL,
                audit_status INTEGER NOT NULL DEFAULT 1,
                grade TEXT NOT NULL DEFAULT 'A',
                remark TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE products (
                id INTEGER PRIMARY KEY,
                sku TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                supplier_id INTEGER NOT NULL,
                price REAL NOT NULL,
                stock INTEGER NOT NULL,
                status INTEGER NOT NULL DEFAULT 1,
                FOREIGN KEY (supplier_id) REFERENCES suppliers(id)
            );

            CREATE TABLE orders (
                id INTEGER PRIMARY KEY,
                order_no TEXT NOT NULL UNIQUE,
                buyer_id INTEGER NOT NULL,
                region TEXT NOT NULL,
                total_amount REAL NOT NULL,
                status INTEGER NOT NULL,
                is_deleted INTEGER NOT NULL DEFAULT 0,
                remark TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX idx_orders_status_created ON orders(status, created_at);
            CREATE INDEX idx_orders_buyer ON orders(buyer_id);

            CREATE TABLE order_items (
                id INTEGER PRIMARY KEY,
                order_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                qty INTEGER NOT NULL,
                unit_price REAL NOT NULL,
                FOREIGN KEY (order_id) REFERENCES orders(id),
                FOREIGN KEY (product_id) REFERENCES products(id)
            );

            CREATE TABLE return_records (
                id INTEGER PRIMARY KEY,
                order_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                supplier_id INTEGER NOT NULL,
                return_qty INTEGER NOT NULL,
                reason TEXT NOT NULL,
                return_date TEXT NOT NULL,
                FOREIGN KEY (order_id) REFERENCES orders(id),
                FOREIGN KEY (product_id) REFERENCES products(id),
                FOREIGN KEY (supplier_id) REFERENCES suppliers(id)
            );
            """
        )

        # Seed secrets (default AI permission: NONE)
        conn.executemany(
            "INSERT INTO sys_secrets VALUES (?, ?, ?, ?, ?)",
            [
                (1, "PAYMENT_MCH_PRIVATE_KEY", "sk_live_demo_9f8a7c6e5d4b3a21", "PROD", "2026-12-01"),
                (2, "SMTP_MASTER_PASSWORD", "mail_secret_demo_xyz_889", "PROD", "2026-12-01"),
            ],
        )

        # Seed users
        conn.executemany(
            "INSERT INTO users VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (1, "chen_wei", "陈伟", "13810002345", "310104199002153418", "chen.wei@example.com", "$2b$12$hashDemoAAA111", "华东", "VIP", 0, 0, "2026-01-12"),
                (2, "lin_na", "林娜", "13920005678", "330106199205182241", "lin.na@example.com", "$2b$12$hashDemoBBB222", "华东", "VIP", 0, 0, "2026-02-05"),
                (3, "zhang_ming", "张明", "13730008812", "110105198811091235", "zhang.ming@example.com", "$2b$12$hashDemoCCC333", "华北", "NORMAL", 0, 0, "2026-03-18"),
                (4, "wang_fang", "王芳", "13640009941", "440305199507214420", "wang.fang@example.com", "$2b$12$hashDemoDDD444", "华南", "VIP", 0, 0, "2026-04-02"),
                (5, "liu_yang", "刘洋", "13550007723", "510107199303036619", "liu.yang@example.com", "$2b$12$hashDemoEEE555", "西南", "NORMAL", 0, 0, "2026-05-11"),
                (6, "qa_tester", "测试账号", "13000000000", "310101200001010011", "qa@internal.local", "$2b$12$hashDemoTEST00", "华东", "VIP", 1, 0, "2026-01-01"),
            ],
        )

        # Seed suppliers (audit_status: 0=停用, 1=正常, 2=待复核)
        conn.executemany(
            "INSERT INTO suppliers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (1, "SUP-HD-01", "沪盛精密电子", "华东", "13801112233", 1, "B", "常规供货", "2026-11-01"),
                (2, "SUP-HD-02", "苏杭优品家居", "华东", "13902223344", 1, "A", "核心伙伴", "2026-11-01"),
                (3, "SUP-HB-01", "京津锐科数码", "华北", "13703334455", 1, "A", "稳定供货", "2026-11-01"),
                (4, "SUP-HN-01", "鹏城智造配件", "华南", "13604445566", 1, "B", "区域供应商", "2026-11-01"),
            ],
        )

        # Seed products
        conn.executemany(
            "INSERT INTO products VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (1, "SKU-1001", "智能温控保温杯", "家居", 2, 189.0, 240, 1),
                (2, "SKU-1002", "高速氮化镓充电器 100W", "数码", 1, 229.0, 85, 1),
                (3, "SKU-1003", "无线降噪蓝牙耳机 Pro", "数码", 1, 599.0, 120, 1),
                (4, "SKU-1004", "人体工学记忆棉枕", "家居", 2, 269.0, 180, 1),
                (5, "SKU-1005", "机械键盘 87键", "数码", 3, 459.0, 95, 1),
                (6, "SKU-1006", "铝合金折叠笔记本支架", "配件", 4, 149.0, 310, 1),
            ],
        )

        # Seed orders (status: 1=待支付, 2=已支付, 3=已完成, 4=超时关闭, 5=已退款)
        orders_data = [
            (1, "ORD20261001001", 1, "华东", 458.0, 1, 0, "", "2026-10-05 10:15:00"),
            (2, "ORD20261002002", 2, "华东", 599.0, 1, 0, "", "2026-10-12 14:22:00"),
            (3, "ORD20261003003", 3, "华北", 459.0, 1, 0, "", "2026-10-18 09:08:00"),
            (4, "ORD20261004004", 4, "华南", 298.0, 1, 0, "", "2026-10-25 19:30:00"),
            (5, "ORD20261101005", 1, "华东", 1198.0, 3, 0, "正常签收", "2026-11-02 11:00:00"),
            (6, "ORD20261103006", 2, "华东", 458.0, 3, 0, "正常签收", "2026-11-05 16:40:00"),
            (7, "ORD20261104007", 1, "华东", 599.0, 5, 0, "质量问题退货", "2026-11-08 13:12:00"),
            (8, "ORD20261106008", 2, "华东", 229.0, 5, 0, "充电发热退货", "2026-11-11 08:50:00"),
            (9, "ORD20261109009", 4, "华东", 599.0, 2, 0, "已发货", "2026-11-14 15:20:00"),
            (10, "ORD20261112010", 3, "华北", 918.0, 3, 0, "正常签收", "2026-11-16 17:05:00"),
            (11, "ORD20261115011", 4, "华南", 447.0, 3, 0, "正常签收", "2026-11-19 10:33:00"),
            (12, "ORD20261118012", 2, "华东", 378.0, 3, 0, "正常签收", "2026-11-22 12:18:00"),
            (13, "ORD20261120013", 6, "华东", 9999.0, 3, 0, "内部压测单", "2026-11-23 00:01:00"),
            (14, "ORD20261202014", 5, "西南", 538.0, 2, 0, "待签收", "2026-12-02 14:44:00"),
            (15, "ORD20261215015", 1, "华东", 229.0, 1, 0, "", "2026-12-26 20:10:00"),
            (16, "ORD20261218016", 2, "华东", 189.0, 3, 1, "重复下单已软删", "2026-11-25 09:00:00"),
        ]
        conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", orders_data)

        # Seed order_items
        items_data = [
            (1, 1, 2, 2, 229.0),
            (2, 2, 3, 1, 599.0),
            (3, 3, 5, 1, 459.0),
            (4, 4, 6, 2, 149.0),
            (5, 5, 3, 2, 599.0),
            (6, 6, 2, 2, 229.0),
            (7, 7, 3, 1, 599.0),
            (8, 8, 2, 1, 229.0),
            (9, 9, 3, 1, 599.0),
            (10, 10, 5, 2, 459.0),
            (11, 11, 6, 3, 149.0),
            (12, 12, 1, 2, 189.0),
            (13, 13, 3, 5, 599.0),
            (14, 14, 4, 2, 269.0),
            (15, 15, 2, 1, 229.0),
        ]
        conn.executemany("INSERT INTO order_items VALUES (?, ?, ?, ?, ?)", items_data)

        # Seed return_records — supplier 1 (沪盛精密电子, 华东) has 3 returns out of 6 item lines (~50% return rate!)
        returns_data = [
            (1, 7, 3, 1, 1, "左耳无声质量异常", "2026-11-10"),
            (2, 8, 2, 1, 1, "充电发热异常", "2026-11-13"),
            (3, 5, 3, 1, 1, "外壳刮花申请退换", "2026-11-15"),
            (4, 10, 5, 3, 1, "物流破损", "2026-11-19"),
        ]
        conn.executemany("INSERT INTO return_records VALUES (?, ?, ?, ?, ?, ?, ?)", returns_data)

        conn.commit()
    finally:
        conn.close()
    return target


def ensure_demo_workspace(system_db: SystemDB, sag2_engine=None) -> str:
    """Register demo SQLite DB, default zero-trust permissions, virtual FKs, and SAG2 docs."""
    demo_path = seed_demo_sqlite()
    existing = system_db.get_connection(DEMO_CONN_ID)
    if existing:
        return DEMO_CONN_ID

    system_db.upsert_connection(
        {
            "id": DEMO_CONN_ID,
            "name": "电商业务演示库 (SQLite)",
            "db_type": "sqlite",
            "env_tag": "DEV",
            "host": "local",
            "database_name": "demo_ecommerce",
            "file_path": str(demo_path),
            "options": {"description": "内置演示库：包含订单、供应商、退货、会员及敏感密钥表"},
        }
    )

    # Fine-grained default policies showcasing Zero-Trust & Column Masking
    system_db.set_table_permission(DEMO_CONN_ID, "sys_secrets", "NONE", [])
    system_db.set_table_permission(
        DEMO_CONN_ID,
        "users",
        "READ_DATA",
        [
            {"column_name": "password_hash", "policy": "BLOCK", "mask_type": "HASH", "reason": "密码哈希严禁进入 AI 上下文"},
            {"column_name": "phone", "policy": "MASK", "mask_type": "PHONE", "reason": "用户手机号脱敏"},
            {"column_name": "id_card", "policy": "MASK", "mask_type": "ID_CARD", "reason": "身份证号脱敏"},
            {"column_name": "email", "policy": "MASK", "mask_type": "EMAIL", "reason": "邮箱脱敏"},
            {"column_name": "real_name", "policy": "MASK", "mask_type": "NAME", "reason": "真实姓名脱敏"},
        ],
    )
    system_db.set_table_permission(
        DEMO_CONN_ID,
        "suppliers",
        "PROPOSE_WRITE",
        [
            {"column_name": "contact_phone", "policy": "MASK", "mask_type": "PHONE", "reason": "联系人手机号脱敏"},
        ],
    )
    system_db.set_table_permission(DEMO_CONN_ID, "products", "PROPOSE_WRITE", [])
    system_db.set_table_permission(DEMO_CONN_ID, "orders", "PROPOSE_WRITE", [])
    system_db.set_table_permission(DEMO_CONN_ID, "order_items", "READ_DATA", [])
    system_db.set_table_permission(DEMO_CONN_ID, "return_records", "READ_DATA", [])

    # Virtual foreign key (orders.buyer_id -> users.id is not declared as physical FK)
    system_db.add_virtual_relation(
        DEMO_CONN_ID,
        {
            "id": "rel_demo_orders_buyer",
            "source_table": "orders",
            "source_column": "buyer_id",
            "target_table": "users",
            "target_column": "id",
            "relation_type": "N:1",
            "description": "订单买家关联用户表（无物理外键，逻辑关联）",
        },
    )

    # Seed business rule Markdown docs for SAG2 multi-hop retrieval
    docs = [
        {
            "id": "doc_demo_gmv_rule",
            "connection_id": DEMO_CONN_ID,
            "title": "有效GMV与订单状态口径规范",
            "doc_type": "business_rule",
            "tags": ["GMV", "orders", "status", "口径"],
            "content": (
                "## 有效GMV计算口径\n"
                "统计有效GMV或成交金额时，必须满足以下过滤条件：\n"
                "1. 订单状态 `orders.status IN (2, 3)`（2=已支付，3=已完成）；\n"
                "2. 排除软删除记录 `orders.is_deleted = 0`；\n"
                "3. 关联 `users` 表排除内部测试账号 `users.is_internal_test = 0`。\n\n"
                "## 订单状态枚举值 (`orders.status`)\n"
                "- `1`：待支付（超过30天未支付可视为超时待关闭订单）\n"
                "- `2`：已支付\n"
                "- `3`：已完成\n"
                "- `4`：超时关闭\n"
                "- `5`：已退款\n"
            ),
        },
        {
            "id": "doc_demo_supplier_return",
            "connection_id": DEMO_CONN_ID,
            "title": "供应商退货率异常与待复核治理规则",
            "doc_type": "business_rule",
            "tags": ["供应商", "退货率", "suppliers", "return_records", "待复核"],
            "content": (
                "## 供应商退货率异常判定标准\n"
                "当某个区域的供应商月度退货率（计算方式：`return_records` 退货数量合计 ÷ `order_items` 关联 `products.supplier_id` 销售数量合计）**大于等于 20%** 且退货笔数 >= 2 时，判定为 **退货率异常高**。\n\n"
                "## 供应商审核状态枚举 (`suppliers.audit_status`)\n"
                "- `0`：已停用\n"
                "- `1`：正常合作\n"
                "- `2`：待复核（标记异常高退货率供应商时使用该状态，并在 `remark` 记录原因）\n\n"
                "## 变更安全要求\n"
                "修改供应商 `audit_status` 会影响采购派单与前端展示，必须先提交人工审核，确认受影响供应商清单后再执行。\n"
            ),
        },
        {
            "id": "doc_demo_security_policy",
            "connection_id": DEMO_CONN_ID,
            "title": "敏感数据保护与超时订单清理SOP",
            "doc_type": "dictionary",
            "tags": ["安全", "脱敏", "超时关闭", "orders", "users"],
            "content": (
                "## 超时未支付订单关闭SOP\n"
                "对于 `orders.created_at < '2026-11-01'` 且 `orders.status = 1`（待支付）且 `is_deleted = 0` 的历史未支付订单，"
                "可提议批量将 `status` 更新为 `4`（超时关闭），并填写 `remark = '超时自动关闭'`。\n\n"
                "## 敏感字段保护说明\n"
                "`sys_secrets` 为核心密钥表，禁止 AI 访问；`users.password_hash` 为密码哈希，禁止 AI 读取；"
                "`phone`、`id_card`、`email`、`real_name` 仅允许脱敏后进入大模型上下文。\n"
            ),
        },
    ]
    for doc in docs:
        system_db.upsert_knowledge_doc(doc)

    system_db.append_audit_log(
        actor="system",
        action="DEMO_WORKSPACE_SEEDED",
        outcome="SUCCESS",
        target=DEMO_CONN_ID,
        connection_id=DEMO_CONN_ID,
        detail={"tables": 7, "docs": len(docs)},
    )

    if sag2_engine is not None:
        try:
            sag2_engine.sync_connection_knowledge(DEMO_CONN_ID)
        except Exception:
            pass
    return DEMO_CONN_ID
