# Wave 3 任务包：三段线性迁移与核心业务工作台（16 包）

> 所属手册：[v0.1.1 任务包总控手册](README.md) · **绝对纪律**：本批包含三段串联 Alembic 迁移（`0010` → `0011` → `0012`）。**所有迁移包与写数据库核心服务包均由 Tier 2（Executor）执行，严禁派发给 Hermes**；Hermes 仅承担标明为 `[Hermes]` 的纯函数/纯模板子包，且必须在对应迁移基线合入后才启动。

---

## 第一阶段（3A）：Migration `0010_schedule_checklists_rates`

### `TP-3.0`：迁移 `0010` + ORM 模型 + `audit.py` 闭集

- **推荐执行器**：Executor
- **前置依赖**：Wave 2 合入完成
- **允许改动文件白名单**：
  - `backend/migrations/versions/0010_schedule_checklists_rates.py`
  - `backend/src/legal_workbench/models.py`
  - `backend/src/legal_workbench/audit.py`
  - `backend/tests/test_0010_migration.py`
- **精确规格与边界**：
  1. `cases` 表新增/维护兼容字段外，为 `time_entries` 新增可空 `rate_category: String(64)`；新建 `rate_categories`（单用户配置：编码、显示名、币种、小时费率整数分 `hourly_rate_cents`、排序）。
  2. 新建 `stage_checklists`（`case_id`, `progress_node_id`, `stage_key`, `due_date`, `revision`）与 `stage_checklist_items`（`case_id`, `checklist_id`, `title`, `required`, `status: pending|ready|not_applicable`, `linked_material_id`, `note`, `revision`），全部带 `(case_id, ...)` 组合外键。
  3. 同步更新 `audit.py` `OPERATIONS` 与数据库 `audit_events_operation_check` 闭集，新增：`case.schedule`、`checklist.create`、`checklist.update_item`、`checklist.remove_item`、`time.rate_save`、`time.export`。
  4. 编写完整 `0009 → 0010 → 0009` 升降级实测（降级前先清理新增审计行并还原 CHECK 约束，确保旧数据完好）。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_0010_migration.py tests/test_audit.py
  ```

### `TP-3.1`：`case.schedule` 审计补齐与期限并入进度节点联动

- **推荐执行器**：Executor
- **前置依赖**：`TP-3.0`
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/cases.py`
  - `backend/src/legal_workbench/progress.py`
  - `backend/tests/test_case_workbench.py`、`backend/tests/test_progress.py`
- **精确规格与边界**：
  - 为 `cases.update_schedule` 补写 `case.schedule` 审计事件。
  - 在保持首页 `cases.deadlines` 列表兼容回显的前提下，支持为阶段/工作项 `progress_nodes` 绑定目标日期并与案件期限联动（单向/双向同步遵循进度 CAS 与 `case_change_seq` 串行化）。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_case_workbench.py tests/test_progress.py tests/test_audit.py
  ```

### `TP-3.2A`：阶段到期前 7 / 3 / 0 天核查清单内置模板与提醒筛选纯函数

- **推荐执行器**：Hermes (`legal_deepseek`)
- **前置依赖**：`TP-3.0`
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/checklist_rules.py`（新增纯函数与静态默认模板）
  - `backend/tests/test_checklist_rules.py`
- **禁止触碰黑名单**：`models.py`、`migrations/`、`cases.py`、`progress.py`
- **精确规格与边界**：
  - 定义民商事常见阶段默认兜底核查清单（立案起诉、举证期限、一审开庭、上诉期、执行申请），支持按阶段关键词匹配默认条目。
  - 实现纯函数 `evaluate_deadline_alerts(deadlines, checklists, today_local)`：按本地日期计算剩余天数，精确识别距离到期 **7 天内、3 天内、当天（0 天）及已逾期** 且仍有 `required=True` 未完成条目（`status == 'pending'`）的告警。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_checklist_rules.py
  ```

### `TP-3.2B`：阶段兜底文件核查清单 API、MCP 硬围栏与前端面板

- **推荐执行器**：Executor
- **前置依赖**：`TP-3.0`, `TP-3.2A`
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/checklists.py`、`backend/src/legal_workbench/api/cases.py`、`backend/src/legal_workbench/mcp_server.py`
  - `frontend/src/components/StageChecklistPanel.tsx`、`frontend/src/components/DeadlineTimeline.tsx`、`frontend/src/progress/CaseProgressPage.tsx`
  - `backend/tests/test_checklists.py`、`backend/tests/test_agent_access_gate.py`
