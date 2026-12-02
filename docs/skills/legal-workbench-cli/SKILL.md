---
name: legal-workbench-cli
description: 使用本机法律工作台 CLI 与同源 HTTP 上传入口查询已入库案件、材料、索引与来源，操作办案进度、主体关系图、证据目录、诉请金额及导出复核审计包。用户要求在本机法律工作台上查案、写回待确认提案或验收工作台时使用。
---

# 法律工作台 CLI 接入规范（基线 `0008_claim_amounts` + 图表程序化能力）

在本机工作台目录运行命令（无需依赖当前工作目录）：

```sh
"<PROJECT_ROOT>/backend/.venv/bin/python" -m legal_workbench.cli <子命令> [参数]          # macOS / Linux
# "<PROJECT_ROOT>\backend\.venv\Scripts\python.exe" -m legal_workbench.cli <子命令> [参数] # Windows
```

> 成功输出 stdout 单行 JSON（退出码 `0`）；业务错误输出 `{code, message, details}` 至 stderr（退出码 `2`）；未预期异常退出码 `1`。支持通过 `<子命令> --help` 核对精确参数。

## 授权前置与硬围栏纪律（必须先执行）

1. **禁止默认连接、探测或列举工作台**。即使对话里提到案卷，在用户明确授权前也不得调用 `list_cases`、`list-cases`、`search_case` 或任何带 `case_id` 的工具与命令。工作台默认 `deny_all`（全局锁死），未获授权时除 `list_cases(limit=0)` 连通探活外一律返回 `forbidden`。
2. **先向用户申请明确授权**，一次问清三件事：
   - 本次允许访问的**具体目标案件**（`case_id` 或案件名称）；
   - 当前所连接的对话模型**是否合规**接触该案材料——涉密、涉个人隐私或当事人禁止上云的案卷，**严禁**接入云端模型，只能用本机离线模型；
   - 请用户**本人在本机终端**执行 `scripts/lwb agent-grant <case_id>`（Windows 为 `scripts\lwb.cmd agent-grant <case_id>`；桌面安装包用 `<可执行文件> --run-cli agent-grant <case_id>`）临时放行该单案。授权只能由承办人本人执行，你不得代跑，也不得要求用户把命令交给你来执行。
3. **禁止绕过硬围栏**。若工具返回 `forbidden`（未获授权或处于 `deny_all`），立即停止该案的全部操作并如实告知用户「需由您在本机授权」。**严禁**改用 Shell / Python 直连数据库、读取 `var/data`、读取 `.env`、改写 `var/runtime/agent-access.json`，或改走 CLI / HTTP / 另一个客户端绕过门禁；这些做法一律视为越权。
4. **用完即锁**。任务结束回复用户时，提醒用户按需执行 `scripts/lwb agent-revoke <case_id>`（Windows 为 `scripts\lwb.cmd agent-revoke <case_id>`）收回该案权限，或执行 `scripts/lwb agent-lock` 全局锁死、收回全部权限。不要替用户判断「下次还要用，先留着」。

## 1. 连通性与案件管理

- **只读连通检查**：`list-cases --limit 0`（确认 PostgreSQL 在线，不拉取正式案件列表）。若数据库未运行，可先启动桌面「素章.app」（Windows 为「素章.bat」）或运行 `scripts/lwb start`（Windows 为 `scripts\lwb.cmd start`）后重试。
- **建案 / 列案 / 列材料 / 查覆盖**：
  - `create-case --title "案件名称"`
  - `list-cases --limit 20`
  - `list-materials --case-id <UUID>`
  - `index-status --case-id <UUID>`
  - `job-status --case-id <UUID> --job-id <UUID>` / `retry-job --case-id <UUID> --job-id <UUID>`
  - `run-worker`（仅当长驻服务未运行 worker 时手动消费一次队列；若正式 `scripts/lwb start` 已在线，单 worker 由 PostgreSQL advisory lock 守护，第二实例会自动安全退出）

## 2. 导入与浏览器上传入口说明

- `import --case-id <UUID> --source-path <DIR> --source-label <L> --request-key <KEY>` 仅读取 `.env` 中 `LWB_IMPORT_ROOTS` 显式允许的服务器目录；**当 `LWB_IMPORT_ROOTS` 未配置（为空）时，服务器目录导入默认被安全拒绝**。
- 在 `LWB_IMPORT_ROOTS` 为空时，应优先通过网页界面（`http://127.0.0.1:8765`）上传，或调用同源 multipart 接口 `POST http://127.0.0.1:8765/api/v1/cases/{case_id}/intakes/upload`（脚本调用非 GET 写接口须显式带请求头 `Origin: http://127.0.0.1:8765`，参数含 `case_id`、`source_label`、`request_key`、`relative_paths`、`files`）。

## 3. 检索、原件回读与分析留痕

- **四模式检索**：`search --case-id <UUID> --query <词> --mode literal|identifier|amount|date`（金额模式须显式传 `--currency CNY` 等三位大写币种）。
- **精确回读原文**：`read-source --case-id <UUID> --source-ref <SEGMENT_UUID> [--context-chars 200]`。
- **保存带引用分析**：`save-analysis --case-id <UUID> --title "..." (--content "..." | --content-file path.md) --statement-kind agent_analysis --source-ref <UUID>`（`--content` 与 `--content-file` 互斥必传其一；每条出处传一次 `--source-ref`；更新已有分析须带 `--analysis-id` 与最新 `--expected-revision`）。
- 另有 `update-classification`、`update-display-name`、`create-working-copy`、`register-file-version`、`reparse`、`get-original`、`list-analyses`、`get-analysis`、`list-analysis-versions`、`get-analysis-version`。

