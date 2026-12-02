# Wave 4 任务包：全量集成、升级演练与发版封板（4 包）

> 所属手册：[v0.1.1 任务包总控手册](README.md) · 全部 Wave 1–3 任务包合入且通过单元测试后，方可进入本批收口。

---

## `TP-4.1`：模块开关、全 MCP `_case_guard` 反射审计、CLI 与 OpenAPI/TS 对齐

- **推荐执行器**：Executor
- **前置依赖**：Wave 3 全部合入
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/modules.py`、`backend/src/legal_workbench/mcp_server.py`、`backend/src/legal_workbench/cli.py`
  - `docs/openapi.json`、`frontend/src/api/types.ts`、`frontend/src/api/endpoints.ts`、`frontend/src/modules.tsx`
  - `backend/tests/test_modular_phase1.py`、`backend/tests/test_agent_access_gate.py`、`backend/tests/test_protocol.py`
- **精确规格与边界**：
  1. 确认所有 Wave 2–3 新增路由与 MCP 工具均已映射进 `modules.py` 与 `mcp_server.py` 的 `TOOL_MODULES`（新增或复用既有域开关），关闭模块时 HTTP 返回 404 且 MCP 不注册该工具。
  2. 运行全量 MCP 反射审计：**全部带 `case_id` 的工具**在 `deny_all` 与非授权 `allowlist` 下 100% 返回 `forbidden`，且 `_enforce_case_fence()` 零豁免通过；不暴露任何授权写工具。
  3. 导出最新 `docs/openapi.json`，重生成 `frontend/src/api/types.ts` 并确认前后端零手工类型漂移。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_protocol.py tests/test_modular_phase1.py tests/test_agent_access_gate.py tests/test_cli_mcp.py
  cd frontend && npx tsc --noEmit && npm run build
  ```

---

## `TP-4.2`：全仓版本清单升至 `0.1.1` 与卫生门禁校验

- **推荐执行器**：Hermes (`legal_deepseek`)
- **前置依赖**：`TP-4.1`
- **允许改动文件白名单**：
  - `backend/pyproject.toml`
  - `frontend/package.json`（及 `frontend/package-lock.json` 顶部 version 如需同步）
  - `plugins/plainfolio/plugin.json`
  - `.agents/plugins/marketplace.json`
  - `backend/src/legal_workbench/desktop_launcher.py`（仅 `APP_VERSION` 常量）
  - `packages/plainfolio-dossier/pyproject.toml`、`packages/plainfolio-parse/pyproject.toml`、`plugins/plainfolio-dossier/plugin.json`、`plugins/plainfolio-parse/plugin.json`、`plugins/plainfolio-legal-sops/plugin.json`（核对是否需要同步）
- **禁止触碰黑名单**：`backend/src/legal_workbench/` 除 `desktop_launcher.py` 以外的所有业务逻辑、`migrations/`
- **精确规格与边界**：
  - 统一将 `test_repo_hygiene.py::test_package_versions_stay_in_sync` 检查的全部版本号从 `0.1.0` 升级至 `0.1.1`，并同步运行 `uv lock --check`（如需更新 `uv.lock` 本地包版本号则上报转 Executor）。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_repo_hygiene.py tests/test_plugin_package.py
  ```
- **熔断条件**：改动了 `APP_VERSION` 以外的 `desktop_launcher.py` 代码，或 `test_repo_hygiene.py` 失败 2 次。

---

## `TP-4.3`：全量回归、`0009→0012` 升级演练、Chromium 实机与独立双审

- **推荐执行器**：Executor + `research`/独立审查子代理 + `browser` 子代理
- **前置依赖**：`TP-4.2`
- **精确规格与边界**：
  1. **后端与独立包全量回归**（真实 PostgreSQL 18）：`pytest -q`（全过，零新增跳过）＋ 隔离 `plainfolio-dossier` / `plainfolio-parse` 测试。
  2. **前端全量与构建**：`npm test -- --run`、`npx tsc --noEmit`、`npm run build`。
  3. **备份与 `0009 → 0012 → 0009` 隔离升级演练**：先备份并校验，在独立演练库从 `0009_case_metadata` 升级至 `0012_bbox_review_workbench`，复跑 `scripts/rehearse_backup_restore.py` 与 `check-consistency`。
  4. **隔离环境浏览器实机验收**（`browser` 子代理）：使用 `TEST-ONLY` 合成案卷在隔离库与端口验收统一待复核收件箱、文书 Diff、多轨时间线、证据—事实二维矩阵、争点攻防树、原件框选、覆盖度底稿与左右分屏核对工作台，留存截图证据。
  5. **高风险双路独立审查**：安排独立子代理审查 `0010`–`0012` 迁移、CAS 事务、`_case_guard` 围栏与覆盖度单向隔离不变量，修复全部中高风险问题后复核闭环。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q
  cd frontend && npm test -- --run && npx tsc --noEmit && npm run build
  ```

---

## `TP-4.4`：封板核对单刷新 L0/L1/`CHANGELOG.md` 与变更单归档

- **推荐执行器**：Executor
- **前置依赖**：`TP-4.3` 全部通过（且按用户决定完成本机正式环境升级前备份与迁移）
- **允许改动文件白名单**：
  - `docs/changes/20261202-v0.1.1-全量演进与任务包.md`（封板后迁入 `docs/archive/changes/`）
  - `docs/NEXT_STEPS.md`、`CHANGELOG.md`、`README.md`
  - `docs/ARCHITECTURE.md`、`docs/SCHEMA.md`、`docs/API.md`、`docs/AGENT.md`、`docs/TEST_REPORT.md`、`docs/REUSE.md`
  - `docs/reports/`（只读验收报告）
- **精确规格与边界**：严格执行 [AGENTS.md](../../../AGENTS.md) 规定的 6 步封板与正式应用核对单：
  1. 封板 `v0.1.1` 变更单（如有未完成项显式切回 `NEXT_STEPS.md`）；
  2. 刷新 `NEXT_STEPS.md` 顶部基线（`v0.1.1` + `0012_bbox_review_workbench`）与活跃变更表；
  3. 追加 `CHANGELOG.md` 交付与应用记录（写明迁移链 `0009→0012` 与升级前备份路径）；
  4. 同步刷新全部 L1 契约文档及其基线标识；
  5. 落盘详细实测与审查报告至 `docs/reports/`（不在已追踪文档中用 Markdown 链接指向）；
  6. 归档变更单至 `docs/archive/changes/` 并修正全部活跃相对链接，最终跑通 `test_repo_hygiene.py`。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_repo_hygiene.py
  ```