- **精确规格与边界**：实现清单初始化、状态勾选 CAS、材料关联、7/3/0 天首页及案件页兜底横幅预警；MCP 工具全部加 `@_case_guard`；归档案件只读。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_checklists.py tests/test_agent_access_gate.py
  cd frontend && npx vitest run src/components/DeadlineTimeline.test.tsx
  ```

### `TP-3.3`：工时费率类别管理、首次导出弹窗设置与格式化接入

- **推荐执行器**：Executor
- **前置依赖**：`TP-3.0`, `TP-2.11A`
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/time_entries.py`、`backend/src/legal_workbench/api/time.py`
  - `frontend/src/progress/TimePanel.tsx`、`frontend/src/progress/CaseTimePanel.tsx`、`frontend/src/progress/RateSettingsDialog.tsx`
  - `backend/tests/test_case_archive_time.py`、`frontend/src/progress/CaseTimePanel.test.tsx`
- **精确规格与边界**：
  - 按 [NEXT_STEPS](../../NEXT_STEPS.md) 登记规则：**首次导出工时表时若尚未配置默认费率类别，弹出 `<dialog>` 设置入口，填好保存后才允许导出；旁边另设常驻修改入口**。
  - 导出路由调用 `TP-2.11A` 的 `GenericCsvTimeFormatter`，记录 `time.export` 审计（含公式注入防护）；依然保持 MCP/CLI 不暴露工时写入。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_case_archive_time.py tests/test_time_export.py
  cd frontend && npx vitest run src/progress/CaseTimePanel.test.tsx
  ```

---

## 第二阶段（3B）：Migration `0011_facts_matrix_disputes_scenarios`

### `TP-3.4`：迁移 `0011` + ORM 模型 + `audit.py` 闭集

- **推荐执行器**：Executor
- **前置依赖**：`TP-3.0`
- **允许改动文件白名单**：
  - `backend/migrations/versions/0011_facts_matrix_disputes_scenarios.py`
  - `backend/src/legal_workbench/models.py`、`backend/src/legal_workbench/audit.py`
  - `backend/tests/test_0011_migration.py`
- **精确规格与边界**：
  1. `case_fact_events`（多轨时间线：`track` 限 `contract|fund|communication|procedure`、`occurred_on`、`title`、`summary`、`amount_cents`、`currency`、`source_ref`/`material_id`、`actor`、`review_state`、`revision`）。
  2. `fact_matrix_propositions`（待证事实/要件列）与 `fact_matrix_cells`（证据组/条目 × 待证事实二维单元格：`strength` 限 `direct|indirect|isolated|rebutted`、`note`、`source_ref`、`revision`）。
  3. `dispute_nodes`（争点—要件攻防树：`parent_id` 同案自引用组合外键、`kind` 限 `claim|element|issue|offense|defense`、`side` 限 `ours|theirs|neutral`、`strength`、`claim_item_id`、`source_ref`、`revision`）。
  4. `claim_scenarios`（敞口情景：`scenario_kind` 限 `conservative|baseline|optimistic`、`recovery_rate_bps` 万分比、`litigation_cost_cents`、`currency`、`note`、`revision`）。
  5. `audit_events` CHECK 扩充并在 `0010 ↔ 0011` 升降级测试中验证全部表、组合外键与约束。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_0011_migration.py tests/test_audit.py
  ```

### `TP-3.5`：`P2-H1` 多轨案件事实时间线

- **推荐执行器**：Executor
- **前置依赖**：`TP-3.4`
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/facts_timeline.py`、`backend/src/legal_workbench/api/cases.py`（或 `api/facts.py`）、`backend/src/legal_workbench/mcp_server.py`
  - `frontend/src/components/FactTimelineWorkspace.tsx`、`frontend/src/graph/CaseGraphPage.tsx`（或案件导航集成）
  - `backend/tests/test_facts_timeline.py`、`frontend/src/components/FactTimelineWorkspace.test.tsx`
- **精确规格与边界**：四泳道横向时间轴（合同 / 资金 / 沟通催告 / 程序），支持从 `exact_values(date)` 与 `source_ref` 一键入轨、按时间切片联动、遵守 D1 一源三态导出与 `@_case_guard`。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_facts_timeline.py
  cd frontend && npx vitest run src/components/FactTimelineWorkspace.test.tsx
  ```

### `TP-3.6`：`P2-H3` 证据—待证事实二维覆盖矩阵

- **推荐执行器**：Executor
- **前置依赖**：`TP-3.4`
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/evidence_matrix.py`、`backend/src/legal_workbench/api/evidence.py`、`backend/src/legal_workbench/mcp_server.py`
  - `frontend/src/graph/EvidenceFactMatrixView.tsx`、`frontend/src/graph/CaseEvidencePage.tsx`
  - `backend/tests/test_evidence_matrix.py`、`frontend/src/graph/EvidenceFactMatrixView.test.tsx`
- **精确规格与边界**：**严格做成二维棋盘/热力矩阵，坚决不做节点连线图**；自动高亮「整列空白（举证致命缺口）」与「单格孤证 / 被反驳（庭审易爆点）」；支持单元格直跳原文与 CSV/SVG 呈递导出。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_evidence_matrix.py
  cd frontend && npx vitest run src/graph/EvidenceFactMatrixView.test.tsx
  ```

