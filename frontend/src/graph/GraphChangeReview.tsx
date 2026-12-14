/**
 * Agent 待确认修改（关系图域）：逐条确认 / 撤回，一键全部确认。
 * 变更在写入时已作用于工作稿并显示黄标；确认后黄标变绿，撤回后恢复原状。
 *
 * 下方「变更历史」复用同一批变更记录，展示人工 / 程序 / Agent 来源徽章，
 * 并沿用既有 revert_change 撤回入口。程序来源（骨架套用、表格导入）写入
 * program/human 历史而非待确认列表，只遍历 pending 会让它永远不可见。
 */
import { useState } from 'react';
import { describeDiffEntry } from './model';
import type {
  GraphChange, GraphCommandRunner, GraphRules, GraphSnapshot,
} from './types';

type SourceKind = 'human' | 'program' | 'agent';

const SOURCE_KIND_LABEL: Record<SourceKind, string> = {
  human: '人工',
  program: '程序',
  agent: 'Agent',
};

const COMMAND_LABELS: Record<string, string> = {
  add_entity: 'Agent 新建主体',
  update_entity: 'Agent 修改主体',
  add_alias: 'Agent 新增别名',
  add_relation: 'Agent 新建关系',
  update_relation: 'Agent 修改关系',
  add_source: 'Agent 补充出处',
  create_graph: 'Agent 新建关系图',
  update_graph: 'Agent 修改关系图',
  add_to_graph: 'Agent 加入本图',
  add_evidence_group: 'Agent 新建证据分组',
  add_evidence_item: 'Agent 新建证据条目',
  update_evidence_item: 'Agent 修改证据条目',
  add_evidence_binding: 'Agent 提交材料绑定',
  import_evidence_catalog: 'Agent 导入外部证据目录',
};

/** 人工 / 程序来源的命令名：不把人工命令显示成「Agent 修改」。 */
const HUMAN_COMMAND_LABELS: Record<string, string> = {
  apply_template: '套用案由骨架',
  import_table: '表格映射导入',
  create_graph: '新建关系图',
  update_graph: '修改关系图',
  add_entity: '新建主体',
  update_entity: '修改主体',
  remove_entity: '删除主体',
  restore_entity: '恢复主体',
  add_relation: '新建关系',
  update_relation: '修改关系',
  remove_relation: '删除关系',
  restore_relation: '恢复关系',
  add_alias: '新增别名',
  remove_alias: '移除别名',
  add_source: '补充出处',
  remove_source: '移除出处',
  add_to_graph: '加入本图',
  remove_from_graph: '从本图移除',
  save_layout: '调整布局',
  upsert_group: '编辑分组',
  remove_group: '删除分组',
  create_snapshot: '冻结快照',
  restore_snapshot: '恢复快照',
  add_snapshot_consent: '登记客户同意',
};

/** 复核动作本身没有净变化，也不该被再次撤回。 */
const HISTORY_HIDDEN_COMMANDS = new Set(['revert_change', 'accept_change', 'accept_all']);

function sourceKindOf(change: GraphChange): SourceKind {
  return change.source_kind ?? (change.actor === 'agent' ? 'agent' : 'human');
}

function commandLabel(change: GraphChange): string {
  if (sourceKindOf(change) === 'agent') {
    return COMMAND_LABELS[change.command] ?? change.command;
  }
  return HUMAN_COMMAND_LABELS[change.command] ?? COMMAND_LABELS[change.command] ?? change.command;
}

function formatTime(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit',
  }).format(date);
}

