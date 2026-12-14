# 变更记录

## 2026-12-05 · 两轮复审正式应用（`0015_annotation_frame`）

- 本机实际从 `0012_bbox_review_workbench` 经 `0013_review_link_scope`、`0014_matrix_agent_proposals` 升至 `0015_annotation_frame`。已更换静态构建并启动网页和后台解析进程。
- 升级前备份位于 `var/backups/p6-20261205-200532-0012/`，已校验数据库和 24 份受管文件。备份可在空库和空目录恢复，并配合保留的旧源码与构建运行。 [备份与恢复指引](docs/BACKUP_RESTORE.md)
- 12 份可写案件材料重新解析，10 份启用新版索引并经实际检索验证，127 条历史出处仍可读取。归档案件保留原索引。两份材料的原有格式或缓存问题和 4 份未登记 Markdown 见 [后续步骤总台](docs/NEXT_STEPS.md)。正式验收证据见 [测试报告](docs/TEST_REPORT.md)。

## 2026-12-05 · 0.1.0 遗留代码复审（承接 `0015_annotation_frame`）

- 修复导入续跑、工作副本的真实父版本、格式按收件来源识别、发布前后失败的清理和文件保留。
- 核对精确检索的币种、负号、编号、金额与日期分页，修复 Excel 公式、Word 内容控件、CSV、短 PDF 和部分解析重试。装卷修复所选帧、表单填写值和非法页码。证据目录和诉请复核校验实际来源。
- 恢复通过迁移角色和事务完成，已验证的暂存按具体提交结果处理。隔离环境复验后台维护、Agent 策略和人工确认、材料页面和分析切换。
- 后端全量 1,282 项通过，1 项 Windows NTFS 专用用例跳过。末轮受影响组 127 项、前端 539 项、独立包 62 项通过。隔离生产构建和双角色恢复演练通过。当轮完成源码整改及隔离验收。后续正式应用见同日记录。 [复审变更单](docs/archive/changes/20261204-v0.1.0-遗留代码独立复审.md)

## 2026-12-04 · `v0.1.1` 独立复审修复（`0013`–`0015`）

- 核对记录按分析版本或粘贴正文摘要归属。人工复核出处校验材料、文件版本和页码。图片框选按原件帧保存、回看与导出。
- 分析保存与覆盖底稿在同一事务内提交。证据矩阵按有效行统计缺口，Agent 提案经人工接受后生效。手工期限与进度节点联动分开登记。
- 图表共享预检、图面、引用附表和审计包的范围。资金图保留币种、方向、未填金额与引用索引。工时导出保留币种，敞口情景更新校验修订号。
- 源码新增 `0013_review_link_scope`、`0014_matrix_agent_proposals` 和 `0015_annotation_frame`。当轮完成隔离验收，后续正式应用见 2026-12-05 记录。升级及恢复步骤见 [备份与恢复指引](docs/BACKUP_RESTORE.md)。
- 后端与两个独立包全量回归 1,282 项通过，1 项 Windows NTFS 专用用例跳过。图表收尾后后端专项 129 项通过，末轮预览修复后后端专项 30 项通过。最终前端 75 个文件、523 项通过，TypeScript 检查与隔离生产构建通过。隔离库从 `0009_case_metadata` 升至 `0015_annotation_frame`，经 `alembic check` 后降至 `0012_bbox_review_workbench` 再升级。旧案件与旧锚点保留。空库备份恢复演练通过。 后台 Chromium 首次打开及重开第二帧均通过，图像、红框和加载状态一致。 [复审变更单](docs/archive/changes/20261203-v0.1.1-独立复审与缺陷修复.md)

## 2026-12-03 · `v0.1.1` 全量演进交付与隔离实测验收（`v0.1.1` + `0012_bbox_review_workbench` · 三段迁移）

- **状态区分**：
  - **源码与隔离实测状态**：**已完成并封板**（全仓版本号升至 `0.1.1`，Wave 1–4 全部 47 个任务包已合入本地 `main`，详见已归档变更单 [20261202-v0.1.1-全量演进与任务包](docs/archive/changes/20261202-v0.1.1-全量演进与任务包.md)）。
  - **本机正式运行库**：当日验收使用独立临时库。2026-12-05 正式应用前实测已处于 `0012_bbox_review_workbench`，现行基线见 [后续步骤总台](docs/NEXT_STEPS.md)。
- **Wave 1 · 技术债清零与前端稳固**：修复工时拆分时钟依赖、迁移演练库随机化隔离、N7 批量确认逐条审计核实、N8 软删幂等冲突语义、悬空进度节点回归、R5-1 同节点双 diff 二次撤回、`GraphView` 右键菜单缺口（R3-4）、前端 `/analyses` 404 防护与 `CaseProgressPage` 页面级测试，新增定时备份脚本生成器 [generate_backup_schedule.py](scripts/generate_backup_schedule.py)。
- **Wave 2 · 零迁移高价值能力与横向视图**：上线统一 Agent 待复核收件箱（`/cases/:caseId/inbox`）、多版本文书红绿对照 Diff（`/materials/diff`）、资金流向专项视图（D1/D2/D3 导出）、只读工时分布与期限月历、按材料反查受影响关系边、图论结构洞体检、主/别名事实表格双向编辑、高频案由空白骨架模板、GIS 风格同坐标多图层叠放、可替换工时 CSV 导出格式化层，及 Skill《阅卷取舍说明》与二次盲审规程。
- **Wave 3A（`0010_schedule_checklists_rates`）**：补齐 `case.schedule` 审计与期限自动联动进度节点；新增 `stage_checklists` / `stage_checklist_items` 与到期前 7/3/0 天预警；新增 `rate_categories` 费率类别管理、首次导出弹窗配置与分币种费率 CSV 导出。
- **Wave 3B（`0011_facts_matrix_disputes`）**：新增 `case_fact_events`（合同/资金/沟通/程序四轨时间线）、`fact_matrix_propositions` / `fact_matrix_cells`（证据—待证事实二维覆盖矩阵与缺口预警/CSV 导出）、`dispute_nodes`（争点—要件攻防树）及 `claim_scenarios`（保守/基准/乐观多币种净敞口区间）。
- **Wave 3C（`0012_bbox_review_workbench`）**：扩展 `annotations.bbox`（可空 JSONB，SQL `NULL` 绑定与 `GET /file-versions/{id}/boxed-excerpt` 红框摘录 PNG 导出）；新增 `analysis_coverage_ledgers` / `analysis_coverage_items` 实现 P1/P3 **单向隔离阅卷覆盖度底稿**（仅绑定单次 `analysis_version_id`、绝不写回 `materials`/`file_versions`、MCP 零读取暴露）；新增 `doc_review_links` 支撑**左右分屏文件核对工作台**（`/cases/:caseId/review-workbench`）确定性金额/日期/主体/编号锚点联动原文与合法关系 MCP 锚点登记。
- **Wave 4 · 全量验证与独立双审闭环**：
  - 后端＋两独立包回归（PG 18）：**1,176 passed, 1 skipped**（唯一 skip 为真 Windows NTFS Junction 用例）；前端 Vitest **70 文件 445 passed**、`tsc --noEmit` 与 `vite build` 通过；模块与 MCP 反射审计 **107 passed**（72 工具全入 `TOOL_MODULES`，67 个含 `case_id` 工具 100% `@_case_guard`）；
  - 备份恢复与迁移演练：`scripts/rehearse_backup_restore.py`（`0012_bbox_review_workbench`）通过；独立库 `0009 -> 0012 -> alembic check -> 0009 -> 0012` 通过；
  - 独立高风险审查签收：修复并发默认费率排他锁（M1）、矩阵删除后 `expected_revision` CAS 409（M2）与覆盖度底稿维护门禁＋异常还原（M3）后正式签收；隔离库 `127.0.0.1:18765` Chromium 实机六页验收 0 控制台/HTTP 报错；详细记录见本地 `docs/reports/20261203-v0.1.1-全量验收与独立审查报告.md`。

