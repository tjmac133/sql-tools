# sql-tools

AI 原生桌面数据库工作台：**类 Navicat 管理体验 + 大模型 Copilot + Zleap SAG2 去向量化多跳知识检索 + 库/表/列细粒度授权脱敏 + 变更预演与强制人工审核**。

架构设计与安全规范详见 [docs/architecture.md](docs/architecture.md)。

---

## 核心特性

1. **多源数据库统一接入**：支持 **SQLite、MySQL/MariaDB、PostgreSQL、Oracle（Thin Mode）、SQL Server、MongoDB、Redis**。内置开箱即用的电商演示数据库（`demo_ecommerce.sqlite`），启动即可体验全部功能。
2. **默认零信任与细粒度授权脱敏**：
   - 对象级四级权限：`NONE` / `METADATA_ONLY` / `READ_DATA` / `PROPOSE_WRITE`。
   - 列级策略：`PLAIN` / `MASK`（手机号、身份证、邮箱、姓名、金额等本地动态脱敏）/ `BLOCK`（彻底拦截禁止 AI 读取）。
   - `sqlglot` 多方言 AST 网关（豁免 CTE 别名、拦截越权与危险函数、强制 `LIMIT`）与 NoSQL 读写隔离。
3. **Zleap SAG2 多跳知识引擎**：
   - 零外部向量库依赖，内置 SQLite FTS5 BM25 + 中英混合/SQL 标识符分词 + 实体-关系多跳扩展（动态兼容 `zleap-sag` SDK 与外部 SAG2 服务）。
   - 仅索引已授权表结构（剔除 `BLOCK` 列）、虚拟外键、枚举字典、业务口径 Markdown 文档与已审核 SQL。
4. **变更预演、效果说明与强制人工审核**：
   - AI 无直接写库权限，所有修改生成提案进入审批中心。
   - **确定性预演**：精确影响行数、逐行单元格 **Before vs. After Diff**、风险评级（`LOW` / `MEDIUM` / `HIGH` / `CRITICAL`）、DDL 静态锁风险分析、Redis `TTL` 丢失提醒。
   - **《修改后业务效果说明》**：基于预演数据与 SAG2 口径生成清晰易懂的业务影响说明。
   - **事务漂移熔断与一键回滚**：批准执行时若实际影响行数与预演不符，自动 `ROLLBACK`；提交后保留前置快照与逆向回滚脚本支持一键回滚。

---

## 快速启动（支持 macOS & Windows）

### 方式一：本地开发一键启动（无需 Rust）

**macOS / Linux：**
```bash
chmod +x scripts/dev.sh
./scripts/dev.sh
```

**Windows（PowerShell 或双击 `scripts\dev.bat`）：**
```powershell
.\scripts\dev.ps1
# 或直接双击 / 运行：
scripts\dev.bat
```

脚本会自动检测 Python 3 与 Node.js（>= 18），初始化 `engine/.venv` 并启动 Python FastAPI 核心引擎（`http://127.0.0.1:18765`）与 React 桌面工作台（`http://localhost:5173`）。

### 方式二：打包原生桌面客户端（macOS `.dmg`/`.app` & Windows `.exe`/`.msi`）

`src-tauri/` 已完整适配 **macOS** 与 **Windows** 双平台：
- **凭据加密**：macOS 原生 Keychain（`security`），Windows 原生 CurrentUser DPAPI（`keychain.rs`）。
- **无黑框 Sidecar**：Windows 启动 Python 引擎自动附加 `CREATE_NO_WINDOW`，并通过 `SQL_TOOLS_DATA_DIR` 将数据持久化至系统 `AppData` / `Application Support`。
- **独立引擎打包**：
  - macOS：`./scripts/build-sidecar.sh` → 生成 `src-tauri/binaries/sql-tools-engine`
  - Windows：`.\scripts\build-sidecar.ps1` → 生成 `src-tauri\binaries\sql-tools-engine.exe`
- **Tauri 桌面打包**（需安装 Rust）：`npx @tauri-apps/cli build`（或通过 `.github/workflows/build-desktop.yml` 自动构建 macOS + Windows 双端安装包）。

---

## 测试与构建验证

```bash
# 运行后端核心安全、SAG2、预演、漂移熔断与回滚测试
engine/.venv/bin/pytest engine/tests -v

# 前端类型检查与生产构建
npm run typecheck && npm run build
```

---

## 目录结构

```text
sql-tools/
├── docs/architecture.md       # 完整产品与技术架构设计规范
├── engine/                    # Python FastAPI 本地核心引擎
│   ├── app/
│   │   ├── api/               # (保留扩展)
│   │   ├── agent/             # AI Copilot Agent (OpenAI 兼容 + 本地智能规划兜底)
│   │   ├── connectors/        # 七大数据库统一连接器
│   │   ├── demo/              # 开箱即用电商演示库与业务口径文档种子
│   │   ├── knowledge/         # Zleap SAG2 多跳知识引擎
│   │   ├── review/            # Dry-Run 预演、效果说明、漂移熔断与回滚引擎
│   │   ├── security/          # SQLGuard / NoSQLGuard / Masker 脱敏器
│   │   ├── store/             # 本地 SQLite 治理存储
│   │   ├── main.py            # FastAPI 路由入口
│   │   └── models.py          # Pydantic v2 数据模型
│   └── tests/                 # pytest 自动化验证套件
├── src/                       # React + TypeScript 桌面工作台 UI
├── src-tauri/                 # Tauri v2 Rust 宿主层
└── scripts/dev.sh             # 一键启动脚本
```

---

## 开源协议

本项目基于 [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) 开源协议发布。您可以自由使用、修改、分发本软件（包括用于商业用途），但需遵守 Apache 2.0 协议中的版权声明与许可条款。

---

## 免责声明

1. **按“现状”提供**：本软件及配套工具按“现状”（AS IS）提供，不附带任何形式的明示或暗示担保（包括但不限于适销性、特定用途适用性及非侵权担保）。
2. **数据与生产环境风险**：尽管本软件内置了只读隔离、字段脱敏、变更预演、行数漂移熔断及人工审核机制，但在连接或操作数据库（尤其是生产环境 `PROD`）时，使用者仍须自行核对 SQL/NoSQL 语句并做好数据备份。因使用、误操作、AI 生成内容偏差或第三方数据库驱动/大模型服务异常所导致的任何直接或间接数据丢失、业务中断或经济损失，项目作者及贡献者均不承担任何法律或赔偿责任。
3. **第三方模型与数据合规**：当用户配置外部大模型（LLM）接口时，相关请求将发送至用户自行指定的第三方服务商。请使用者自行评估数据安全与合规要求，合理配置表/列级权限（`NONE` / `METADATA_ONLY` / `MASK` / `BLOCK`），避免敏感或受监管数据外泄。
4. **合规使用**：请仅在获得合法授权的数据库环境中使用本工具，严禁将其用于任何未经授权的数据访问、探测或其他违法违规用途。