### `TP-3.7`：`P2-H4` 争点—要件攻防树

- **推荐执行器**：Executor
- **前置依赖**：`TP-3.4`
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/dispute_tree.py`、`backend/src/legal_workbench/api/claims.py`（或 `api/disputes.py`）、`backend/src/legal_workbench/mcp_server.py`
  - `frontend/src/claims/DisputeTreeView.tsx`、`frontend/src/claims/CaseClaimsPage.tsx`
  - `backend/tests/test_dispute_tree.py`、`frontend/src/claims/DisputeTreeView.test.tsx`
- **精确规格与边界**：复用办案进度树形布局与防重叠样式，展示「诉讼请求 → 法定要件 → 争议焦点 → 双方攻防」，标出薄弱要件与关联诉请/证据，支持 MCP 待确认提案。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_dispute_tree.py
  cd frontend && npx vitest run src/claims/DisputeTreeView.test.tsx
  ```

### `TP-3.8A`：`P2-H6` 风险敞口区间与诉讼成本算术计算纯函数

- **推荐执行器**：Hermes (`legal_deepseek`)
- **前置依赖**：`TP-3.4`
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/exposure_calc.py`（新增纯整数分算术模块）
  - `backend/tests/test_exposure_calc.py`
- **禁止触碰黑名单**：`claims.py`、`models.py`
- **精确规格与边界**：
  - 严格使用整数分与整数万分比（`bps`，`0..10000`），按币种独立计算保守/基准/乐观三档：`gross_cents` × `recovery_rate_bps // 10000`（明确四舍五入规则 `ROUND_HALF_UP`）减去 `litigation_cost_cents`，输出净敞口区间与成本占比；绝不用浮点数，绝不混币种。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_exposure_calc.py
  ```

### `TP-3.8B`：`P2-H6` 情景敞口接口、MCP 工具与区间条前端视图

- **推荐执行器**：Executor
- **前置依赖**：`TP-3.4`, `TP-3.8A`
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/claims.py`、`backend/src/legal_workbench/api/claims.py`、`backend/src/legal_workbench/mcp_server.py`
  - `frontend/src/claims/ExposureRangeChart.tsx`、`frontend/src/claims/CaseClaimsPage.tsx`
  - `backend/tests/test_claims.py`、`frontend/src/claims/ExposureRangeChart.test.tsx`
- **精确规格与边界**：在诉请金额页接入极简三档区间条（保守 / 基准 / 乐观净回款或赔付区间），展示诉讼成本扣除；遵守 `claims` 分组计入开关与 `@_case_guard`。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_claims.py tests/test_exposure_calc.py
  cd frontend && npx vitest run src/claims/ExposureRangeChart.test.tsx
  ```

---

## 第三阶段（3C）：Migration `0012_bbox_review_workbench`

### `TP-3.9`：迁移 `0012` + ORM 模型 + `audit.py` 闭集

- **推荐执行器**：Executor
- **前置依赖**：`TP-3.4`
- **允许改动文件白名单**：
  - `backend/migrations/versions/0012_bbox_review_workbench.py`
  - `backend/src/legal_workbench/models.py`、`backend/src/legal_workbench/audit.py`
  - `backend/tests/test_0012_migration.py`
- **精确规格与边界**：
  1. `annotations` 表新增可空 `bbox` JSONB（`{x, y, w, h}` 归一化 `0..1` 坐标，兼容既有页级标注）。
  2. 新建单向隔离阅卷覆盖度底稿表 `analysis_coverage_ledgers`（`case_id`, `analysis_version_id` 唯一外键）与 `analysis_coverage_items`（`case_id`, `ledger_id`, `material_id`, `file_version_id`, `read_scope: full|partial|unread|parse_error`, `pages_read` JSONB, `total_pages`），**绝不在 `materials` 或 `file_versions` 上增加任何阅读/不采用标签列**。
  3. 新建左右分屏核对台锚点表 `doc_review_links`（`case_id`, `analysis_id` 或目标文书、`anchor_text`, `anchor_kind: number|date|entity|identifier|legal_relation`, `char_start`, `char_end`, `source_ref`, `target_material_id`, `page_no`, `bbox` JSONB, `origin: program|agent|human`, `status: pending|confirmed|rejected`, `revision`）。
  4. `audit_events` CHECK 扩充并实测 `0011 ↔ 0012` 升降级。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_0012_migration.py tests/test_audit.py
  ```

### `TP-3.10`：`P2-H5` 原件图像/PDF 区域框选标注与带框摘录导出

