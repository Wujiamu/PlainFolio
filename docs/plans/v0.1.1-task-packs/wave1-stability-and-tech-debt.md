# Wave 1 任务包：底座稳固与技术债清理（零迁移 · 10 包）

> 所属手册：[v0.1.1 任务包总控手册](README.md) · 本批全部为零数据库迁移，除 `TP-1.7` 建议在 `TP-1.6` 之后跑页面测试外，其余任务包可在独立 worktree 高度并行。

---

## `TP-1.1`：消除工时拆分测试时钟依赖

- **推荐执行器**：Hermes (`legal_deepseek`)
- **前置依赖**：无
- **允许改动文件白名单**：
  - `backend/tests/test_archive_race_and_time_split.py`
  - `backend/tests/test_case_archive_time.py`
  - `backend/src/legal_workbench/time_entries.py`（仅当选择“向服务函数注入可选 `now` 参数”方案时允许）
- **禁止触碰黑名单**：`migrations/`、`models.py`、其他业务模块与无关测试
- **精确规格与边界**：
  - 当前 `test_archive_race_and_time_split.py` 第 352/390/409 行与 `test_case_archive_time.py` 第 125 行使用 `datetime.now(timezone.utc) - timedelta(...)`，在本地时间 00:00–01:00 运行必现跨午夜多切段失败。
  - 修复方案：在用例中固定参考时间到同一本地日中午（例如 `Asia/Shanghai` 当天 12:00 UTC+8），或通过 `monkeypatch` 固定计时模块取当前时间的辅助函数；保持 `time_entries.py` 对外生产行为 100% 不变。
  - 增加至少 1 个断言验证即便在 `TZ=Asia/Shanghai` 午夜前 00:05 场景下的行为仍受控（或显式边界测试）。
- **验收命令**：
  ```sh
  cd backend && TZ=Asia/Shanghai .venv/bin/python -m pytest -q tests/test_archive_race_and_time_split.py tests/test_case_archive_time.py
  cd backend && TZ=UTC .venv/bin/python -m pytest -q tests/test_archive_race_and_time_split.py tests/test_case_archive_time.py
  ```
- **熔断条件**：改动超过白名单或任一时区下出现失败，2 次不过即转 Executor。

---

## `TP-1.2`：消除迁移演练库并发/残留建库冲突

- **推荐执行器**：Hermes (`legal_deepseek`)
- **前置依赖**：无
- **允许改动文件白名单**：
  - `backend/tests/test_claims_migration.py`
  - `backend/tests/test_progress_migration.py`
  - `backend/tests/test_archive_time_migration.py`
- **禁止触碰黑名单**：`backend/migrations/`、`backend/tests/conftest.py`（共享 fixture 不改）
- **精确规格与边界**：
  - 三个迁移测试各自创建固定名演练库，连跑或重跑时偶发 `DROP/CREATE DATABASE ... WITH (FORCE)` 冲突。
  - 为每个迁移演练用例改用进程/随机后缀临时库名（如 `f"legal_workbench_drill_{uuid.uuid4().hex[:8]}"`），并在 `try ... finally` 中确保dispose 全部 `Engine` 连接后再执行 `DROP DATABASE IF EXISTS ... WITH (FORCE)`。
  - 绝不触碰真实业务库 `legal_workbench` 或主测试库 `legal_workbench_test`。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_claims_migration.py tests/test_progress_migration.py tests/test_archive_time_migration.py
  ```
- **熔断条件**：修改了 `conftest.py` 或迁移文件，或连跑 2 次任一失败。

---

## `TP-1.3`：补齐 `progress_link_dangling_node` 一致性回归

- **推荐执行器**：Hermes (`legal_deepseek`)
- **前置依赖**：无
- **允许改动文件白名单**：
  - `backend/tests/test_progress_consistency.py`
- **禁止触碰黑名单**：`backend/src/` 全部文件（仅补测试；若发现真实 bug 立即上报并熔断转 Executor）
- **精确规格与边界**：
  - 阅读 `backend/src/legal_workbench/consistency.py` 第 295 行附近 `_check_progress` 的 `progress_link_dangling_node` 检测分支，构造一个真实数据库测试场景（如通过直接 SQL 将关联节点置 `deleted_at` 软删，使 `progress_links` 指向已软删节点），断言一致性检查返回 `progress_link_dangling_node` 并准确标出案件与关联对象。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_progress_consistency.py
  ```
