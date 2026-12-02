# Wave 2 任务包：零迁移高价值增量与横向视图（17 包）

> 所属手册：[v0.1.1 任务包总控手册](README.md) · 本批全部不新增数据库迁移，主要通过只读组合查询、纯函数算法包、前端独立视图与 Skill 层规则扩展交付高价值功能。
> 原则：所有纯函数包（`A` 包）优先派发给 **Hermes (`legal_deepseek`)** 在独立 worktree 中完成并通过单测；随后由 **Executor** 接手 `B` 包完成路由、MCP 硬围栏与复杂交互集成。

---

## `TP-2.1A`：统一 Agent 待复核收件箱——后端只读聚合服务与 API

- **推荐执行器**：Executor
- **前置依赖**：Wave 1 完成
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/inbox.py`（新增共享只读聚合服务）
  - `backend/src/legal_workbench/schemas.py`
  - `backend/src/legal_workbench/api/cases.py`（或新增 `api/inbox.py` 并在 `api/__init__.py` 注册）
  - `backend/src/legal_workbench/mcp_server.py`（如需暴露只读汇总 `list_pending_reviews`，必须加 `@_case_guard`）
  - `backend/tests/test_review_inbox.py`
- **禁止触碰黑名单**：`migrations/`、`models.py`
- **精确规格与边界**：
  - 按案件（单案 `GET /api/v1/cases/{case_id}/review-inbox`）只读聚合 6 类待确认/待复核对象：
    1. 未复核标注（`annotations`）；
    2. 待审核分析版本（`analysis_versions` `review_status == 'pending'`）；
    3. 办案进度待确认变更（`progress_changes` `review_state == 'pending'`）；
    4. 关系图待确认变更（`graph_changes` `review_state == 'pending'`）；
    5. 证据目录待确认条目/绑定/变更（`evidence_changes` `review_state == 'pending'`）；
    6. 诉请金额待确认变更（`claim_changes` `review_state == 'pending'`）。
  - 返回统一紧凑条目列表（`domain`、`item_id`、`title`、`summary`、`created_at`、`actor`、`source_ref` 可选、`deep_link`），支持按 `domain` 过滤与分页；写确认/退回仍严格复用各域原有带 CAS 与人工-only 校验的接口，不另造旁路写接口。
  - 注意配合模块开关：仅返回 `enabled_modules` 内启用域的条目。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_review_inbox.py tests/test_agent_access_gate.py
  ```

## `TP-2.1B`：统一 Agent 待复核收件箱——前端紧凑列表与原文对照

- **推荐执行器**：Executor
- **前置依赖**：`TP-2.1A`
- **允许改动文件白名单**：
  - `frontend/src/components/ReviewInboxDrawer.tsx`（或 `frontend/src/pages/CaseReviewInboxPage.tsx`）
  - `frontend/src/components/CaseNavBar.tsx`
  - `frontend/src/App.tsx`
  - `frontend/src/api/endpoints.ts`、`frontend/src/api/types.ts`（先更新 `docs/openapi.json`）
  - `frontend/src/components/ReviewInbox.test.tsx`
- **禁止触碰黑名单**：`backend/migrations/`
- **精确规格与边界**：
  - 遵循 [20261122 契约 D4](../../decisions/20261122-图表程序化与对外引用契约.md)：采用**紧凑列表 + 右侧 `SourcePreview` 原文对照预览**，不做大卡片看板墙。
  - 在列表中直接调用各域已有确认/退回接口（带 `expected_revision` / `expected_seq`），已归档案件下隐藏/禁用写确认按钮；支持顶部红点/待审数量角标。
- **验收命令**：
  ```sh
  cd frontend && npx vitest run src/components/ReviewInbox.test.tsx && npx tsc --noEmit
  ```

---

## `TP-2.2`：Skill 层《阅卷取舍说明》与二次盲审/对抗复核规程

- **推荐执行器**：Hermes (`legal_deepseek`)
- **前置依赖**：无
- **允许改动文件白名单**：
  - `.agents/skills/legal-workbench-cli/SKILL.md`
  - `plugins/plainfolio/skills/plainfolio-workbench/SKILL.md`
  - `plugins/plainfolio/skills/chart-substantive-review/SKILL.md`
  - `.agents/skills/chart-substantive-review/SKILL.md`
  - `backend/tests/test_plugin_package.py`