- **推荐执行器**：Executor
- **前置依赖**：`TP-3.9`
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/source_notes.py`、`backend/src/legal_workbench/api/source_notes.py`、`backend/src/legal_workbench/api/files.py`
  - `frontend/src/components/SourcePreview.tsx`、`frontend/src/components/Annotations.tsx`
  - `backend/tests/test_case_workbench.py`、`frontend/src/components/SourcePreview.test.tsx`
- **精确规格与边界**：支持在 PDF 页或图片帧预览上拖拽生成归一化 `[0..1]` 矩形框选标注，保存时按 `bbox` 校验范围（不改既有标注流）；支持服务端或前端导出带红色定位框的原件局部摘录 PNG。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_case_workbench.py
  cd frontend && npx vitest run src/components/SourcePreview.test.tsx
  ```

### `TP-3.11`：阅卷覆盖度底稿与 P1/P3 单向隔离实现

- **推荐执行器**：Executor
- **前置依赖**：`TP-3.9`
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/coverage_ledger.py`、`backend/src/legal_workbench/mcp_server.py`、`backend/src/legal_workbench/analysis.py`
  - `backend/src/legal_workbench/api/analyses.py`
  - `frontend/src/components/AnalysisCoveragePanel.tsx`
  - `backend/tests/test_coverage_ledger.py`
- **精确规格与边界**（严格遵守 [20261130 决策记录](../../decisions/20261130-Agent阅卷核对与覆盖度留痕原则.md)）：
  - **P1 客观记痕**：在 MCP 读工具（`read_source`、`get_extracted_text`、`get_material_pages` 等）内部通过轻量内存/会话级追踪器记录当前 Agent 读取过的 `file_version_id` 与页码范围；调用 `save_analysis` 时自动落盘绑定到该次 `analysis_version_id` 的 `analysis_coverage_ledgers`，并自动计算对照全案的「全文已读 / 仅读片段 / 完全未读 / 解析异常」清单。
  - **P3 硬隔离回归测试**：明确测试并断言 ① `materials` 表与 `list_materials`（HTTP/CLI/MCP）返回中**绝不包含**任何“已读/未读/不采用及理由”字段；② 不向后续 Agent 的默认查询暴露前任取舍理由，覆盖度底稿只在前端律师视图展示。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_coverage_ledger.py tests/test_analysis.py tests/test_agent_access_gate.py
  ```

### `TP-3.12A`：左右分屏核对台确定性锚点匹配纯函数

- **推荐执行器**：Hermes (`legal_deepseek`)
- **前置依赖**：`TP-3.9`
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/review_anchors.py`（新增纯匹配函数）
  - `backend/tests/test_review_anchors.py`
- **禁止触碰黑名单**：`models.py`、`mcp_server.py`、`search.py`
- **精确规格与边界**：
  - 输入：待核对文书正文 `document_text`、案件已提取的 `exact_values`（金额/日期/身份证/银行卡/统一社会信用代码/案号）与已确认主体别名列表。
  - 输出：非重叠确定性高亮锚点列表（`char_start`, `char_end`, `anchor_text`, `anchor_kind`, `candidate_source_refs`），优先匹配最长精确值，避免嵌套重叠破坏前端区间渲染。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_review_anchors.py
  ```

### `TP-3.12B`：左右分屏文件核对工作台（UI/API/MCP 法律关系锚点）

- **推荐执行器**：Executor
- **前置依赖**：`TP-3.9`, `TP-3.11`, `TP-3.12A`
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/review_workbench.py`、`backend/src/legal_workbench/api/analyses.py`、`backend/src/legal_workbench/mcp_server.py`
  - `frontend/src/pages/CaseReviewWorkbenchPage.tsx`、`frontend/src/components/CaseNavBar.tsx`、`frontend/src/App.tsx`
  - `backend/tests/test_review_workbench.py`、`frontend/src/pages/CaseReviewWorkbenchPage.test.tsx`
- **精确规格与边界**：
  - 左侧展示待核对文书（支持导入文本或选定分析版本），行内高亮显示「数字/日期/编号/主体」（`TP-3.12A` 程序生成）及「复杂法律关系与归纳陈述」（MCP 工具带 `@_case_guard` 写入的 `agent` 待确认锚点）；右侧嵌入 `SourcePreview`（支持 `TP-3.10` bbox 高亮框选），点击左侧任意锚点自动跳至右侧对应证据页码/段落/片段。
  - 同时支持在右上角切换展示该版本的「阅卷覆盖度底稿」（`TP-3.11`），完成「查准 + 查全」闭环。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_review_workbench.py tests/test_agent_access_gate.py
  cd frontend && npx vitest run src/pages/CaseReviewWorkbenchPage.test.tsx && npx tsc --noEmit
  ```