- **熔断条件**：触碰了 `src/` 文件，或发现一致性逻辑缺陷需改源码时立即上报转交 Executor。

---

## `TP-1.4`：`progress.add_node` 幂等命中已软删节点语义修复（N8）

- **推荐执行器**：Executor（涉及 `progress.py` 事务与返回值契约）
- **前置依赖**：无
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/progress.py`
  - `backend/src/legal_workbench/schemas.py`
  - `backend/tests/test_progress.py`
- **禁止触碰黑名单**：`migrations/`、`models.py`
- **精确规格与边界**：
  - 当前 `progress.add_node` 传入既有 `request_key` 且对应节点已被软删除（`deleted_at IS NOT NULL`）时直接返回旧快照，导致 Agent 误以为创建/生效成功。
  - 改为显式校验：幂等命中已软删节点时抛出明确 `WorkbenchError(ErrorCode.CONFLICT, ...)`（提示该 `request_key` 对应节点已软删除，如需恢复请调用 `restore_node` 或更换 `request_key`），不复活也不静默返回正常快照。
  - 保留未软删节点的既有幂等返回行为不变。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_progress.py tests/test_progress_transports.py
  ```

---

## `TP-1.5`：`progress.accept_all` 批量逐条审计增强（N7）

- **推荐执行器**：Executor（涉及 `progress.py` 与 `audit.py`）
- **前置依赖**：无
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/progress.py`
  - `backend/tests/test_progress.py`
  - `backend/tests/test_audit.py`
- **禁止触碰黑名单**：`migrations/`（不改 `audit_events` 表结构或闭集 `operation` 名称）
- **精确规格与边界**：
  - 当前 `progress.accept_all` 只记 1 条以首条变更 ID 为 `target_id` 的 `progress.accept_all` 审计事件。
  - 在不改动数据库表结构与闭集 `CHECK` 约束的前提下，在 `progress.accept_all` 中为本次确认的**每一条**变更记录各自写入一条 `progress.accept_all` 审计行（`target_type="progress_change"`、`target_id=str(change.id)`），确保只凭 `audit_events` 即可逐条还原全部确认集合，且保持不含材料正文。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_progress.py tests/test_audit.py
  ```

---

## `TP-1.6`：修复模块开关挂载前多余 `/analyses` 404 请求

- **推荐执行器**：Hermes (`legal_deepseek`)
- **前置依赖**：无
- **允许改动文件白名单**：
  - `frontend/src/pages/CaseWorkspacePage.tsx`
  - `frontend/src/pages/CaseWorkspacePage.test.tsx`
- **禁止触碰黑名单**：`frontend/src/modules.tsx`、`frontend/src/api/types.ts`、`backend/`
- **精确规格与边界**：
  - 11-27 浏览器烟测发现：当 `LWB_ENABLED_MODULES=core,evidence` 且直访 `/cases/<id>?view=analysis` 时，组件首次挂载在 `/api/v1/modules` 尚未返回 `ready=true` 前就触发了一次 `/analyses` 请求并收到 404，随后才自动切回 `material`。
  - 修复：在 `CaseWorkspacePage.tsx` 中，当 `modules` 尚未加载完成（或目标模块确定未启用）时，延迟/跳过非启用模块的初始拉取请求；加载完成且模块未启用时直接回落默认 `material` 页签而不发 404 请求。
  - 在 `CaseWorkspacePage.test.tsx` 中新增回归测试验证模块未启用时不会请求 `/analyses`。
- **验收命令**：
  ```sh
  cd frontend && npx vitest run src/pages/CaseWorkspacePage.test.tsx && npx tsc --noEmit
  ```
- **熔断条件**：改动超过白名单或引发其他页签加载倒退。

---

## `TP-1.7`：补充 `CaseProgressPage` 页面级交互回归测试

- **推荐执行器**：Hermes (`legal_deepseek`)
- **前置依赖**：`TP-1.6`
- **允许改动文件白名单**：
  - `frontend/src/progress/CaseProgressPage.test.tsx`
- **禁止触碰黑名单**：`frontend/src/progress/CaseProgressPage.tsx` 及其余源码（纯测试包）
- **精确规格与边界**：
  - 按 [NEXT_STEPS](../../NEXT_STEPS.md) 登记缺口，补充页面级测试覆盖：
    1. `ownChange` 归属判断与撤回栈 `undoAsync` 出栈；
    2. 并发/过期 `seq` 回退保护；
    3. 操作成功后旧 `loadError` 错误提示清除。
