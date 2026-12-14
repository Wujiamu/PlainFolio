# 备份与恢复

适用基线为 `v0.1.1` + `0015_annotation_frame`。本机实际升级和最新备份见 [后续步骤总台](NEXT_STEPS.md)。

本工具只做本地、单用户备份。备份是数据库自定义格式转储加上全部受管文件的副本，并附带一份可校验的清单。恢复只接受本工具生成的备份，且只写入空数据库与空数据目录。

## 命令

```sh
cd backend
# 备份（目标目录必须为空，且不得位于 DATA_ROOT 内）
.venv/bin/python -m legal_workbench.cli backup --destination /Volumes/备份/lwb-2026-11-10

# 只校验，不恢复
.venv/bin/python -m legal_workbench.cli verify-backup --destination /Volumes/备份/lwb-2026-11-10

# 恢复到空数据库与空目录（两者都必须为空）
.venv/bin/python -m legal_workbench.cli restore \
  --destination /Volumes/备份/lwb-2026-11-10 \
  --data-root /Volumes/新盘/lwb-data
```

升级前先备份到空目录，再用 `verify-backup` 核验。清单为 `complete: true` 后，回到项目根目录执行 `scripts/lwb migrate`。由 `0009_case_metadata` 升级时将逐段应用到 `0015_annotation_frame`。升级前的备份配合对应版本的源码和构建，可按下文在空库、空目录恢复。2026-12-05 本机升级前保存了 `previous-release-source.tar.gz` 与 `previous-dist/`，由 `previous-build-sha256.json` 记录哈希。回退演练用 `0012_bbox_review_workbench` 的备份恢复到空环境，再用对应的旧服务验证网页和数据库读取。补充保全的未登记文件在 `unregistered-files/`，按同级哈希清单单独核对。

`pg_dump`、`pg_restore` 和 `psql` 由 `LWB_PG_BIN`、系统 PATH 或平台标准目录解析。缺失时报 `dependency_missing`。Windows 下 `DATA_ROOT` 须位于支持同卷 `os.link` 的 NTFS 分区。

## 备份做了什么

顺序固定，不可调换：

1. 由当前备份独占设置持久维护标志 `maintenance_state.active = true`。业务写入立即返回 `maintenance`（HTTP 503），常驻 worker 暂停，等待维护结束后继续。
2. 取维护排他锁，等待已在进行中的写入退出共享锁（默认 `lock_timeout` 60 秒）。
3. `pg_dump --format=custom --no-owner --no-acl`。
4. 逐个复制受管文件（原件、版本文件、分析正文和工作副本），复制前后各读一次源文件哈希；任何一次不一致即整次备份失败。
5. 写 `manifest.json`（schema 版本、应用版本、时间、数据库转储哈希与大小、每个文件的相对路径/大小/哈希）。
6. 删除 `INCOMPLETE` 标记，表示备份完整。
7. 当前备份解除自己设置的维护标志。

失败时保留 `INCOMPLETE` 文件，该目录不可恢复。

### 备份不能阻止外部编辑

工作目录里的文件可能被 Finder、Word 或其他软件直接改写。维护标志只阻止**本服务**的写入，不会阻止外部程序。因此备份期间的校验只能保证"复制那一刻源文件与登记哈希一致"；若外部程序在复制后继续编辑，本次备份仍可能包含已被改动的字节。需要绝对一致时，先关闭其他会写入该目录的软件。

## 恢复做了什么

1. 校验完成标志、转储与文件哈希，以及清单路径。带有 `INCOMPLETE` 的备份会被拒绝。
2. CLI 核对 `LWB_MIGRATION_URL` 与 `LWB_DATABASE_URL` 指向同一个空库。正式路径 `DATA_ROOT` 必须不存在或为空。
3. 将文件复制到 `DATA_ROOT` 同级的暂存目录并逐个校验。
4. 使用迁移角色在同一数据库事务内恢复表和数据、重新授权 `lwb_app`、复位运行中的任务及维护状态。
5. 数据库提交成功后再移动暂存目录。若确认事务已回滚，清理本次暂存后可以重试。若事务结果未知，或数据库已提交但文件移动失败，错误会给出暂存目录。先核对数据库确实来自该次备份，再移动暂存文件。

恢复**不会**自动清空非空目标，也不会导入任意 SQL。

## 崩溃后如何安全解除维护

如果备份进程被强杀，数据库会停在 `maintenance_state.active = true`，服务拒绝一切写入。先确认没有备份仍在运行：

```sh
ps aux | grep -c "[l]wb.*backup"          # macOS / Linux
# tasklist | findstr /I python            # Windows（确认无备份脚本仍在运行）
ls /目标备份目录/INCOMPLETE               # 存在说明该次备份未完成，不可恢复
```

确认无备份进程后：

```sh
.venv/bin/python -m legal_workbench.cli clear-maintenance
.venv/bin/python -m legal_workbench.cli check-consistency
# Windows 请使用 .venv\Scripts\python.exe
```

`check-consistency` 核对数据库引用、文件哈希、孤立文件和暂存记录。`repair-consistency` 只发布和登记哈希一致的缺失文件。已发布但尚未关联材料的导入项会提示重试原任务，重试须另行执行。

## 演练记录

`scripts/rehearse_backup_restore.py` 为每次演练建立两个独立命名的临时数据库和目录。成功判据包括恢复后实际检索命中、文件哈希、一致性、归档案件和补录工时。以下为历史演练输出。

```
CONSISTENCY_BEFORE ok = True issues = 0 orphans = 0
MANIFEST verified: schema 0006_case_archive_time files 3
RESTORE: {"restored_files": 3, "schema_version": "0006_case_archive_time", ...}
RESTORED ARCHIVE/TIME: 2026-11-20 ... ('TEST-ONLY 阅卷', Decimal('0.25'), 'manual')
CHECKS: {case_id_identical: true, case_count_identical: true, material_count_identical: true,
         analysis_version_identical: true, no_running_jobs: true, maintenance_cleared: true,
         archived_case_restored: true, time_entry_restored: true, ...}
RUNNING JOBS: 0  MAINTENANCE: False
RESTORE_REHEARSAL_OK = True
RESTORED SEARCH literal = 1 amount = 1 amount_value = 100.000000
RESTORED CONSISTENCY ok = True issues = [] orphans = 0
```

最后一行是关键：恢复后**在新库上重新检索**仍能命中，说明索引与 segment 一起恢复了，而不只是行数对得上。

## 本机实际备份

| 日期 | 目录 | 用途 |
|---|---|---|
| 2026-11-20 18:41 | `var/backups/p6-20261120-184126/` | P6 升级前备份（schema `0004_case_workbench`，`complete: true`，另含升级前 `frontend/dist` 归档）。恢复需空库与空目录；升级已应用，保留至下一次完整备份后再议清理 |
| 2026-11-22 16:47 | `var/backups/p6-20261122-164747/` | 2026-11-22 图表程序化能力与对外引用导出正式应用前备份（schema `0008_claim_amounts`，`files: 2`，`verify-backup` 通过 `complete: true`，另含升级前 `previous-source.tar.gz` 与 `previous-dist/`）。回退时可停 Web/Worker 恢复代码构建或用空库空目录还原 |
| 2026-11-23 13:01 | `var/backups/p6-20261123-130158/` | 2026-11-23 实机验收九项缺陷修复正式应用前备份（schema `0008_claim_amounts`，`files: 13`，`verify-backup` 通过 `complete: true`，另含改前 `previous-source.tar.gz` 与 `previous-dist/`）。回退时停 Web/Worker 恢复代码构建并重启即可，或用空库空目录还原 |
