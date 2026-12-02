# `v0.1.1` 多 Agent 任务包总控手册

> 所属变更单：[20261202-v0.1.1-全量演进与任务包](../../archive/changes/20261202-v0.1.1-全量演进与任务包.md) · 起点基线：`v0.1.0` + `0009_case_metadata` · 已合入基线：`v0.1.1` + `0012_bbox_review_workbench`（源码全量封板）。

本手册供 **Orchestrator（总控）**、**Executor / `self` 子代理** 与 **本机 Hermes（`legal_deepseek`）** 协同使用。目标是在最大化并行效率的同时，用硬边界把模型能力差异带来的破坏面压缩到零。

---

## 一、三层执行器分级标准

| 级别 | 执行器 | 适用任务特征 | 严禁分配的任务 |
|---|---|---|---|
| **Tier 1** | **Orchestrator**（主控） | 制定或调整接口契约、合并分支、解决冲突、独立代码审查、封板检查 | — |
| **Tier 2** | **Executor / `self` 子代理** | 任何 Alembic 迁移、`models.py` / `audit.py` 改动、跨表 CAS 事务、`_case_guard` MCP 工具、多文件状态机/React Flow 集成、`openapi.json` ↔ `types.ts` 对齐 | — |
| **Tier 3** | **本机 Hermes（`legal_deepseek`）** 或 `flash` 轻量代理 | **必须同时满足全部 5 条**：① 零数据库迁移；② 允许修改文件 ≤3 个；③ 净代码增量 ≤250 行；④ 单一职责（纯函数算法、单测补齐、独立只读组件、静态模板、Skill/版本号同步）；⑤ 有单条确定性 `pytest` / `vitest` 验收命令 | 禁止改动 `migrations/`、`models.py`、`audit.py`、`mcp_server.py` 权限逻辑、`db.py`、`agent_access.py`、共享全局状态 |

---

## 二、五道风险隔离硬规则

1. **独立沙箱运行（禁止直改主工作区）**：
   - 派发 **Hermes** 必须使用独立 git worktree 与预算上限，例如：
     ```sh
     hermes chat --worktree --oneshot -Q --query-file /tmp/tp-prompt.txt --max-turns 25 --run-budget 600
     ```
   - 派发 **Executor 子代理**（并发编辑时）使用 `invoke_subagent(..., Workspace="share")`。
   - 任何任务包跑偏或污染了白名单外文件，直接丢弃该 worktree，主工作区保持零污染。
2. **文件白名单 / 黑名单门禁**：
   - 合并任何任务包前，Orchestrator 必须先检查 `git diff --name-only <base>..HEAD`。
   - 若出现**白名单之外的改动**（尤其是误改 `migrations/`、`models.py`、`agent_access.py`、`.env`、`var/`），整包拒绝合并，不手工修补。
3. **契约先行、迁移串行、实现并行**：
   - Wave 3 的每段迁移包（`TP-3.0` / `TP-3.4` / `TP-3.9`）必须由 Tier 2 先行落盘并跑通升降级测试，才允许解锁该迁移下的并行子包。
   - Hermes 只接「后端已有确定函数签名/Schema」或「纯函数先写、再由 Tier 2 接入」的包，不让 Hermes 自创跨模块协议。
4. **合并前四项检查**：
   - ① Diff 人工审读（无重复逻辑、无注释丢失、无绕过守卫）；
   - ② 本包指定 `pytest` / `vitest` 命令全部通过（且无新增 skip）；
   - ③ 涉及 MCP 工具时必须过 `tests/test_agent_access_gate.py`（反射审计 + `_enforce_case_fence()`）；
   - ④ 涉及文档/版本时必须过 `tests/test_repo_hygiene.py`。
5. **二次失败自动熔断**：
   - 同一任务包交给 Tier 3（Hermes）若**连续 2 次提交不满足验收或越界**，立即停止重试，丢弃 worktree，**自动升级转交 Tier 2（Executor）** 接管完成。

---

## 三、全量 47 个原子任务包索引表

> 派单状态图例：`待派发` / `进行中` / `待验收` / `已合入` / `已熔断转Executor`

### Wave 1：底座稳固与技术债清理（零迁移 · 10 包）

见 [Wave 1 详细规格](wave1-stability-and-tech-debt.md)：