- **禁止触碰黑名单**：`backend/src/`、除上述 Skill 外的插件清单
- **精确规格与边界**：
  - 按 [20261130 决策记录](../../decisions/20261130-Agent阅卷核对与覆盖度留痕原则.md) 的 P2 与 P4，在不改代码的前提下在业务 Skill 中增加两条可操作规程：
    1. **交付必附《阅卷范围与取舍说明》**：要求 Agent 输出法律关系、诉请方案或办案思路时，附紧凑三栏清单（已采用 / 读后未采用及简短理由 / 明确跳过的材料类别及理由）；核心契约/诉辩状/生效裁判文书须读全文，流水发票继续走检索与脚本。
    2. **二次核查盲审与对抗视角**：当律师要求复核遗漏时，严禁将前任“不采用借口”作为过滤依据；应独立面向干净原卷重新核查，并优先以对方代理律师对抗视角排查反证与程序硬伤。
  - **严格保持镜像一致性**：`plugins/plainfolio/skills/chart-substantive-review/SKILL.md` 必须与 `.agents/skills/chart-substantive-review/SKILL.md` 逐字相同（`test_plugin_package.py` 硬断言），且保留所有原有「授权前置与硬围栏纪律」段落一字不删。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_plugin_package.py
  ```
- **熔断条件**：镜像文件出现哪怕 1 个字节不一致或误删了授权前置段落，2 次不过即转 Executor。

---

## `TP-2.3A`：`P2-H7` 多版本文书 Diff 纯函数与单元测试

- **推荐执行器**：Hermes (`legal_deepseek`)
- **前置依赖**：无
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/text_diff.py`（新增纯函数模块，仅依赖 Python 标准库 `difflib`）
  - `backend/tests/test_text_diff.py`
- **禁止触碰黑名单**：其他任何 `backend/src/` 文件
- **精确规格与边界**：
  - 输入：`left_segments: Sequence[tuple[str, str]]`（`(unit_label, text)`）与 `right_segments: Sequence[tuple[str, str]]`。
  - 输出：结构化行级/段级 Diff 数据结构（`op: "equal" | "insert" | "delete" | "replace"`、`left_label`、`right_label`、`left_text`、`right_text`、`inline_spans`），附统计摘要（`added_lines`、`deleted_lines`、`changed_blocks`）。
  - 边界测试：完全一致、空文档、中英文混排换行、大文本（5000 段性能 < 1s）、不修改输入列表。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_text_diff.py
  ```
- **熔断条件**：引入外部第三方依赖或改动白名单外文件。

## `TP-2.3B`：`P2-H7` 文书视觉 Diff API 与双栏红绿对照前端

- **推荐执行器**：Executor
- **前置依赖**：`TP-2.3A`
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/materials.py`
  - `backend/src/legal_workbench/api/materials.py`
  - `backend/src/legal_workbench/schemas.py`
  - `frontend/src/components/MaterialVersionDiffDialog.tsx`
  - `frontend/src/components/MaterialDetail.tsx`
  - `frontend/src/components/MaterialVersionDiff.test.tsx`
- **精确规格与边界**：
  - 在同案同材料（或同案任意两份 `file_versions`）之间，只读读取各自的 `active_parse_run_id`（若无则最近一次完整 run）的 `segments` 文本，调用 `text_diff.py` 返回结构化对照。
  - 前端在材料详情页提供「版本对比」入口，展示双栏红绿高亮对照视图（仅变更块/全文切换），带导出对比摘要功能；严禁跨案对比。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_materials.py tests/test_api.py
  cd frontend && npx vitest run src/components/MaterialVersionDiff.test.tsx && npx tsc --noEmit
  ```

---

## `TP-2.4A`：`P2-H2` 资金流向净流向与环路识别纯函数

- **推荐执行器**：Hermes (`legal_deepseek`)
- **前置依赖**：无
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/fund_flow.py`（新增纯函数模块，使用 `Decimal` / 整数分）
  - `backend/tests/test_fund_flow.py`
- **禁止触碰黑名单**：`graph.py`、`models.py`、其他模块
- **精确规格与边界**：
  - 输入：只读列表 `edges`（含 `from_id`、`to_id`、`amount_cents: int | None`、`currency: str | None`、`relation_type`、`credibility`、`occurred_on`）。
  - 核心计算（严格按币种分桶，绝不跨币种相加）：
    1. 仅处理 `fund_flow` 类边；
    2. 合并同向/双向流向，计算每个主体的总流入、总流出与**净流入/净流出**；
    3. 基于有向图 DFS 检测**资金环状回流路径**（如 `A→B→C→A`），按最小链路权重标出潜在过桥/回流环；
    4. 缺失金额或无币种边单独归入 `unpriced_edges` / `unknown_currency`，不强行当 0 混入汇总。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_fund_flow.py
  ```
- **熔断条件**：出现浮点数金额计算或跨币种直接相加。

## `TP-2.4B`：`P2-H2` 资金流向专项图视图与 D1/D2/D3 导出

- **推荐执行器**：Executor
- **前置依赖**：`TP-2.4A`
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/graph.py`、`backend/src/legal_workbench/api/graph.py`
  - `frontend/src/graph/FundFlowView.tsx`
  - `frontend/src/graph/CaseGraphPage.tsx`
  - `frontend/src/graph/exportSvg.ts`
  - `frontend/src/graph/FundFlowView.test.tsx`
