# `sql-tools` 产品与技术架构设计规范

> **定位**：面向研发、DBA 与数据分析师的 AI 原生桌面数据库工作台——融合 **Navicat 核心数据库管理体验**、**Zleap SAG2 去向量化多跳知识检索**、**库/表/列细粒度授权与动态脱敏**，以及 **“变更预演 + 修改后业务效果说明 + 强制人工审核 + 行数漂移熔断 + 一键快照回滚”** 的安全闭环。

---

## 一、 三大核心安全铁律

1. **默认零信任，显式授权可见**
   - 新接入数据库连接对大模型默认权限为 `NONE`（完全不可见）。
   - 未经用户在权限矩阵显式授权的库、表、集合或字段，既**不会进入 SAG2 知识索引**，也会在本地 SQL / NoSQL 网关层被物理阻断。
   - 被标记为 `MASK` 的敏感列（手机号、身份证、邮箱、姓名等）在本地完成动态脱敏后才会进入大模型上下文；`BLOCK` 列（如 `password_hash`、`secret`）在查询 AST 层直接禁止读取。
2. **读写物理隔离，AI 零直写权限**
   - AI Copilot Agent 仅暴露三个受控工具：`search_sag2_knowledge`、`execute_authorized_readonly_query`、`propose_data_modification`。
   - 系统代码层面**不向 Agent 暴露任何直接执行写操作（DML / DDL / NoSQL 写命令）的接口**。
3. **先确定性预演，后业务化解读，人工审批方可执行**
   - 所有修改操作必须由本地 `DryRunEngine` 先算出**精确影响行数、变更前后逐行单元格 Diff（Before vs. After）、执行计划/索引命中、锁表与外键风险、逆向回滚脚本**。
   - 结合预演事实与 SAG2 业务口径文档生成通俗准确的**《修改后业务效果说明》**。
   - 必须经人工在审批面板点击批准（`HIGH` / `CRITICAL` 操作需二次确认）后方可在事务内受控执行；若执行期实际影响行数与预演结果发生漂移，自动 `ROLLBACK` 熔断中止。

---

## 二、 总体架构（Tauri v2 + React + Python Sidecar）

```text
+-----------------------------------------------------------------------------------+
|                        Desktop Client UI (Tauri v2 WebView)                       |
|  React + TypeScript + Tailwind CSS + Zero-CDN SQL Editor + Virtual Data Grid      |
|  + Permission Matrix + SAG2 Multi-Hop Playground + Mutation Review Diff Center    |
+-----------------------------------------+-----------------------------------------+
                                          | Local HTTP/JSON (127.0.0.1:18765)
+-----------------------------------------v-----------------------------------------+
|                    Tauri v2 Rust Host Core (src-tauri/)                           |
|  - OS 原生钥匙串凭据管理 (macOS Keychain / Windows Credential / Secret Service)   |
|  - Python Sidecar 进程生命周期管理与健康检查                                      |
+-----------------------------------------+-----------------------------------------+
                                          |
+-----------------------------------------v-----------------------------------------+
|                 Local Core Engine (Python FastAPI, engine/)                       |
|                                                                                   |
|  +----------------------+  +------------------------+  +-----------------------+  |
|  |   AI Copilot Agent   |  |  Zleap SAG2 知识引擎    |  |  变更预演与审批工作流  |  |
|  | - OpenAI 兼容 / Ollama|  | - 可选桥接 zleap-sag    |  | - AST 前置快照查询    |  |
|  | - 受控只读/提案工具   |  | - SQLite FTS5 BM25     |  | - Before/After Diff   |  |
|  | - 本地智能兜底规划器  |  | - 实体-关系多跳扩展     |  | - 漂移熔断与一键回滚  |  |
|  +----------+-----------+  +-----------+------------+  +-----------+-----------+  |
|             |                          |                           |              |
|  +----------v--------------------------v---------------------------v-----------+  |
|  |           Security & Governance Gateway (授权拦截与动态脱敏网关)             |  |
|  |  - SQLGuard (sqlglot 多方言 AST 解析、CTE 豁免、越权/危险函数阻断、LIMIT注入) |  |
|  |  - NoSQLGuard (MongoDB 管线写阶段检测 / Redis ACL 命令分类)                  |  |
|  |  - Masker (PHONE / ID_CARD / EMAIL / NAME / AMOUNT / HASH 本地动态脱敏)     |  |
|  +--------------------------------------+--------------------------------------+  |
|                                         |                                         |
|  +--------------------------------------v--------------------------------------+  |
|  |             Unified Multi-DB Connector Layer (七大数据库适配层)              |  |
|  |  SQLite | MySQL/MariaDB | PostgreSQL | Oracle (Thin) | SQL Server | Mongo | Redis|
|  +-----------------------------------------------------------------------------+  |
+-----------------------------------------------------------------------------------+
```