| 包号 | 名称 | 推荐执行器 | 前置依赖 | 预计文件数 | 状态 |
|---|---|---|---|---|---|
| `TP-1.1` | 消除工时拆分测试时钟依赖 | Hermes | 无 | 2 | 已合入（Hermes） |
| `TP-1.2` | 消除迁移演练库并发/残留建库冲突 | Hermes | 无 | 2–3 | 已合入（Hermes） |
| `TP-1.3` | 补齐 `progress_link_dangling_node` 一致性回归 | Hermes | 无 | 1 | 已合入（Hermes） |
| `TP-1.4` | `progress.add_node` 幂等命中已软删节点语义（N8） | Executor | 无 | 2–3 | 已合入（Executor） |
| `TP-1.5` | `progress.accept_all` 批量逐条审计增强（N7） | Executor | 无 | 2–3 | 已合入（Executor 核实已具备） |
| `TP-1.6` | 修复模块开关挂载前多余 `/analyses` 404 请求 | Hermes | 无 | 2 | 已合入（Executor） |
| `TP-1.7` | 补充 `CaseProgressPage` 页面级交互回归测试 | Hermes | `TP-1.6` | 1 | 已合入（Executor） |
| `TP-1.8` | `GraphView` 右键菜单补齐关系/关联/恢复入口（R3-4） | Hermes | 无 | 2 | 已合入（Executor） |
| `TP-1.9` | 同节点双 diff 组合二次撤回兼容（R5-1） | Executor | 无 | 2 | 已合入（Executor） |
| `TP-1.10` | 定时备份与恢复演练调度模板生成脚本 | Hermes | 无 | 2 | 已合入（Hermes） |

### Wave 2：零迁移高价值增量与横向视图（零迁移 · 18 包）

见 [Wave 2 详细规格](wave2-zero-migration-features.md)：

| 包号 | 名称 | 推荐执行器 | 前置依赖 | 预计文件数 | 状态 |
|---|---|---|---|---|---|
| `TP-2.1A` | 统一 Agent 待复核收件箱：后端只读聚合服务与 API | Executor | Wave 1 稳定 | 4 | 已合入（Executor） |
| `TP-2.1B` | 统一 Agent 待复核收件箱：前端紧凑列表与原文对照 | Executor | `TP-2.1A` | 4 | 已合入（Executor） |
| `TP-2.2` | Skill 层《阅卷取舍说明》与二次盲审/对抗复核规程 | Hermes | 无 | 3–4 | 已合入（Hermes） |
| `TP-2.3A` | `P2-H7` 多版本文书 Diff 纯函数与单元测试 | Hermes | 无 | 2 | 已合入（Hermes） |
| `TP-2.3B` | `P2-H7` 文书视觉 Diff API 与双栏红绿对照前端 | Executor | `TP-2.3A` | 4 | 已合入（Executor） |
| `TP-2.4A` | `P2-H2` 资金流向净流向与环路识别纯函数 | Hermes | 无 | 2 | 已合入（Hermes） |
| `TP-2.4B` | `P2-H2` 资金流向专项图视图与 D1/D2/D3 导出 | Executor | `TP-2.4A` | 4 | 已合入（Executor） |
| `TP-2.5A` | `P2-H8` 工时分布与期限月历热力聚合纯函数 | Hermes | 无 | 2 | 已合入（Hermes） |
| `TP-2.5B` | `P2-H8` 工时负荷与期限月历前端只读面板 | Executor | `TP-2.5A` | 3–4 | 已合入（Executor） |
| `TP-2.6` | `P2-G2` 按材料/证据反查受影响关系边（质证压力测试） | Executor | 无 | 3–4 | 已合入（Executor） |
| `TP-2.7A` | `P2-G3` 图论“结构洞”确定性拓扑体检纯函数 | Hermes | 无 | 2 | 已合入（Hermes） |
| `TP-2.7B` | `P2-G3` 结构洞庭前体检 API 与前端抽屉面板 | Executor | `TP-2.7A` | 3–4 | 已合入（Executor） |
| `TP-2.8` | `P2-G4` 主体与关系事实表格视图与画布双向编辑 | Executor | 无 | 3–4 | 已合入（Executor） |
| `TP-2.9A` | `P2-G5` 高频案由静态空白骨架模板定义与单测 | Hermes | 无 | 2 | 已合入（Hermes） |
| `TP-2.9B` | `P2-G5` 骨架一键套用服务与 `human/program/agent` 来源标识 | Executor | `TP-2.9A` | 4 | 已合入（Executor） |
| `TP-2.10` | `P2-G1` GIS 风格同坐标多图层透明叠放 | Executor | 无 | 3 | 已合入（Executor） |
| `TP-2.11A` | 工时导出可替换格式化层纯函数（通用 CSV/表格） | Hermes | 无 | 2 | 已合入（Hermes） |

### Wave 3：三段迁移与核心业务工作台（迁移 `0010`–`0012` · 16 包）

见 [Wave 3 详细规格](wave3-migrations-and-core-modules.md)：