- **精确规格与边界**：
  - 复用 `case_entities` 与 `fund_flow` 边，在关系图工作区增加「资金流向专项」子视图：按金额分币种线宽编码展示有向资金流，高亮净流向与回流环，支持复用 D1 一源三态导出与 `SourcePreview` 出处联动。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_graph.py tests/test_chart_export.py
  cd frontend && npx vitest run src/graph/FundFlowView.test.tsx src/graph/exportSvg.test.ts
  ```

---

## `TP-2.5A`：`P2-H8` 工时分布与期限月历热力聚合纯函数

- **推荐执行器**：Hermes (`legal_deepseek`)
- **前置依赖**：无
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/workload.py`（新增纯函数模块）
  - `backend/tests/test_workload.py`
- **禁止触碰黑名单**：`time_entries.py`、`cases.py`
- **精确规格与边界**：
  - 输入：工时记录摘要列表（`case_id`、`case_title`、`work_date`、`hours: Decimal`）与在办案件期限列表（`case_id`、`case_title`、`date`、`label`），时区统一按 `Asia/Shanghai`。
  - 输出：按案件与按月/周汇总的工时条形分布、以及按日历日期聚合的「期限密度热力格数据」（含同日扎堆预警标记 `>= 2` 项）。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_workload.py
  ```

## `TP-2.5B`：`P2-H8` 工时负荷与期限月历前端只读面板

- **推荐执行器**：Executor
- **前置依赖**：`TP-2.5A`
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/api/cases.py`、`backend/src/legal_workbench/api/time.py`
  - `frontend/src/components/WorkloadDashboardPanel.tsx`
  - `frontend/src/pages/CasesPage.tsx`
  - `frontend/src/components/WorkloadDashboardPanel.test.tsx`
- **精确规格与边界**：在首页/工时汇总区提供可折叠的只读工时分布条形图与期限月历格子视图（严格保持静态离线 CSS/SVG，不引入重量图表库）。
- **验收命令**：
  ```sh
  cd frontend && npx vitest run src/components/WorkloadDashboardPanel.test.tsx src/pages/CasesPage.test.tsx
  ```

---

## `TP-2.6`：`P2-G2` 按材料/证据反查受影响关系边（质证压力测试）

- **推荐执行器**：Executor
- **前置依赖**：无
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/graph_assist.py`、`backend/src/legal_workbench/api/graph.py`
  - `frontend/src/graph/GraphWorkspace.tsx`、`frontend/src/graph/GraphCanvas.tsx`、`frontend/src/graph/InspectorPanel.tsx`
  - `backend/tests/test_graph_assist.py`、`frontend/src/graph/CaseGraphWorkspaceAssist.test.tsx`
- **精确规格与边界**：
  - 选中某份材料或已绑定证据条目时，确定性计算图中全部引用它的关系边，区分「**唯一依赖该材料支撑**（若被推翻则立刻失去全部依据）」与「另有其他材料佐证（多处依据）」，在画布与属性栏高亮标警。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_graph_assist.py
  cd frontend && npx vitest run src/graph/CaseGraphWorkspaceAssist.test.tsx
  ```

---

## `TP-2.7A`：`P2-G3` 图论“结构洞”确定性拓扑体检纯函数

- **推荐执行器**：Hermes (`legal_deepseek`)
- **前置依赖**：无
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/graph_topology_audit.py`（新增纯函数模块）
  - `backend/tests/test_graph_topology_audit.py`
- **禁止触碰黑名单**：`graph.py`、`graph_assist.py`
- **精确规格与边界**：
  - 纯确定性规则体检（零 LLM、零黑盒），检查已知边与节点集合并输出结构化缺口列表（含 `code`、`severity`、`node_ids`/`edge_ids`、`suggestion`）：
    1. 有大额 `fund_flow` 边但两主体间无 `contract` / `loan` / `equity_control` 基础关系边；
    2. 有 `contract` / `loan` 边但无任何履约/付款/催告线索边；
    3. 有 `guarantee`（担保）边但 `graph_sources` 为空（缺决议或担保合同出处）；
    4. 存在孤立主体（度为 0）或 `suspected` 边超过阈值未核查。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_graph_topology_audit.py
  ```

## `TP-2.7B`：`P2-G3` 结构洞庭前体检 API 与前端抽屉面板

- **推荐执行器**：Executor
- **前置依赖**：`TP-2.7A`
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/graph_assist.py`、`backend/src/legal_workbench/api/graph.py`
  - `frontend/src/graph/GraphAuditDrawer.tsx`、`frontend/src/graph/GraphAuditDrawer.test.tsx`
- **精确规格与边界**：在原有关系图审计抽屉中增加手动触发的「庭前结构洞体检」页签（按需点击才执行，不常驻满屏告警），支持点击缺口项定位画布节点或直接补录关系。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_graph_assist_audit.py
  cd frontend && npx vitest run src/graph/GraphAuditDrawer.test.tsx
  ```