---

## 三、 七大数据库连接器规范

统一抽象 `BaseConnector`，提供：`test_connection`、`list_objects`、`get_object_schema`、`browse_data`、`profile_object`、`execute_readonly`、`explain_query`、`execute_mutation_in_transaction`。

| 数据库 | 驱动 / 模式 | 元数据与执行计划 | 事务与变更预演 |
| :--- | :--- | :--- | :--- |
| **SQLite** | `sqlite3` (内置 3.51+, FTS5) | `PRAGMA table_info/index_list/foreign_key_list`、`EXPLAIN QUERY PLAN` | 原生事务 + 行数漂移校验自动 `ROLLBACK` |
| **MySQL / MariaDB** | `pymysql` (纯 Python) | `INFORMATION_SCHEMA`、`SHOW CREATE TABLE`、`EXPLAIN` | DML 事务预演；DDL 仅做静态风险评估（防隐式提交） |
| **PostgreSQL** | `psycopg2` / `pg8000` 自动适配 | `information_schema`、`EXPLAIN (FORMAT JSON)` | 原生事务 + 行数漂移熔断 |
| **Oracle** | `oracledb` (Thin Mode 免客户端) | `USER_TABLES` / `USER_TAB_COLUMNS`、`EXPLAIN PLAN` | DML 事务控制；DDL 静态分析 |
| **SQL Server** | 懒加载 `pymssql` / `pyodbc` | `INFORMATION_SCHEMA`、`TOP` 分页 | T-SQL 事务控制与缺失驱动清晰提示 |
| **MongoDB** | `pymongo` | 集合采样推导字段类型分布、`find` / 只读 `aggregate` | 内存模拟 `$set`/`$inc`/`$unset` 生成 JSON Diff |
| **Redis** | `redis` | `SCAN` 前缀分组、`TYPE` + `TTL` + 值检查 | 变更前快照 + `KEEPTTL` 过期时间丢失副作用告警 |

---

## 四、 四级权限与列级脱敏矩阵

### 1. 对象级权限（Connection -> Table / Collection / Key Prefix）
| 权限级别 | Schema 对 AI 可见 | 允许 AI 读数据 | 允许 AI 提交变更提案 | 适用场景 |
| :--- | :---: | :---: | :---: | :--- |
| `NONE`（默认） | 否 | 否 | 否 | 核心机密表（如 `sys_secrets`）、未纳管库 |
| `METADATA_ONLY` | 是 | 否 | 否 | 仅辅助写 SQL，禁止读取行数据 |
| `READ_DATA` | 是 | 是（强制 `LIMIT`） | 否 | 生产报表、数据分析、排障 |
| `PROPOSE_WRITE` | 是 | 是 | 是（**强制人工审核**） | 数据订正、状态修复、业务运维 |

### 2. 列级策略（Column Policy）
- `PLAIN`：明文可见（普通业务状态、ID、金额等）。
- `MASK`：本地脱敏后传给 AI（支持 `PHONE`、`ID_CARD`、`EMAIL`、`NAME`、`AMOUNT`、`HASH`、`PARTIAL`）。
- `BLOCK`：严格禁止 AI 读取（如 `password_hash`、`salt`、`access_token`）；在 Schema 卡片、SAG2 索引和查询结果中均被剥离/拦截。

### 3. `SQLGuard` AST 校验要点
- 使用 `sqlglot` 按数据库方言解析语法树。
- 提取物理表名时**自动豁免 CTE 别名**（`WITH tmp AS (...) SELECT * FROM tmp` 不会误报越权）。
- 阻断危险函数与文件读写子句（`INTO OUTFILE`、`LOAD_FILE`、`pg_read_file`、`xp_cmdshell`）。
- `AI_READ` 模式拒绝所有非 `SELECT` 语句并自动注入安全 `LIMIT`。

---

## 五、 Zleap SAG2 多跳知识引擎

1. **双后端架构**：
   - 运行环境若安装 `zleap-sag`（Python >= 3.11）或配置 `SAG2_ENDPOINT`，可无缝桥接外部 SAG2 服务。
   - 默认零依赖开箱即用：内置 **SQLite FTS5 BM25 + 实体-关系多跳扩展引擎**（`engine/data/sag2_index.db`），无需向量数据库或 GPU。
2. **中英混合分词（`tokenize_for_fts5`）**：
   - 对英文/SQL 标识符同时保留完整 `snake_case`（如 `return_records`）和拆分词根（`return`、`records`）。
   - 对中文文本生成单字与双字重叠 Bigram（如 `"华东区"` → `"华 东 区 华东 东区"`），确保 FTS5 BM25 对中文口径和表结构的高召回率。