| 子批 | 包号 | 名称 | 推荐执行器 | 前置依赖 | 状态 |
|---|---|---|---|---|---|
| **3A (`0010`)** | `TP-3.0` | `0010_schedule_checklists_rates` 迁移＋ORM＋审计闭集 | Executor | Wave 2 完成 | 已合入（Executor） |
| **3A** | `TP-3.1` | `case.schedule` 审计与期限并入进度节点双向联动 | Executor | `TP-3.0` | 已合入（Executor） |
| **3A** | `TP-3.2A` | 阶段到期前 7/3/0 天核查清单内置模板与提醒筛选纯函数 | Hermes | `TP-3.0` | 已合入（Hermes） |
| **3A** | `TP-3.2B` | 阶段兜底文件核查清单 API、MCP 围栏与前端清单面板 | Executor | `TP-3.0`, `TP-3.2A` | 已合入（Executor） |
| **3A** | `TP-3.3` | 工时费率类别管理、首次导出弹窗设置与格式化接入 | Executor | `TP-3.0`, `TP-2.11A` | 已合入（Executor） |
| **3B (`0011`)** | `TP-3.4` | `0011_facts_matrix_disputes_scenarios` 迁移＋ORM＋审计闭集 | Executor | `TP-3.0` | 已合入（Executor） |
| **3B** | `TP-3.5` | `P2-H1` 多轨案件事实时间线（合同/资金/沟通/程序轨） | Executor | `TP-3.4` | 已合入（Executor） |
| **3B** | `TP-3.6` | `P2-H3` 证据—待证事实二维覆盖矩阵 | Executor | `TP-3.4` | 已合入（Executor） |
| **3B** | `TP-3.7` | `P2-H4` 争点—要件攻防树（复用进度树组件） | Executor | `TP-3.4` | 已合入（Executor） |
| **3B** | `TP-3.8A` | `P2-H6` 风险敞口区间与诉讼成本算术计算纯函数 | Hermes | `TP-3.4` | 已合入（Hermes） |
| **3B** | `TP-3.8B` | `P2-H6` 情景敞口接口、MCP 工具与区间条前端视图 | Executor | `TP-3.4`, `TP-3.8A` | 已合入（Executor） |
| **3C (`0012`)** | `TP-3.9` | `0012_bbox_review_workbench` 迁移＋ORM＋审计闭集 | Executor | `TP-3.4` | 已合入（Executor） |
| **3C** | `TP-3.10` | `P2-H5` 原件图像/PDF 区域框选标注与带框摘录导出 | Executor | `TP-3.9` | 已合入（Executor） |
| **3C** | `TP-3.11` | 阅卷覆盖度底稿（MCP 读留痕＋P1/P3 单向隔离防污染） | Executor | `TP-3.9` | 已合入（Executor） |
| **3C** | `TP-3.12A` | 左右分屏核对台确定性锚点匹配纯函数（金额/日期/主体/编号） | Hermes | `TP-3.9` | 已合入（Hermes） |
| **3C** | `TP-3.12B` | 左右分屏文件核对工作台（查准锚点↔原文高亮联动＋MCP 法律关系锚点） | Executor | `TP-3.9`, `TP-3.11`, `TP-3.12A` | 已合入（Executor） |

### Wave 4：全量集成、升级演练与发版封板（4 包）

见 [Wave 4 详细规格](wave4-integration-and-release.md)：

| 包号 | 名称 | 推荐执行器 | 前置依赖 | 状态 |
|---|---|---|---|---|
| `TP-4.1` | 模块开关、全 MCP `_case_guard` 审计、CLI 与 OpenAPI/TS 对齐 | Executor | Wave 3 全部 | 已合入（Executor） |
| `TP-4.2` | 全仓版本清单同步升至 `0.1.1` 与卫生门禁校验 | Hermes | `TP-4.1` | 已合入（Hermes+Executor） |
| `TP-4.3` | 全量回归、`0009→0012` 升降级备份演练、Chromium 实机与独立双审 | Executor + Subagents | `TP-4.2` | 已合入（Executor+Subagents） |
| `TP-4.4` | 按封板核对单刷新 L0/L1/`CHANGELOG.md` 并归档变更单 | Executor | `TP-4.3` | 已合入（Executor） |

---

## 四、DAG 关键依赖路径

```text
Wave 1 (TP-1.1 ~ TP-1.10 并行)
  └─▶ Wave 2 (TP-2.xA 纯函数与 TP-2.2 并行 ─▶ TP-2.xB 集成)
        └─▶ TP-3.0 (0010) ─┬─▶ TP-3.1, TP-3.2A ─▶ TP-3.2B, TP-3.3
                           └─▶ TP-3.4 (0011) ─┬─▶ TP-3.5, TP-3.6, TP-3.7, TP-3.8A ─▶ TP-3.8B
                                              └─▶ TP-3.9 (0012) ─┬─▶ TP-3.10, TP-3.11, TP-3.12A ─▶ TP-3.12B
                                                                 └─▶ TP-4.1 ─▶ TP-4.2 ─▶ TP-4.3 ─▶ TP-4.4
```