---

## `TP-2.8`：`P2-G4` 主体与关系事实表格视图与画布双向编辑

- **推荐执行器**：Executor
- **前置依赖**：无
- **允许改动文件白名单**：
  - `frontend/src/graph/GraphFactTableView.tsx`
  - `frontend/src/graph/GraphWorkspace.tsx`
  - `frontend/src/graph/useGraphWorkspace.ts`
  - `frontend/src/graph/GraphFactTableView.test.tsx`
- **精确规格与边界**：为关系图工作区新增紧凑表格编辑切换页签（主体表 + 关系表），与画布共用同一套 `useGraphWorkspace` HTTP 写命令与 `revision` CAS 校验（含中文 IME 防误触发与归档只读锁）。
- **验收命令**：
  ```sh
  cd frontend && npx vitest run src/graph/GraphFactTableView.test.tsx src/graph/workspaceRace.test.tsx
  ```

---

## `TP-2.9A`：`P2-G5` 高频案由静态空白骨架模板定义与单测

- **推荐执行器**：Hermes (`legal_deepseek`)
- **前置依赖**：无
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/graph_templates.py`（新增纯静态数据模板与校验函数）
  - `backend/tests/test_graph_templates.py`
- **禁止触碰黑名单**：`graph.py`、`graph_rules.py`
- **精确规格与边界**：
  - 定义 3 套高频案由静态占位骨架（严禁写死具体当事人真名，只用角色占位符）：
    1. `private_lending_guarantee`（民间借贷及担保：出借人、借款人、保证人、收款第三人）；
    2. `construction_subcontract`（建设工程转分包：发包人、总承包人、分包人、实际施工人）；
    3. `equity_entrustment`（股权代持与回购：实际出资人、名义股东、目标公司、回购义务人）。
  - 验证所有节点种类与关系类型均落在 `graph_rules.py` 既定合法闭集内。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_graph_templates.py
  ```

## `TP-2.9B`：`P2-G5` 骨架一键套用服务与 `human/program/agent` 来源标识

- **推荐执行器**：Executor
- **前置依赖**：`TP-2.9A`
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/graph.py`、`backend/src/legal_workbench/api/graph.py`
  - `frontend/src/graph/GraphDialogs.tsx`、`frontend/src/graph/GraphChangeReview.tsx`
  - `backend/tests/test_graph.py`
- **精确规格与边界**：支持在空图或已有图上幂等套用案由骨架（带 `request_key`），并在变更复核记录与前端列表中清晰区分来源徽章（`human` / `program` / `agent`）。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_graph.py tests/test_graph_transports.py
  ```

---

## `TP-2.10`：`P2-G1` GIS 风格同坐标多图层透明叠放

- **推荐执行器**：Executor
- **前置依赖**：无
- **允许改动文件白名单**：
  - `frontend/src/graph/GraphCanvas.tsx`、`frontend/src/graph/GraphWorkspace.tsx`
  - `frontend/src/graph/GraphLayerControl.tsx`
  - `frontend/src/graph/exportSvg.ts`
  - `frontend/src/graph/GraphLayers.test.tsx`
- **精确规格与边界**：锁死全部主体节点 `(x, y)` 坐标不变，支持按关系类别勾选叠放透明图层（股权控制层 / 合同契约层 / 资金流向层 / 强指纹暗线层 / 争议待核层），未勾选图层降透明度至 15% 或隐藏；同步支持按当前激活图层导出 SVG（遵守 D1 契约）。
- **验收命令**：
  ```sh
  cd frontend && npx vitest run src/graph/GraphLayers.test.tsx src/graph/GraphCanvas.test.tsx src/graph/exportSvg.test.ts
  ```

---

## `TP-2.11A`：工时导出可替换格式化层纯函数（通用 CSV/表格）

- **推荐执行器**：Hermes (`legal_deepseek`)
- **前置依赖**：无
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/time_export.py`（新增纯格式化接口与默认 CSV/TSV 实现）
  - `backend/tests/test_time_export.py`
- **禁止触碰黑名单**：`time_entries.py`、`dossier_export.py`
- **精确规格与边界**：
  - 定义清晰协议 `TimeSheetFormatter` 与默认实现 `GenericCsvTimeFormatter`，保留 `rate_category` 与 `rate_amount` 可选列字段（供 `TP-3.3` 接入）。
  - **必须包含 CSV 公式注入防护**（以 `=`、`+`、`-`、`@`、`\t`、`\r` 开头单元格自动加前导单引号 `' ` 或标准转义，与 `dossier_export.py` 口径一致）。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_time_export.py
  ```