## 4. 办案进度（`progress*`）

- 只读：`progress --case-id <UUID>`、`progress-rules`
- 待确认提案写命令（全部进入 `pending`，必须携带幂等 `--request-key`）：`progress-add-node`、`progress-set-active-stage`、`progress-insert-fragment`、`progress-update-node`、`progress-move-node`、`progress-remove-node`、`progress-add-relation`、`progress-remove-relation`、`progress-link`、`progress-unlink`。**CLI 不提供确认与撤回**，须由人工在网页点击确认或撤回。

## 5. 主体关系图、证据目录与诉请金额

- **主体关系图**：`graph --case-id <UUID>`、`graph-rules`、`graph-add-entity`、`graph-update-entity`、`graph-add-alias`、`graph-add-relation`、`graph-update-relation`、`graph-add-source`、`graph-create-graph`、`graph-update-graph`、`graph-add-to-graph`、`graph-removal-impact`。
- **证据目录**：`evidence-catalog --case-id <UUID>`、`evidence-add-group`、`evidence-add-item`、`evidence-update-item`、`evidence-add-binding`、`evidence-import-catalog`。
- **诉请金额（整数分）**：`claims --case-id <UUID>`、`claim-candidates --case-id <UUID>`、`claim-add-group`、`claim-update-group`、`claim-add-item`、`claim-update-item`。

## 6. 对外图表复核审计包与运维检查

- **只读审计包**：
  `export-chart-audit-bundle --case-id <UUID> --chart-type graph|claims --target-id <UUID> --profile client|court [--snapshot-id <UUID>]`
  严格只读校验 `case_id` 归属；供配合 `chart-substantive-review` 执行文图实质核对。
- **只读一致性检查**：`check-consistency`（核对数据库、受管文件与哈希一致性，不改业务数据）。

## 7. 阅卷范围与取舍说明（P2 交付规程）

向律师输出法律关系认定、诉讼请求或办案思路时，必须附一份紧凑的三栏《阅卷范围与取舍说明》，交代本次实际读到了哪里：

| 已采用材料 | 读后未采用材料及简短理由 | 明确跳过的材料类别及理由 |
|---|---|---|
| 材料名＋证据编号＋所支撑的结论 | 材料名＋一句话理由（如「单方备忘、无签章，不足以证明合意」） | 类别（如「2021 年度流水共 36 份」）＋跳过理由（如「仅涉资金往来，走金额检索核对」） |

- **规程要求通读全文的三类材料**：核心契约（主合同、补充协议、担保文件）、诉辩状（起诉状、答辩状、反诉状）、生效裁判文书。这三类不得只凭 `search` 命中片段或 `read-source` 的一小段下结论；未读完的写明读到第几页/第几条。
- **大部头流水、发票、长明细不逐页通读**：继续用 `search --mode amount|date` 定位，并用外部 Python 脚本聚合核对（见 `nonstandard-table-script-sop`），在清单里写清聚合口径与覆盖的文件范围。
- **「明确跳过」按类别写，不靠沉默**：整类未读要写出类别名与理由；确实没读又说不清理由的，写「未读，建议承办人补看」，不要用「与本案无关」一句套话糊过去。
- 这份清单只服务于本次交付，随回复给出即可，**不要**写进 `save-analysis` 正文当长期属性，也不要留给下一次办案当过滤依据。

## 8. 二次盲审与对抗视角复核（P4 规程）

承办人怀疑上一轮有遗漏、要求复核时：

1. **严禁把上一轮的「不采用理由」当过滤依据**。上一轮 `list-analyses` / `get-analysis` 的正文、清单或笔记即使就在手边，也不得据此跳过材料或预先认定「已排除」。一旦发现自己在顺着前任结论走，停下来，回到干净原卷。
2. **单向隔离、面向干净原卷重新核查**：从 `list-materials` / `index-status` 的全量材料清单重新圈定范围，直接 `read-source` 读原文；先独立形成本轮结论，再与上一轮版本对照差异，而不是先看差异再找证据。
3. **优先切换对抗视角**：站在对方代理律师的立场重排案卷——对方会拿哪份材料抗辩、哪份构成反证、哪一处是程序硬伤（管辖、时效、主体资格、举证期限、送达）。原视角下「不重要」的材料，在对抗视角下常常是核心。
4. 复核结论同样附《阅卷范围与取舍说明》，并单列「本轮新增发现」与「与上一轮的差异」，交承办人终审。

## 9. 操作纪律

1. 除专门的 `TEST-ONLY` 验收专案外，严禁向任何既有真实案件写入测试数据。
2. 所有写操作均带唯一 `--request-key` 与最新 `--expected-revision`；遇 `conflict` 时重新读取快照获取最新修订号后再提交，不得盲目重试。
3. 未经用户确认，不得擅自修改 `.env`、删除 `var/` 或跨案引用 `source_ref`。