export function GraphChangeReview({ ws, rules, readOnly, onCommand }: {
  ws: GraphSnapshot;
  rules: GraphRules;
  readOnly: boolean;
  onCommand: GraphCommandRunner;
}) {
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [confirmAllOpen, setConfirmAllOpen] = useState(false);
  const [shownIds, setShownIds] = useState<string[]>([]);
  const [shownSeq, setShownSeq] = useState<number | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const accepted = ws.changes.filter((change) => change.actor === 'agent'
    && change.review_state === 'accepted').length;
  // 历史 = 已落账的变更（含程序/人工来源）。待确认的 Agent 提案仍在上方复核，
  // 这里不重复列出，避免同一提案出现两次。
  const history = ws.changes
    .filter((change) => change.review_state !== 'pending'
      && !HISTORY_HIDDEN_COMMANDS.has(change.command))
    .slice()
    .reverse();

  async function run(change: GraphChange, command: Parameters<GraphCommandRunner>[0]) {
    if (busyId) return;
    setBusyId(change.id);
    try {
      const result = await onCommand(command);
      setErrors((current) => ({ ...current, [change.id]: result.ok ? '' : result.message }));
    } finally {
      setBusyId(null);
    }
  }

  function openConfirmAll() {
    setShownIds(ws.pending_changes.map((change) => change.id));
    setShownSeq(ws.seq);
    setConfirmAllOpen(true);
  }

  return (
    <section className="graph-review" aria-label="Agent 待确认修改">
      <header className="graph-review-head">
        <h2>Agent 待确认 <span className="muted">（{ws.pending_changes.length}）</span></h2>
        <div className="graph-form-actions">
          {ws.pending_changes.length > 0 && !readOnly ? (
            <button type="button" onClick={openConfirmAll}>一键全部确认</button>
          ) : null}
          {accepted > 0 ? <span className="muted">已确认 {accepted} 条</span> : null}
        </div>
      </header>
      {confirmAllOpen ? (
        <div className="graph-review-confirm" role="alertdialog" aria-label="确认全部 Agent 修改">
          <p>将确认打开本框时展示的 {shownIds.length} 条 Agent 修改。请先逐条审核；
            确认后仍可逐条撤回。其间新写入的 Agent 修改不会一并确认。</p>
          <div className="graph-form-actions">
            <button type="button" onClick={() => setConfirmAllOpen(false)}>返回逐条审核</button>
            <button type="button" onClick={async () => {
              if (busyId) return;
              setBusyId('__all__');
              try {
                const result = await onCommand({
                  type: 'accept_all', change_ids: shownIds, expected_seq: shownSeq,
                });
                if (!result.ok) setErrors({ __all__: result.message });
                setConfirmAllOpen(false);
              } finally {
                setBusyId(null);
              }
            }}>我已审核，全部确认</button>
          </div>
        </div>
      ) : null}
      {errors.__all__ ? <p role="alert" className="graph-error-inline">错误：{errors.__all__}</p> : null}
      {ws.pending_changes.length === 0 ? (
        <p className="muted">没有待确认的 Agent 修改。</p>
      ) : (
        <ul className="graph-review-list">
          {ws.pending_changes.map((change) => {
            const sourceKind = sourceKindOf(change);
            return (
              <li key={change.id} className="graph-review-item">
                <header>
                  <strong>{COMMAND_LABELS[change.command] ?? change.command}</strong>
                  <span className={`agent-badge agent-${sourceKind === 'agent' ? 'pending' : 'accepted'}`}
                    style={{ marginLeft: 6 }}>
                    {SOURCE_KIND_LABEL[sourceKind]}
                  </span>
                  <span className="muted">
                    {new Date(change.created_at).toLocaleTimeString('zh-CN', {
                      hour: '2-digit', minute: '2-digit',
                    })}
                  </span>
                </header>
              <ul className="graph-review-diff">
                {change.diff.map((entry) => (
                  <li key={`${entry.target}-${entry.id}`}>{describeDiffEntry(entry, ws, rules)}</li>
                ))}
              </ul>
              {errors[change.id] ? (
                <p role="alert" className="graph-error-inline">错误：{errors[change.id]}</p>
              ) : null}
              <div className="graph-form-actions">
                <button type="button" disabled={readOnly || busyId !== null}
                  onClick={() => void run(change, { type: 'accept_change', change_id: change.id })}>确认</button>
                <button type="button" disabled={readOnly || busyId !== null}
                  onClick={() => void run(change, { type: 'revert_change', change_id: change.id })}>撤回</button>
              </div>
            </li>
            );
          })}
        </ul>
      )}

      <details className="graph-review-history" open={history.length > 0}>
        <summary>
          变更历史 <span className="muted">（{history.length}）</span>
        </summary>
        {history.length === 0 ? (
          <p className="muted">还没有已落账的变更。</p>
        ) : (
          <ul className="graph-review-list" aria-label="变更历史">
            {history.map((change) => {
              const sourceKind = sourceKindOf(change);
              const reverted = change.review_state === 'reverted';
              return (
                <li key={change.id} className="graph-review-item graph-review-item-history">
                  <header>
                    <strong>{commandLabel(change)}</strong>
                    <span className={`agent-badge agent-${sourceKind === 'agent' ? 'accepted' : 'pending'}`}
                      style={{ marginLeft: 6 }} data-source-kind={sourceKind}>
                      {SOURCE_KIND_LABEL[sourceKind]}
                    </span>
                    {reverted ? <span className="muted" style={{ marginLeft: 6 }}>已撤回</span> : null}
                    <span className="muted" style={{ marginLeft: 6 }}>
                      {formatTime(change.created_at)}
                    </span>
                  </header>
                  {change.diff.length > 0 ? (
                    <ul className="graph-review-diff">
                      {change.diff.slice(0, 5).map((entry) => (
                        <li key={`${entry.target}-${entry.id}`}>{describeDiffEntry(entry, ws, rules)}</li>
                      ))}
                      {change.diff.length > 5 ? (
                        <li className="muted">另有 {change.diff.length - 5} 项…</li>
                      ) : null}
                    </ul>
                  ) : null}
                  {errors[change.id] ? (
                    <p role="alert" className="graph-error-inline">错误：{errors[change.id]}</p>
                  ) : null}
                  {!reverted ? (
                    <div className="graph-form-actions">
                      <button type="button" disabled={readOnly || busyId !== null}
                        onClick={() => void run(change, { type: 'revert_change', change_id: change.id })}>撤回</button>
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
      </details>
    </section>
  );
}