## 2026-12-02 · `v0.1.0` 实机验收收尾与变更单封板（`v0.1.0` + `0009_case_metadata` · 零迁移）

- **Windows 真机验收完成**：承办人于真实 Windows 10/11 宿主机完成全流程验收并打勾（[WINDOWS_CHECKLIST.md](docs/WINDOWS_CHECKLIST.md)），同步确认 Windows `.exe` 安装包与 `scripts\lwb.cmd agent-*` 授权命令可用。
- **macOS 隔离实机补验闭环**：在临时库 `legal_workbench_v010_accept` 与隔离目录 `/tmp/pf-v010-accept-home` 上完成 Agent 硬围栏全流程实测（`agent-status`/`agent-grant`/`agent-revoke`/`agent-allow-all --confirm`/`agent-lock` 与 57 工具真实 stdio 握手）、实例指针 `register-instance` + `run-mcp.py --print-plan` 解析、3 份插件 Skill 围栏核对、Codex 隔离市场安装启用、本地 Hermes (`legal_deepseek`) 最小连通性确认，以及定向 163 passed 复测（本地留证 `docs/reports/20261202-v0.1.0剩余验收与封板留证.md`）。
- **变更单封板归档**：将 [20261125-Agent访问硬围栏与授权收紧](docs/archive/changes/20261125-Agent访问硬围栏与授权收紧.md)、[20261124-通用Agent插件包](docs/archive/changes/20261124-通用Agent插件包.md) 与 [20261124-桌面安装包打包工程](docs/archive/changes/20261124-桌面安装包打包工程.md) 迁入 `docs/archive/changes/`（安装包余项：干净 macOS 图形冷启动、正式代码签名与公证已转入 `docs/NEXT_STEPS.md`）。
- **立项 `v0.1.1`**：落盘总变更单 [20261202-v0.1.1-全量演进与任务包](docs/archive/changes/20261202-v0.1.1-全量演进与任务包.md) 与细粒度多 Agent 协作任务包体系（[任务包总控手册](docs/plans/v0.1.1-task-packs/README.md)），准备分 Wave 推进。

## 2026-11-29 · README 下载引导与示例案卷打包（`v0.1.0` + `0009_case_metadata` · 零迁移）