3. **四类受控知识源**：
   - 已授权表 Schema 卡片（自动剔除 `NONE` 表与 `BLOCK` 列）。
   - 隐式逻辑外键（`virtual_relations`）与枚举字典。
   - 业务口径与指标计算 Markdown 文档。
   - 已人工审核通过的历史 SQL 变更经验。
4. **多跳检索链路（Hop 1 → Entities → Hop 2）**：
   - **Hop 1**：BM25 词法粗筛命中业务规则或主表文档（经决策评分过滤）。
   - **Hop 2**：从高分证据抽取激活实体，顺着外键和虚拟关系图扩展关联表 Schema 与枚举规则，输出完整证据链（`hops`、`evidence_chunks`、`activated_entities`、`latency_ms`）。

---

## 六、 变更预演、效果说明与强制人工审核状态机

```text
[AI 或人工发起修改提案]
         │
         ▼
[1. 权限与语法静态校验] ──(越权/危险语法)──> 阻断并返回明确原因
         │
         ▼
[2. 本地确定性预演 (Dry-Run)]
   ├─ 关系型 DML：AST 改写 COUNT(*) 与投影查询 → 精确受影响行数 + Before/After Diff (最多 50 行)
   ├─ 关系型 DDL：静态元数据 + 外键/视图依赖 + 锁风险评估（绝不触发隐式提交）
   ├─ MongoDB：count_documents + 内存模拟更新生成 JSON Diff
   ├─ Redis：快照 TYPE / TTL / 旧值 + TTL 丢失副作用告警
   └─ 预生成逆向回滚脚本 (PK 级 rollback_sql) 与前置快照 (最多 500 行)
         │
         ▼
[3. 生成《修改后业务效果说明》与风险评级 (LOW / MEDIUM / HIGH / CRITICAL)]
         │
         ▼
[4. 挂起等待人工审核 (PENDING_REVIEW)]
   ├─ 驳回 (REJECTED)
   └─ 批准 (需二次确认 HIGH/CRITICAL)
         │
         ▼
[5. 事务受控执行 + 行数漂移熔断]
   ├─ 实际受影响行数 != 预演行数 → 自动 ROLLBACK → DRIFT_ABORTED
   └─ 校验通过 → COMMIT → APPROVED_EXECUTED → 写入审计日志 → 支持一键回滚 (ROLLED_BACK)
```

---

## 七、 REST API 契约（`127.0.0.1:18765`）

- `GET /api/health`
- `GET/POST /api/connections`, `POST /api/connections/test`, `DELETE /api/connections/{id}`
- `GET /api/connections/{id}/objects`, `.../objects/{name}/schema`, `.../data`, `.../profile`
- `POST /api/connections/{id}/query`（支持 `HUMAN_READ` 与 `AI_PREVIEW_MASKED` 模式及 `explain`）
- `GET/PUT /api/connections/{id}/permissions`, `POST /api/connections/{id}/permissions/auto-detect`
- `GET/POST /api/connections/{id}/relations`, `DELETE /api/relations/{rel_id}`
- `GET/POST /api/knowledge/docs`, `DELETE /api/knowledge/docs/{doc_id}`, `POST /api/knowledge/sync/{conn_id}`, `POST /api/knowledge/search`
- `POST /api/reviews/propose`, `GET /api/reviews`, `GET /api/reviews/{id}`, `POST /api/reviews/{id}/approve`, `POST /api/reviews/{id}/reject`, `POST /api/reviews/{id}/rollback`
- `GET /api/audit-logs`
- `GET/PUT /api/settings/llm`
- `POST /api/copilot/chat`

---

## 八、 四阶段演进路线

- **Phase 1（当前已落地）**：核心底座、SQLite Demo 电商库、七大连接器框架与 SQLite/MySQL/PG/Oracle/Mongo/Redis 驱动、权限矩阵 + 动态脱敏、SAG2 FTS5 多跳知识引擎、变更预演 Diff + 效果说明 + 人工审核 + 漂移熔断 + 一键回滚、Tauri v2 宿主 + React 桌面工作台。
- **Phase 2**：生产级异构数据迁移与结构同步（DDL Diff & 数据同步向导）、完整 MongoDB 聚合管道构建器与 Redis Pub/Sub 面板。
- **Phase 3**：基于 React Flow 的交互式 ER 画布、多格式导入导出（Excel/CSV/JSON/PDF 数据字典）、BI 仪表盘。
- **Phase 4**：SSH/HTTP 隧道 UI、OS 钥匙串全量对接、Python Sidecar 打包为独立可执行文件实现全平台一键安装。