- **验收命令**：
  ```sh
  cd frontend && npx vitest run src/progress/CaseProgressPage.test.tsx
  ```
- **熔断条件**：修改了源码文件或引入真实网络依赖。

---

## `TP-1.8`：`GraphView` 右键菜单补齐关系/关联/恢复入口（R3-4）

- **推荐执行器**：Hermes (`legal_deepseek`)
- **前置依赖**：无
- **允许改动文件白名单**：
  - `frontend/src/progress/GraphView.tsx`
  - `frontend/src/progress/GraphView.test.tsx`
- **禁止触碰黑名单**：`CaseProgressPage.tsx` 以外的文件、`backend/`
- **精确规格与边界**：
  - 确认 `CaseProgressPage.tsx` 向 `GraphView` 传入的 `onRelationRequest` / `onLinkRequest` / `onRestoreRequest` 回调（先读取 `GraphView.tsx` 与 `CaseProgressPage.tsx` 确认现有 props），在 `GraphView` 右键上下文菜单中补齐与 `OutlineView` 对等的「添加关系」「关联材料/分析/标注」「恢复已删除节点（当节点处于回收态/支持恢复时）」入口，并在归档只读态下保持禁用。
  - 在 `GraphView.test.tsx` 补齐点击右键菜单触发对应回调的测试。
- **验收命令**：
  ```sh
  cd frontend && npx vitest run src/progress/GraphView.test.tsx src/progress/CaseProgressPage.test.tsx && npx tsc --noEmit
  ```
- **熔断条件**：擅自修改 props 接口导致 `CaseProgressPage.tsx` 编译报错且未收敛。

---

## `TP-1.9`：同节点双 diff 组合二次撤回兼容（R5-1）

- **推荐执行器**：Executor（涉及 `progress.py` CAS 撤回核心事务）
- **前置依赖**：无
- **允许改动文件白名单**：
  - `backend/src/legal_workbench/progress.py`
  - `backend/tests/test_progress_transports.py`
- **禁止触碰黑名单**：`migrations/`、`models.py`
- **精确规格与边界**：
  - 当一次删除/恢复阶段操作产生同一节点两条 diff（既让位又被 K3 联动）时，现行「撤回的撤回」按列表顺序逐条校验 CAS，第一条 `after_rev` 不等于当前 `revision`（因为同节点第二条又 +1）而被拒绝。
  - 调整 `revert_change` 校验逻辑：按 `(kind, target_id)` 聚合受影响节点，取**首条 `before_rev` 对比当前修订号**（正序应用）或**末条 `after_rev` 对比当前修订号**（逆序撤回），并在同一短事务内顺序执行、避免同节点 CAS 自撞，同时不破坏原有并发过期冲突检测。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_progress.py tests/test_progress_transports.py
  ```

---

## `TP-1.10`：定时备份与恢复演练调度模板生成脚本

- **推荐执行器**：Hermes (`legal_deepseek`)
- **前置依赖**：无
- **允许改动文件白名单**：
  - `scripts/generate_backup_schedule.py`（新增纯标准库只读模板生成器，不自动安装系统定时任务）
  - `backend/tests/test_backup_consistency.py`（或新增 `backend/tests/test_backup_schedule.py`）
- **禁止触碰黑名单**：`backend/src/legal_workbench/backup.py`、`scripts/lwb`、用户本机 `~/Library/LaunchAgents` 或 crontab
- **精确规格与边界**：
  - 按 [NEXT_STEPS](../../NEXT_STEPS.md) 建议第 3 项，提供纯模板输出脚本 `scripts/generate_backup_schedule.py`：支持 `--target launchd|cron|windows-task` 与 `--backup-dir <path>`、`--hour <0-23>`，**仅向 stdout 打印**对应平台的定时备份配置文本（macOS `plist`、POSIX `crontab` 行、Windows `schtasks` 命令），绝不写入系统调度目录，也不含任何数据库口令。
  - 单测验证三种平台生成内容格式合法、含正确 `scripts/lwb` / `cli.py` 与 `rehearse_backup_restore.py` 调用指引、无硬编码个人路径。
- **验收命令**：
  ```sh
  cd backend && .venv/bin/python -m pytest -q tests/test_backup_schedule.py
  ```
- **熔断条件**：尝试修改系统 `LaunchAgents`/crontab 或修改 `backup.py`。