- **背景**：README 面向不会用 GitHub 的律师群体，但全文没有任何 `.exe` / `.dmg` 下载入口，只有「交给 AI Agent 部署」与「自己开终端」两条路；虚构示例案卷也只以仓库相对路径出现，安装包用户无法取得。
- **README 补充（仅新增，未改动原有内容）**：
  - 顶部「数据只留在你自己的电脑里」之后新增 **「不想碰代码？直接下载安装包」** 一节，给出 [最新发布页](https://github.com/Wujiamu/PlainFolio/releases/latest) 链接、双端文件名对照表、未签名安装包的首启放行步骤（macOS 右键打开 / Windows SmartScreen「仍要运行」）、`SHA256SUMS.txt` 校验提示与数据目录位置。
  - 「首次在本机安装准备」节首加一行跳转说明：已用安装包的用户可整段跳过，源码部署保留给 Intel Mac / Linux / 自定义模块。
  - 「建议先用内置虚拟案卷试用一遍」拆为「用安装包的用户」与「用源码部署的用户」两条，前者指向发布页的 `示例案卷-0.1.0.zip`。
- **CI 发布任务补充**（[release-installers.yml](.github/workflows/release-installers.yml)）：`publish-release` 增加 checkout 与示例案卷打包步骤，产出 `PlainFolio-Sample-Case-<版本>.zip`（10 份虚构材料 + 「怎么用.txt」四步引导），与 `.exe` / `.dmg` 一并上传并由 `sha256sum *` 生成 `SHA256SUMS.txt`。
  - 打包使用 Python `zipfile` 而非 `zip` 命令：后者在 macOS/Linux 不写 UTF-8 标志，Windows 资源管理器解压后中文文件名乱码。已实测产物 16 条目全部带 UTF-8 标志、11 个文件齐全。
- **验证**：`tests/test_repo_hygiene.py` + `tests/test_packaging_runtime.py` **47 passed**；工作流 YAML 解析通过；打包与校验脚本在隔离目录按 GitHub Actions 同序实跑（含 `sha256sum *` 与 4 个附件清单）通过。
- **发布状态**：本轮期间先按用户裁定暂缓；2026-11-30 用户改定「一并推送」，随即将 `v0.1.0` 标签移指 `6a52cbe`、推送 main 与标签，由标签触发 CI run `46387647392` 构建双端安装包与示例案卷并创建 Release，README 的下载入口随之生效。
- **演示视频上 Release 的路径已就绪**（同日追加）：新增 [publish_release.sh](scripts/publish_release.sh)，一条命令完成「触发 CI 构建并发布 → 补传演示视频 → 把视频 sha256 追加进 `SHA256SUMS.txt`」，支持 `--dry-run` / `--video none`；标签与 HEAD 不一致时中止并要求确认。README 的视频链接同步写明文件名与规格。详见 [PACKAGING.md 7.1](docs/PACKAGING.md)。视频（150 秒 / 1920×1080 / 60fps / H.264+AAC / 40 MB）仍在本地 `demo-video/out/`，由本脚本补传。
- **附件名可以全 ASCII，但文件名不能**（2026-11-30 真实发布实测）：GitHub 在上传时会剥离附件名里的非 ASCII 字符——首个 v0.1.0 Release 里 `示例案卷-0.1.0.zip` 被存成了 `-0.1.0.zip`；原始 API 同样如此（`中文.txt` → `default.txt`）。因此发布脚本与工作流统一改用 `PlainFolio-Sample-Case-<版本>.zip` 与 `PlainFolio-Demo-1080p60.mp4`，**包内中文文件名不受影响**（压缩包内容与哈希均正确）。
- **发布已在 2026-11-30 完成**：`v0.1.0` 标签移指 `6a52cbe`，CI run `46387647392` 构建双端安装包与示例案卷并创建 Release。
- **注意**：`gh` 当前凭据曾失效（`gh auth status` 报 token invalid），发布前需先 `gh auth login`。

## 2026-11-27 · 模块化拆分与按需分发架构（`v0.1.0` + `0009_case_metadata` · 零迁移已验收封板）

- **版本基线与定位**：零数据库迁移（维持 `0009_case_metadata`）；保持完整离线工作台、PG18 底座及 `cd backend && uv sync --locked` 体验不变，同时面向已有自定义工作流/Agent 的律师拆出可独立选装的零数据库内核包与插件。关联变更单见 [20261127-模块化拆分与按需分发架构](docs/archive/changes/20261127-模块化拆分与按需分发架构.md)。
- **工作台模块开关与 MCP Toolsets**：
  - 后端新增 [modules.py](backend/src/legal_workbench/modules.py)（`core` 必选，`notes`/`evidence`/`graph`/`claims`/`progress`/`time` 可选），支持 `LWB_ENABLED_MODULES` 与 `LWB_MCP_MODULES`；新增 `GET /api/v1/modules`（同步刷新 [openapi.json](docs/openapi.json) 与 [types.ts](frontend/src/api/types.ts)）与 `require_module` 路由守卫（关闭模块返回 404 `not_found`）；延迟导入 `errors` 保持 `scripts/lwb` 在系统裸 `python3` 下可用。
  - [mcp_server.py](backend/src/legal_workbench/mcp_server.py) 为全部 57 个工具建立 `TOOL_MODULES` 映射并新增 `build_server()` / `--modules`，按模块裁剪工具集同时保留 `_enforce_case_fence` 单案硬围栏。
  - 前端新增 [modules.tsx](frontend/src/modules.tsx)，在 [CaseNavBar.tsx](frontend/src/components/CaseNavBar.tsx)、[App.tsx](frontend/src/App.tsx)、[CaseWorkspacePage.tsx](frontend/src/pages/CaseWorkspacePage.tsx) 与 [CaseProgressPage.tsx](frontend/src/progress/CaseProgressPage.tsx) 实现导航过滤、禁用路由守卫、禁用页签回落与探测失败安全全开。
- **三个零数据库独立分发插件（注册于 [.agents/plugins/marketplace.json](.agents/plugins/marketplace.json)）**：
  - `plainfolio-legal-sops`（[plugins/plainfolio-legal-sops](plugins/plainfolio-legal-sops/README.md)）：零代码依赖的通用版《非标表格确定性 Python 算账规程》与《对外图表实质复核规程》。
  - `plainfolio-dossier`（[packages/plainfolio-dossier](packages/plainfolio-dossier/README.md) + [plugins/plainfolio-dossier](plugins/plainfolio-dossier/README.md)）：零数据库法院自动装卷内核（7 项最小依赖、`mcp>=1.30.0,<2`、方案 A 默认 CWD 围栏与原件只读校验、JSON/CSV 清单、CLI + 4 工具 stdio MCP）；工作台 [dossier_export.py](backend/src/legal_workbench/dossier_export.py) 改为薄适配层。
  - `plainfolio-parse`（[packages/plainfolio-parse](packages/plainfolio-parse/README.md) + [plugins/plainfolio-parse](plugins/plainfolio-parse/README.md)）：零数据库离线阅卷解析内核（6 项核心依赖 + `[ocr]` 可选扩展、缺 OCR 优雅降级、Markdown 锚点导出、分币种金额/日期、跨文件强指纹碰撞、表格列预览、方案 A 围栏、CLI + 6 工具 stdio MCP）；工作台 `parsing/*`、[textnorm.py](backend/src/legal_workbench/textnorm.py)、[search.py](backend/src/legal_workbench/search.py)、[graph_assist.py](backend/src/legal_workbench/graph_assist.py) 与 [table_graph_import.py](backend/src/legal_workbench/table_graph_import.py) 均改为复用内核。
- **验证与实机烟测（全部退出码 0）**：
  - 全量后端＋两独立包回归：**877 passed, 1 skipped**（含 `plainfolio-dossier` 20 项、`plainfolio-parse` 32 项）；`modules.py` 延迟导入修复后受影响 10 个测试集复测 **238 passed**（含 `test_modular_phase1.py` 29 项）；前端 `npm test -- --run` **59 文件 421 passed**＋`npm run build` 通过；`stage_bundle.py --dry-run` 与 `test_repo_hygiene.py` 通过。
  - 零数据库隔离安装（`/tmp` 独立环境）：`plainfolio-dossier` 与 `plainfolio-parse`（不装 `[ocr]`）均不含 `sqlalchemy`/`psycopg`/`fastapi`/`rapidocr_onnxruntime`/`alembic`，CLI 与 stdio MCP 实跑 `acceptance_simulation/dossier` 样本通过。
  - 三项本机实机烟测（本地留证 `docs/reports/20261127-模块化拆分与按需分发实机烟测.md`）：① PyInstaller `6.22.3` 基于 [plainfolio.spec](packaging/plainfolio.spec) 真实冻结构建并通过 `--version`/`--run-cli`/`--run-mcp`（57/18 工具）烟测；② 三套 `run-mcp.py` 真实 stdio 握手保留调用方 CWD，且隔离 `CODEX_HOME` 下 `codex plugin marketplace add` / `codex plugin add` 全部 4 个插件启用成功；③ 隔离库 `legal_workbench_smoke` 上 Chromium 浏览器实测 `LWB_ENABLED_MODULES=core,evidence` 导航过滤、`/progress` 守卫与 `?view=analysis` 自动回落正常。
- **已知边界**：Windows 宿主机真机 NTFS Junction 与外部大模型多轮会话待按既有清单另验；两独立包锁定 `mcp>=1.30.0,<2`。

## 2026-11-25 · Apache-2.0 许可切换、导出文件标准元数据与双端安装包 CI 构建（`0009_case_metadata` · 零迁移源码完成）

- **开源许可调整（`ca22d98`）**：将 [LICENSE](LICENSE) 由 MIT 切换为 Apache License 2.0，新增 [NOTICE](NOTICE)，同步更新 [plugin.json](plugins/plainfolio/plugin.json) 的 `license` 字段。
- **导出物标准来源元数据（`d3ce5d3`）**：[dossier_export.py](backend/src/legal_workbench/dossier_export.py) 导出的合订 PDF 与分项 PDF 写入标准 `/Creator`、`/Producer`（`PlainFolio (素章) <version>`）、`/Title`、`/Subject` 与时间戳，`01_证据目录.docx` 更新 `docProps/core.xml` 与 `app.xml`（保留用户非 PDF 原件字节不变）；[exportMeta.ts](frontend/src/ui/exportMeta.ts) 为关系图与诉请瀑布图导出 SVG 写入标准 W3C Dublin Core `<metadata>`（后端 `test_dossier_export.py` 7 passed，前端 `exportSvg.test.ts` & `exportClaimsSvg.test.ts` 12 passed）。
- **GitHub Actions 双端打包流水线与 macOS `.dmg` 实机校验（`9542421`..`df4210b`）**：
  - 新增 [.github/workflows/release-installers.yml](.github/workflows/release-installers.yml)，在 `windows-latest` 与 `macos-15` 云端分别组装 EDB PostgreSQL `18.3-1`、RapidOCR 模型与 PyInstaller 6.x，产出的 `PlainFolio-Setup-0.1.0-x64.exe`（~140 MB）与 `PlainFolio-0.1.0-macos-arm64.dmg`（~343 MB）均通过各自系统下的冻结态烟测（`--version`、`--init-only`、`--start-db`、`--run-doctor`、`--run-cli check-consistency`、`--run-cli agent-status`、`--stop`）。
  - macOS 本机安全验证（Run `45628787812`）：完成 `.dmg` SHA-256 校验、只读挂载、`arm64` 包体检查、`otool -L` 动态库可迁移性确认（仅系统库与 `@loader_path/../lib/...`，无 Homebrew/构建机硬编码路径）、隔离目录冻结态 `--version`/`--status`/内嵌 PG `18.3` 与 `run-mcp.py --print-plan` 检查，以及实际 `adhoc` 未签名状态核对。
- **仓库卫生门禁（治本）**：补齐本机文档漂移、清理 53 处指向被 `.gitignore` 排除的 `docs/reports/` 的 GitHub 404 链接，并新增 [test_repo_hygiene.py](backend/tests/test_repo_hygiene.py) 校验 Markdown 站内链接可追踪、多处版本号同步、主依赖与 `docs/REUSE.md` 对齐以及活跃变更单状态。
- **未完成边界**：安装包尚未代码签名/公证（macOS 首次启动需绕过 Gatekeeper，Windows 需过 SmartScreen）、尚未发布 GitHub Release，且尚未在干净 macOS 账户走完图形化双击冷启动建库及在真实 Windows 宿主机安装验收。

## 2026-11-25 · Agent 访问硬围栏与授权收紧（路线 2 · `0009_case_metadata` · 零迁移源码完成）

- **版本基线与兼容性**：零数据库迁移（维持 `0009_case_metadata`）；未改动 `.env`、`var/`、真实案件数据或网页端行为。关联变更单见 [20261125-Agent访问硬围栏与授权收紧](docs/archive/changes/20261125-Agent访问硬围栏与授权收紧.md)。
- **默认锁死＋单案授权（后端 / MCP）**：
  - 新增 [agent_access.py](backend/src/legal_workbench/agent_access.py)：策略文件默认 `<工作台目录>/var/runtime/agent-access.json`（**默认不存在 = `deny_all`**），原子写入、权限 `0600`，只含 `mode` / `allowed_case_ids` / `allow_create_case` / `updated_at`，无凭据、无案件正文；文件损坏、缺字段或含非法 UUID 一律降级 `deny_all`。
  - [mcp_server.py](backend/src/legal_workbench/mcp_server.py) 的 **52 个带 `case_id` 工具全部套 `_case_guard`**，在开会话与任何服务调用之前校验 UUID 与授权；`list_cases` 在 `deny_all` 下只允许 `limit=0` 探活、在 `allowlist` 下只返回已授权案件（`total` 仅计授权范围，新增 [cases.list_cases_by_ids](backend/src/legal_workbench/cases.py)）；`create_case` 默认拒绝；新增只读自检 `get_access_policy`；模块导入期 `_enforce_case_fence()` 缺一个围栏即启动失败。**不暴露任何授权/解锁工具。**
  - 承办人本机授权命令：`scripts/lwb agent-status|agent-grant <case_id>|agent-revoke <case_id>|agent-lock|agent-allow-all --confirm`（实现集中在 [agent_access_cli.py](backend/src/legal_workbench/agent_access_cli.py)，打包态用 `<可执行文件> --run-cli agent-*`）；`agent-allow-all` 不带 `--confirm` 拒绝执行并退出码 2。
- **移除常驻 DSH Cordis 插件**：删除 `plugins/dsh-plainfolio/` 整目录（源码、构建产物、依赖与测试，`git ls-files` 为空，无用户业务数据）；变更单标记废弃并保留调研留痕；DSH 改为按需使用通用 `@deepseek-ai/dsh-mcp-client` stdio 配置，受同一门禁约束。
- **业务 Skill 全面收紧**：五份 Skill（`plainfolio-workbench`、`legal-workbench-cli`、`chart-substantive-review`、`nonstandard-table-script-sop`、`legal-workbench-e2e-acceptance`，共 10 个镜像文件）正文最前面统一加入「授权前置与硬围栏纪律」：禁止默认连接/探测/列举、必须先申请授权（目标案件＋模型合规性＋本机 `agent-grant`）、`forbidden` 必须停下不得绕过、结束提醒 `agent-revoke`/`agent-lock`。
- **验证**：后端真实 PG18 全量 **792 passed, 1 skipped**；本轮受影响 7 个测试集 **180 passed, 1 skipped**；新增 [test_agent_access_gate.py](backend/tests/test_agent_access_gate.py) **58 项**（含 52 工具反射审计、无授权写工具断言、真实 stdio 握手、策略降级与权限、CLI 命令闭环、环境变量覆盖），并做四项反向验证（撤掉围栏/关掉导入审计、`allowlist` 换回未过滤查询、损坏文件降级为 `allow_all`）均能检出对应失败；`packaging/build_macos_dmg.py --dry-run` 与 `build_windows_exe.py --dry-run` 均 exit 0。仓库内不存在 `var/runtime/agent-access.json`，`plugins/dsh-plainfolio/` 已不存在。
- **未验证**：未在真实 Codex / DSH / Claude Desktop 客户端跑会话，未在 Windows 实机执行授权命令，本节点当时亦未真机构建安装包（安装包构建与冻结烟测已于同日后续 GitHub Actions CI 完成，见上方条目）。实机验收项见 [NEXT_STEPS](docs/NEXT_STEPS.md)。

## 2026-11-24 · 通用 Agent 插件包与桌面安装包打包工程（`0009_case_metadata` · 零迁移源码完成，待实机验收）

- **版本基线与定位**：零数据库迁移，保持现有本机 `127.0.0.1:8765` 源码运行环境与数据目录不变；两项功能均已完成源码与自动化验证，尚未在外部客户端与真机执行安装器验收。
- **通用 Agent 插件包（[20261124-通用Agent插件包](docs/archive/changes/20261124-通用Agent插件包.md)）**：
  - 实例发现与路径解耦：[config.py](backend/src/legal_workbench/config.py) 新增 `instance_config_path()` / `resolve_home_dir()` / `write_instance_pointer()`（仅写路径与时间戳，`0600` 无凭据）；[scripts/lwb](scripts/lwb) 新增 `register-instance`；[pyproject.toml](backend/pyproject.toml) 注册 `lwb-cli` / `lwb-mcp` / `lwb-doctor`。
  - 便携插件包：`plugins/plainfolio/`（`plugin.json`、`mcp.json`/`.mcp.json`、纯标准库启动器 `scripts/run-mcp.py`、三个面向律师的业务 Skill，排除内部验收 SOP）与本地市场清单 [.agents/plugins/marketplace.json](.agents/plugins/marketplace.json)（后继已由 2026-11-25 路线 2 收紧为默认锁死＋单案授权）。
- **桌面安装包打包工程（[20261124-桌面安装包打包工程](docs/archive/changes/20261124-桌面安装包打包工程.md) · [PACKAGING](docs/PACKAGING.md)）**：
  - 只读程序目录与可写数据目录解耦：新增 [runtime_paths.py](backend/src/legal_workbench/runtime_paths.py)，打包态数据落平台用户目录（macOS `~/Library/Application Support/PlainFolio`、Windows `%LOCALAPPDATA%\PlainFolio`），源码态严格回退 `ROOT`。
  - 新增桌面统一入口 [desktop_launcher.py](backend/src/legal_workbench/desktop_launcher.py)（冻结态 `--run-*` 自复用、首次自动建库初始化、升级前调用 `backup.py` 全量备份并校验后再迁移、单实例锁）与 `packaging/` 跨平台组装脚本（`stage_bundle.py`、`plainfolio.spec`、`build_macos_dmg.py`、`windows/plainfolio.iss`、`build_windows_exe.py`；卸载不删用户数据目录；干跑校验全部通过）。

## 2026-11-24 · 素章（PlainFolio）品牌重塑与五套实时主题切换（`0009_case_metadata` · **零迁移已应用至本机 `127.0.0.1:8765`**）

- **版本基线与兼容性**：零数据库迁移（维持 `0009_case_metadata`），桌面启动器文件名 `法律工作台.app` / `法律工作台.bat`、CLI `scripts/lwb` 及 `scripts/lwb-launch` 报错弹窗标题保持兼容不改名；网页前端产物 `frontend/dist/` 已重新构建并由本机服务 `127.0.0.1:8765` 直接提供。关联变更单见 [20261124-素章品牌重塑与五套主题切换](docs/archive/changes/20261124-素章品牌重塑与五套主题切换.md)。
- **品牌与图形**：
  - 全站更名为 **素章 · PlainFolio**，启用原创几何 Logo「编简成章」（三列素白简册 + 横贯封签与三枚穿绳孔），同步更新 [BrandMark.tsx](frontend/src/components/BrandMark.tsx)、[favicon.svg](frontend/public/favicon.svg)、`favicon.ico`、`apple-touch-icon.png`、`scripts/legal-workbench.ico`、`法律工作台.app/Contents/Resources/AppIcon.icns` 与 [banner.svg](docs/assets/banner.svg)。
- **五套可实时切换配色与 CSS 变量收敛**：
  - 新增 [theme.ts](frontend/src/ui/theme.ts)、全站 8 个顶栏 `<ThemeSwitcher />` 与 [index.html](frontend/index.html) 首屏防闪烁同步脚本，支持在 **宣素 · 青黛绛印（默认，低饱和古印泥）**、**全素 · 白纸浓墨（浅色顶栏）**、**汝素 · 天青砚灰**、**麻素 · 紫檀镇纸（低饱和老紫檀）**、**墨素 · 纯粹灰度（零彩色纯灰阶）** 间实时切换并持久化至 `localStorage('suzhang-theme')`（支持跨标签页 `storage` 同步）。
  - 将 [workbench.css](frontend/src/workbench.css)、[graph.css](frontend/src/graph/graph.css)、[claims.css](frontend/src/claims/claims.css)、[progress.css](frontend/src/progress/progress.css)、[CoverageMatrix.tsx](frontend/src/components/CoverageMatrix.tsx) 与 [tokens.ts](frontend/src/ui/tokens.ts) 收敛为语义 CSS 变量，同时保持 [exportSvg.ts](frontend/src/graph/exportSvg.ts) 与 [exportClaimsSvg.ts](frontend/src/claims/exportClaimsSvg.ts) 的对外呈递 SVG 为固定白底印刷色。
- **验证**：前端 `npx tsc --noEmit`、Vitest **58 文件 414 passed**（含 [theme.test.tsx](frontend/src/ui/theme.test.tsx) 4 项）与 `npm run build` 通过；`impeccable detect` 对 `workbench.css`/`BrandMark.tsx`/`theme.ts` 返回 `[]`；后端真实 PG18 全量 **632 passed, 1 skipped**，上传前双路独立代码审查并修复 DOCX XML 控制字符清理、装卷提前释放 `FOR SHARE` 锁、CSV 公式注入防护、PDF 渲染失败保留原件、多帧容错、OpenAPI 列表筛选参数补齐、主题浮层聚焦环对比度、概览页期限草稿保护与 `logo.svg` 替换等问题后，受影响 7 个后端测试集复测 **52 passed, 1 skipped**。

## 2026-11-24 · `0009_case_metadata` 首页案件元信息、筛选排序与自动装卷打通（**源码完成，本机库已迁移至 `0009_case_metadata`**）

- **版本基线与升级影响**：新增数据库迁移 [0009_case_metadata.py](backend/migrations/versions/0009_case_metadata.py)（向 `cases` 新增可空 `case_number`、`plaintiff`、`defendant` 与带 CHECK 约束的 `work_status`，默认 `'normal'`；升降级兼容存量记录）；迁移前完整备份位于 `var/backups/p6-20261124-0009/`（`complete: true`，`files: 13`），本机运行库已升至 `0009_case_metadata` 并通过 `check-consistency`（`ok: true`）。
- **核心能力**：
  - **首页工作台台账增强**：`cases` 表与工作表支持 `案号`、`原告`、`被告` 及 5 档固定办理状态（`正常推进` / `待补材料` / `待沟通/开会` / `待法院/对方` / `暂缓/中止`），新建弹窗与案件概览支持录入维护；工作表支持跨页全文关键词搜索（IME 安全）、状态/期限筛选、多列排序及行内 CAS 快速切状态（归档只读保护）。
  - **自动装卷预填打通**：[dossier_export.py](backend/src/legal_workbench/dossier_export.py) 导出 `00_证据合订卷宗.pdf` 封面与 `01_证据目录.docx` 时自动带入案件已登记的 `案号`、`原告` 与 `被告`；同步修复独立代码审查发现的标题含斜杠前缀丢失、空口令加密 PDF 二次解码失败、损坏图片降级及 Safari Blob 下载提前回收等问题。
  - **面向执业律师重写 README 与演示素材**：新增 [banner.svg](docs/assets/banner.svg) 与 4 个轻量演示 GIF，[README.md](README.md) 移除技术括号术语并更新「拖入本机」等表述，将用户提到的「阶段期限到期前 7/3/0 天兜底文件核查清单」记入 [NEXT_STEPS.md](docs/NEXT_STEPS.md) 候选需求。

## 2026-11-24 · 自动装卷导出（`0008_claim_amounts` · 零迁移源码完成）

- **版本基线与影响**：零数据库迁移（维持 `0008_claim_amounts`）；将 `reportlab>=5.1.0` 移入主依赖并新增 `pypdf>=5.0.0`，Mac/Windows 共用同一套后端装卷引擎与前端触发入口。
- **核心能力（参照中国法院纸质装订与电子诉讼规范）**：
  - 新增共享服务 [dossier_export.py](backend/src/legal_workbench/dossier_export.py)、HTTP 接口 `GET /api/v1/cases/{case_id}/evidence-catalog/bundle`、CLI 命令 `evidence-export-bundle` 及前端证据目录「一键装卷（ZIP）」按钮（支持已归档案件只读导出，仅纳入已确认分组/条目/绑定）。
  - 导出双场景 ZIP 卷宗包：
    1. `00_证据合订卷宗.pdf`：A4 幅面（宽图自动横向 A4）、左侧预留 20mm 装订线、封面＋两遍计算精确页码分组《证据目录》＋不占页码的证据分隔页＋PDF/图片原件居中缩放合并、右下角正文连续页码（`第 1 页` 起）、右上角严格留白预留法院归档编码区、树状 PDF 书签；DOCX/XLSX/TXT 等可编辑文件插入另附原件提示页。
    2. `01_证据目录.docx` / `01_证据目录.csv`：带精确合订本页码与提交人签章栏的可编辑法院表格目录。
    3. `02_分项证据材料/`：按 `证据组-序_安全名称` 统一重命名并按绑定起止页码裁切合并为单份 PDF 或保留原件，适配「人民法院在线服务」逐条上传（>50MB/100MB 自动提示）。
- **验证**：`cd backend && uv run pytest tests/test_dossier_export.py tests/test_evidence_catalog.py` **18 passed**；`cd frontend && npm test && npm run build` **57 文件 408 passed**；对已归档仿真案卷 `a6e460f4-a739-40a3-93fc-dedfdcb436dc` 实跑导出 20 页 PDF 并逐页渲染视觉复核通过。

## 2026-11-23 · `v0.1.0` 界面交互与导航打磨（**源码与前端构建完成**）

- **跨平台共用前端与交互修复**（macOS / Windows 共用一套 `frontend/` 代码，沿用 `undoShortcutLabel()` 平台键位与 `scrollbar-gutter: stable` 滚动条占位）：
  - **首页找回归档与清理演示入口**：移除首页主操作区 3 个开发期「原型 · 演示数据」入口；新增「查看已归档 / 返回在办案件」切换按钮调用 `casesApi.list(..., true)` 展示已归档案件与归档日期。
  - **全工作区共享案件导航栏**：抽取 [CaseNavBar.tsx](frontend/src/components/CaseNavBar.tsx) 统一复用至主工作区、办案进度、关系图、证据目录与诉请金额 5 个案件路由（补入「办案进度」），切工作区页签同步写入 URL `?view=`，主工作区归档时增加带取消归档入口的只读提示横幅。
  - **办案进度与关系图排版及细节**：`.h-tree` 改为纵向分列多根程序并补 `flex-shrink: 0` 修复「二审」压盖「一审」；补齐进度页「结案归档」「一键确认/撤销」按钮样式；调大 `layout.ts` 节点高度与 `elk` 间距避免卡片遮挡边标签；修复选中图页签 `.muted` 对比度，限制 `.graph-review-list` `360px` 高度内滚动，默认折叠线型图例与真实案件页底部嵌套「案卷证据目录」；移除界面可见的 `import_material_id` 与 `seq=` 开发字段文案。
- **验证与未覆盖项**：前端 `npx tsc --noEmit`、`vitest run`（**57 文件 407 passed**）及 `npm run build` 全部通过；本轮未重启实机浏览器交互验证。

## 2026-11-23 · Windows 10/11 原生适配（**源码与 macOS 回归闭环，待 Windows 实机验收**）

- **版本基线与影响**：零数据库迁移（维持 `0008_claim_amounts`），兼容现有 macOS 运行环境与数据格式；已同步更新 [README.md](README.md)、[ARCHITECTURE](docs/ARCHITECTURE.md)、[AGENT](docs/AGENT.md)、[BACKUP_RESTORE](docs/BACKUP_RESTORE.md)、[TEST_REPORT](docs/TEST_REPORT.md)、[NEXT_STEPS](docs/NEXT_STEPS.md)、配套 Skill 模板及新增 [WINDOWS_CHECKLIST.md](docs/WINDOWS_CHECKLIST.md)，变更单见 [20261123-Windows适配](docs/archive/changes/20261123-Windows适配.md)。
- **核心跨平台修复**：
  - **OCR 超时跨平台**：`parsing/ocr.py` 在 POSIX 主线程保留 `SIGALRM`，在无 `SIGALRM`（Windows）与非主线程下改用守护工作线程限时等待（`threading.Event.wait`），超时统一抛 `TimeoutError`、原业务异常原样传播。
  - **PostgreSQL 工具探测与区域设置**：`config.py` 新增 `Settings.pg_bin`、`resolve_pg_bin()` 与 `pg_env()`（读取 `.env`/环境变量 `LWB_PG_BIN`，自动探测 Homebrew / `C:\Program Files\PostgreSQL\18\bin` 等路径；Windows 不再强设 `LC_ALL=en_US.UTF-8` 并显式启用 `PGCLIENTENCODING=UTF8` / `PYTHONUTF8=1`）；`backup.py`、`cli.py`、`doctor.py` 统一采用 UTF-8 子进程解码与 `PG_BIN` 解析，`cli.py` 与 `mcp_server.py` 启动时重配标准流为 UTF-8。
  - **NTFS 路径安全与链接拦截**：`storage.py` 的 `safe_name` 先清理空白与截断后再结合 `ntpath.isreserved()` 拦截 Windows 保留设备名（含 `CON .txt`、`CONIN$`、`COM¹` 等变体）与非法字符；`managed_path`、`verify_backup`、`imports.py`、`materials.py` 拦截反斜杠/盘符越界、统一用 `is_relative_to()` 与 `is_link_or_junction`（覆盖 NTFS 目录 Junction），`app.py` 规范化 `frontend/dist` 校验。
  - **生命周期与桌面入口**：新增根目录双击启动器 `法律工作台.bat`（CRLF、纯 `goto` 分支避免括号块编码问题、通过 `pythonw.exe` 无黑框拉起）与命令行包装 `scripts/lwb.cmd`；`scripts/lwb` 支持 `.venv` Python 直调、Windows `initdb --locale-provider=builtin --builtin-locale=C.UTF-8`、`SIGBREAK` 清理、`subprocess.run` 替代 `os.execvpe` 及失败命令口令脱敏；`scripts/lwb-launch` 跨平台改用 `msvcrt.locking`（`LK_NBLCK`）、`CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW`、`os.startfile` 与 `MessageBoxW`；语料与验收脚本（`build_corpus.py`、`generate_dossier.py`、`rehearse_backup_restore.py`、`run_acceptance.py`、`generate_protocol.py`）消除 `/tmp`、`rm -rf`、`ps` 与 macOS 专属字体硬编码。
  - **前端平台提示**：新增 `frontend/src/ui/shortcuts.ts`，界面撤销提示按平台自适应展示 `⌘Z` 或 `Ctrl+Z`，CSS 与 SVG 导出字体栈补充 `"Segoe UI"`，并重编 `frontend/dist`。
- **验证与已知边界**：
  - macOS 本机全量后端 **622 passed, 1 skipped**（唯一 skip 为仅限真 Windows 的 `test_real_windows_ntfs_junction_rejected`）、前端 **57 文件 405 passed** + `tsc --noEmit && vite build` 通过、`scripts/lwb doctor` 与 `generate_dossier` PDF 烟测通过；经过两轮独立代码审查并修复全部中/低优先级问题后签收闭环。
  - **未验证边界**：因当前工作机为 macOS，尚未在真实 Windows 10/11 宿主机执行实机全流程运行，待按 [WINDOWS_CHECKLIST.md](docs/WINDOWS_CHECKLIST.md) 完成真机验收。

## v0.1.0 (2026-11-23) · 首个开源里程碑发布准备

- **桌面启动器断库恢复修复**：`scripts/lwb` 新增幂等 `start-db` 子命令；`scripts/lwb-launch` 在检测到网页在线（`/api/v1/health` 200）但数据库未就绪（`/api/v1/cases` 失败）时自动执行 `scripts/lwb start-db` 并恢复 `scripts/lwb worker`，拉起失败时立即提示而非空等 45 秒；补充 [test_lwb_launch.py](backend/tests/test_lwb_launch.py) 4 项回归单测。
- **GitHub Public 开源仓库准备**：新增 MIT [LICENSE](LICENSE)，重写面向外部读者的 [README.md](README.md)，加固 `.gitignore`（排除 `node_modules/`、`docs/reports/`、`docs/backups/`、`.impeccable/` 等本机大体积验收归档与历史配置备份），完成文档及桌面脚本中个人本机路径与个案名称脱敏，并同步 L0/L1 基线至 `v0.1.0`。

## 2026-11-23 · 实机验收九项缺陷修复（**源码交付，零迁移已应用至本机 127.0.0.1:8765**）

- **版本基线与升级影响**：零数据库迁移（维持 `0008_claim_amounts`），既有业务数据与已归档专案快照完好；升级前完整备份位于 `var/backups/p6-20261123-130158/`（`complete: true`，`files: 13`，含 `previous-source.tar.gz` 与 `previous-dist/`）。回退时停止服务、恢复 `previous-source.tar.gz` 与 `previous-dist/` 并重启 `scripts/lwb start`。
- **修复与增强**：
  - **归档只读防穿透**：`source_notes.py`（`create_annotation` 在 PDFium 前预检 `archived_at` 并与 `review_annotation` 统一用 `lock_case_writable`）及 `analysis.py`（`save_analysis`/`review_analysis` 同步改用 `lock_case_writable`）阻止已归档案件通过 MCP/CLI 写入；工作台首页、材料详情、案件概览、检索保存、标注与进度页面全部禁用写控件。
  - **多币种表格导入与拆列检索**：`table_graph_import.py` 与 `TableImportDialog.tsx` 新增 `currency_col`、按币种分桶汇总及 `currency_conflict_same_pair` 同对跨币种拦截（支持 `HK$`/`US$` 与存量无币种关系续写）；`search.py` 新增表格拆列币种金额提取（支持 `=>` 公式缓存并防止相邻年份/回单号误抽）。
  - **解析分类、引证定位与画布修复**：损坏 PDF 改归 `PARSE_FAILED`；`chart_export.py` 扩展导出定位字段并输出 DOCX 段落与 TXT 行号；`GraphCanvas.tsx` 修复实体卡 `出处` 计数并实现同对双向/多边曲线及标签分道偏移；`cli.py` 支持 `save-analysis --content-file` 单独传参并互斥校验。
- **验证与已知边界**：后端 **611 passed**（含 `test_acceptance_fixes_20261123.py` 10 项）、前端 **56 文件 403 passed** + `tsc --noEmit && vite build` 通过、两轮独立代码审查签收闭环；正式 `127.0.0.1:8765` 升级后 `check-consistency`（`ok: true`）、CLI/服务拒写及只读核对、内置 Chromium 四页实机复测通过。已知边界：已归档专案未对历史解析快照重跑覆盖（拆列检索与损坏 PDF 分类以隔离 PG18 + Worker 端到端测试为准）；Safari 实机未测。详见 2026-11-23 TEST-ONLY 实机验收修复与正式应用报告（本地归档 `docs/reports/20261123-TEST-ONLY-实机验收修复与正式应用.md`）。

## 2026-11-22 · 图表程序化能力与对外引用导出（**源码交付，零迁移已应用至本机 127.0.0.1:8765**）

- **版本基线与升级影响**：保持零数据库迁移（`0008_claim_amounts` 不变），不改动现有表结构与既有材料/案件数据；升级前已校验备份位于 `var/backups/p6-20261122-164747/`（`complete: true`，`files: 2`，含 `previous-source.tar.gz` 与 `previous-dist/`）。回退时停止 Web/Worker，恢复 `previous-source.tar.gz` 与 `previous-dist/` 并重启 `scripts/lwb start`（或以 `restore` 在空库空目录恢复）。
- **已应用核心能力（Wave 1–3）**：
  - **一源三态导出与硬门禁（1A）**：支持关系图与诉请金额瀑布图按 `working`（工作简洁态）、`client`（客户沟通态，自动剔除待定提案/`ruled_out`/内部备注并附 `[1]..[N]` 角标与精简脚注）、`court`（当庭呈递态，强制绑定不可变快照与硬门禁拦截，调用 `evidence_catalog.resolve_labels()` 解析实时编号）导出 SVG/PNG 及配套 Markdown/CSV《图示引用索引附表》，新增只读审计包 CLI/MCP 命令 `export-chart-audit-bundle`。
  - **共现秒查与阅卷入图（1B）**：支持画布双主体主名＋别名全案共现秒查（同段优先＋金额/日期精确值关联），以及检索命中/原文预览/标注旁“送入关系图”一键预填建边。
  - **只读防漏审计与健康格子图（1C）**：新增材料覆盖缺口分类与健康格子图、高确定性孤儿机构差集、跨材料强指纹碰撞（手机号、统一社会信用代码、含银行上下文银行账号、电子邮箱；排除 18 位身份证号等误报）。
  - **候选主体消歧台与表格列映射（Wave 2）**：文书首部主体与简称自动提取消歧；XLSX/CSV 通用列映射导入（`Decimal` 精确计算转分，上限 50000 行，拦截覆盖已排除关系并单独汇总异常 `skipped_rows`）。
  - **外部 Skill 模板（Wave 3）**：新增 `docs/skills/chart-substantive-review/SKILL.md` 与 `docs/skills/nonstandard-table-script-sop/SKILL.md`。
- **实机联调修复**：定位并修复关系图自动排版 `save_layout` 返回 404（「主体不在本图」）缺陷（`httpExecutor.ts` 与 `graph.py` 统一兼容 `RelationGraphNode.entity_id`/`id`）。
- **验证与已知限制**：全量后端 **601 passed**、前端 **54 文件 398 passed**（`tsc --noEmit && vite build` 通过）；AC10 外部复核 Skill 实测准确检出全部 3 类预设错误；AC12 前后端独立双审闭环；隔离 Chromium 浏览器两轮 E2E 通过；正式环境升级后 `check-consistency`（`ok: true`）、40 张业务表行数与只读 HTTP 验收通过。未验证项：Safari 实机自动测试（60ms Safari 输入法保护窗口由组件单测覆盖）、760px 布局使用元素 `boundingBox().width` 与截图核对（沙箱禁 `page.evaluate`）、真实案件尚未试用。详见 图表程序化能力验收与正式应用（本地归档 `docs/reports/20261122-图表程序化能力验收与正式应用.md`）。

## 2026-11-22 · 关系图、证据目录、诉请金额及跨案期限正式上线

- 正式工作台从 `0006_case_archive_time` 升级到 `0008_claim_amounts`。首页启用真实跨案期限，案件工作区新增关系图、证据目录和诉请金额。
- 关系图显示实时目录编号，快照保留冻结时的编号和出处。目录可逐条复核、处理余项并保留已确认条目。定位页加载失败时可读原文件。
- 已校验升级前备份，旧案与受管文件数量一致。升级、只读验收和回退路径见 联合验收与正式升级记录（本地归档 `docs/reports/20261122-P5联合隔离验收.md`）。

## 2026-11-21 · 跨案期限时间轴及两项 P1 原型（源码已交付，隔离评审）

- 新增首页跨案期限时间轴与只读接口，覆盖全部在办案件。默认前 7 天至后 60 天，较早逾期另列，可筛选已完成期限并跳转案件概览。
- 新增主体关系图和诉请金额内存原型，首页设有演示入口。业务数据结构的实施从 P2 开始。
- 当时可从 [本机合成评审版](http://127.0.0.1:18170/) 打开。工作区源码可从验收记录所列基线回退，次日完成正式应用。详见 验收记录（本地归档 `docs/reports/20261121-期限时间轴与可视化原型验收.md`）。

## 2026-11-20 · P6 后验收：图形视图排序修复与验收脚本端口隔离（**已应用到本机运行环境**）

- 对尚未验收部分做实测验收：全量回归（后端 372、前端 170）、T19 验收脚本 13 项判定、备份恢复演练、正式服务 8765 上归档/工时/进度命令/关联/撤销/Agent 徽标/回收站端到端（TEST-ONLY 案件，真实案件只读核对未变）。证据见 P6 后验收实测记录（本地归档 `docs/reports/20261120-P6后验收实测记录.md`）。
- **修复 D1（用户可见）**：正式案件图形视图节点重叠——后端快照按创建序返回时子节点先于父节点，React Flow 按数组顺序解析父子关系失败。`buildGraphModel` 改为树先序重排；新增回归并反向验证。重建 `frontend/dist`（新壳 `index-CkqSnLXQ.js`）并由 8765 下发，旧产物另存 `var/backups/p6-20261120-184126/frontend-dist-pre-graphfix.tar.gz`。浏览器若仍显示旧版请硬刷新一次（⌘⇧R）。
- **修复 D2（验收脚本）**：`run_acceptance.py` 网页并发节改用空闲端口并校验子进程存活，杜绝正式服务在跑时误打生产库。
- **Safari 实机已补齐（2026-11-20 晚）**：用户开启「允许远程自动化」后，safaridriver（Safari 27.2）直连 8765 实测 14 类检查全过——图形零重叠（D1 修复生效）、归档只读、工时弹窗、`<dialog>` 模态焦点、Esc、输入法合成事件、⌘Z 撤销、黄/绿徽标、760px 半屏。截图与数据见 P6 后验收实测记录第 6 节（本地归档 `docs/reports/20261120-P6后验收实测记录.md`）。
- 遗留：真实中文输入法、真实案卷试用仍需用户侧条件；迁移 0006/归档守卫/工时口径的独立复核已委派，结论待回。

## 2026-11-20 · 办案进度、结案归档与工时（**已应用到本机运行环境**）

- 办案进度可视化 P2–P4：迁移 `0005_case_progress`（通用节点树、类型化关系、业务关联、变更记录、案件级序号）、进度服务与 HTTP/MCP/CLI 入口、案件进度页（大纲/图形视图、待确认面板、分区撤销）。迁移 `0006_case_archive_time` 新增结案归档（`cases.archived_at`）与工时记录（`time_entries`）。
- 结案归档是案件级操作，按钮在树状图之外；归档后进度、材料、办理信息与工时只读，可从首页隐藏并取消归档。
- 工时：计时器（0.25h 向上取整）、补录（0.25 步进）、日视图与按标题汇总，均由标题行「工时」按钮弹出。
- 后端 372 项、前端 169 项测试通过；隔离实例（端口 8799、独立库 `legal_workbench_p5`）上 Chromium 与 WebKit 双引擎实测通过；备份恢复演练覆盖归档与工时数据。证据见 P5 隔离验收与恢复演练（本地归档 `docs/reports/20261120-P5隔离验收与恢复演练.md`）。
- **已应用（2026-11-20）**：升级前备份 `var/backups/p6-20261120-184126/`（`complete: true`，另存旧 `frontend/dist`）；`0004_case_workbench → 0005 → 0006`，`progress backfill: 1 case(s) instantiated`；重建 `frontend/dist` 并启动 8765（uvicorn＋worker）。现有 1 个案件保留、进度树 6 个默认节点，材料与业务数据未变。只读验收通过：`/api/v1/progress/rules` 由 404 变 200，进度页在 Chromium 渲染正常，工时与结案归档入口可见。升级步骤与回退办法见 [变更记录](docs/archive/changes/20261116-办案进度可视化.md)。
- 遗留：Safari 实机（macOS 自动化权限所限，以 WebKit 引擎替代）、真实中文输入法、真实案卷试用；本轮改动未获独立 Agent 复核（Codex 额度用尽）。

## 2026-11-15 · 前端选型与兼容修复

- 在 AGENTS.md 记录前端技术栈、浏览器兼容和本地构建规则。
- 案内检索采用原生表单提交，修复中文组词回车提前检索。材料字段使用单独的标签关联，启动样式与响应式布局归入 CSS。
- 升级至 Vitest 5.1.0 并移除 Vitest UI。Vite 6.4.6 由构建和测试共用。前端 28 项测试和构建通过，锁文件 npm 审计为 0 项。
- 新静态构建已在本机 8765 提供，浏览器只读验证通过。依赖和构建回退副本在 `/private/tmp/lwb-web-modern.s8UlXv/baseline`，旧哈希静态资源仍可读。使用真实案卷的验收按原安排暂缓。详见 [测试报告](docs/TEST_REPORT.md#前端测试)。

## 2026-11-14 · 诉讼工作台 UI 重构

- 新增案件工作表、案件概览、节点和期限登记，首页呈现下一步工作及最近一条未完成期限。
- 新增固定版本的 PDF 页和图像预览、材料取得方式，以及 Agent 与人工标注和人工复核。
- 已升级本机工作台至 `0004_case_workbench`。案件工作表通过实际页面的只读检查。应用与备份记录见 [变更记录](docs/archive/changes/20261114-诉讼工作台UI重构.md)。
- 恢复使用升级前的数据库及受管目录备份。升级操作见 [README](README.md)。
