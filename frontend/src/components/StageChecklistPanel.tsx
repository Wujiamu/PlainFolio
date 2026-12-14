import { useCallback, useEffect, useState } from 'react';
import { describeError } from '../api/client';
import { casesApi, checklistsApi } from '../api/endpoints';
import type {
  ChecklistAlertOut,
  ChecklistItemStatus,
  ChecklistTemplateOut,
  StageChecklistOut,
} from '../api/endpoints';
import { isModuleEnabled, useEnabledModules } from '../modules';
import type { ProgressNode } from '../progress/types';

const STATUS_LABEL: Record<ChecklistItemStatus, string> = {
  pending: '待准备',
  ready: '已就绪',
  not_applicable: '不适用',
};

function tierBadge(tier: ChecklistAlertOut['tier'], daysRemaining: number): string {
  switch (tier) {
    case 'overdue':
      return `已逾期 ${Math.abs(daysRemaining)} 天`;
    case 'due_today':
      return '今日到期';
    case 'due_3d':
      return `${daysRemaining} 天内到期`;
    case 'due_7d':
      return `${daysRemaining} 天内到期`;
  }
}

export function StageChecklistPanel({
  caseId,
  readOnly,
  activeStageTitle,
  materials: propMaterials = [],
  materialsTotal = 0,
  materialsLoading = false,
  materialsError = '',
  onLoadMoreMaterials,
  nodes = [],
  selectedNodeId = null,
}: {
  caseId: string;
  readOnly: boolean;
  activeStageTitle?: string;
  materials?: { id: string; title: string }[];
  /** 关联材料分页：复用进度页已有的分页加载，不在这里只取首 200。 */
  materialsTotal?: number;
  materialsLoading?: boolean;
  materialsError?: string;
  onLoadMoreMaterials?: () => void;
  /** 进度节点只作期限来源：只有带 date_end / date_start 的活动节点可选。 */
  nodes?: ProgressNode[];
  /** 进度页当前明确选中的节点；只接受这一显式值，不按标题猜测。 */
  selectedNodeId?: string | null;
}) {
  const [checklists, setChecklists] = useState<StageChecklistOut[]>([]);
  const [templates, setTemplates] = useState<ChecklistTemplateOut[]>([]);
  const [alerts, setAlerts] = useState<ChecklistAlertOut[]>([]);
  const [stageKey, setStageKey] = useState('');
  const [nodeId, setNodeId] = useState('');
  const [dueDate, setDueDate] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  // 清单与告警同属 progress 功能面：模块关闭时不发必然 404 的请求。
  const enabledModules = useEnabledModules();
  const progressEnabled = isModuleEnabled(enabledModules, 'progress');
  const datedNodes = nodes.filter(
    (node) => node.removed_at === null && (node.date_end || node.date_start),
  );

  // 带入进度页已明确选中的节点；若它没有日期则保持不选，绝不退化成按标题匹配。
  useEffect(() => {
    if (!selectedNodeId) return;
    setNodeId((prev: string) => (datedNodes.some((node) => node.id === selectedNodeId)
      ? selectedNodeId
      : prev));
  }, [selectedNodeId, nodes]);

  const load = useCallback(async (signal?: AbortSignal) => {
    if (!progressEnabled || !checklistsApi?.list) return;
    setError('');
    try {
      const [clData, alertData] = await Promise.all([
        checklistsApi.list(caseId, signal),
        casesApi?.alerts ? casesApi.alerts(caseId, signal).catch(() => null) : Promise.resolve(null),
      ]);
      if (signal?.aborted) return;
      setChecklists(clData.checklists);
      setTemplates(clData.templates);
      setStageKey((prev) => {
        if (prev) return prev;
        if (activeStageTitle) {
          const matched = clData.templates.find((t) =>
            activeStageTitle.includes(t.title)
            || t.keywords.some((kw) => activeStageTitle.includes(kw)),
          );
          if (matched) return matched.stage_key;
        }
        return clData.templates[0]?.stage_key ?? '';
      });
      if (alertData) setAlerts(alertData.alerts);
    } catch (cause) {
      if (!signal?.aborted) setError(describeError(cause));
    }
  }, [caseId, activeStageTitle, progressEnabled]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  async function initChecklist() {
    if (readOnly || busy || !stageKey) return;
    setBusy(true);
    setError('');
    try {
      await checklistsApi.init(caseId, {
        stage_key: stageKey,
        progress_node_id: nodeId || null,
        due_date: dueDate || null,
      });
      setDueDate('');
      await load();
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  async function changeStatus(
    checklistId: string,
    itemId: string,
    expectedRevision: number,
    status: ChecklistItemStatus,
  ) {
    if (readOnly || busy) return;
    setBusy(true);
    setError('');
    try {
      await checklistsApi.updateItem(caseId, checklistId, itemId, {
        expected_revision: expectedRevision,
        status,
      });
      await load();
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  async function bindMaterial(
    checklistId: string,
    itemId: string,
    expectedRevision: number,
    materialId: string,
  ) {
    if (readOnly || busy) return;
    setBusy(true);
    setError('');
    try {
      await checklistsApi.updateItem(caseId, checklistId, itemId, {
        expected_revision: expectedRevision,
        linked_material_id: materialId || null,
        clear_material: materialId === '',
      });
      await load();
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  async function removeItem(checklistId: string, itemId: string, expectedRevision: number) {
    if (readOnly || busy) return;
    setBusy(true);
    setError('');
    try {
      await checklistsApi.removeItem(caseId, checklistId, itemId, expectedRevision);
      await load();
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  if (!progressEnabled) return null;

  if (templates.length === 0 && checklists.length === 0 && !error) {
    return null;
  }

  return (
    <section className="stage-checklist-panel" aria-label="阶段兜底文件核查清单">
      <header className="progress-review-head">
        <h2>阶段兜底文件核查</h2>
      </header>
      {alerts.length > 0 ? (
        <div role="status" className="timeline-alerts" aria-label="阶段期限预警">
          {alerts.map((alert) => (
            <p key={alert.checklist_id} className={`checklist-alert tier-${alert.tier}`}>
              <strong>{tierBadge(alert.tier, alert.days_remaining)}</strong>
              {' · '}
              <span>{alert.title}</span>
              {' · '}
              <span>待补必交 {alert.pending_required_count} 项：{alert.pending_titles.join('、')}</span>
            </p>
          ))}
        </div>
      ) : null}
      {error ? <p role="alert" className="progress-error">错误：{error}</p> : null}
      <div className="checklist-init-row">
        <label htmlFor="checklist-stage">阶段模板
          <select
            id="checklist-stage"
            value={stageKey}
            disabled={readOnly || busy}
            onChange={(event) => setStageKey(event.target.value)}
          >
            {templates.map((tpl) => (
              <option key={tpl.stage_key} value={tpl.stage_key}>{tpl.title}</option>
            ))}
          </select>
        </label>
        <label htmlFor="checklist-node">关联进度节点
          <select
            id="checklist-node"
            value={nodeId}
            disabled={readOnly || busy}
            onChange={(event) => setNodeId(event.target.value)}
          >
            <option value="">不关联节点</option>
            {datedNodes.map((node) => (
              <option key={node.id} value={node.id}>
                {node.title}（期限 {node.date_end ?? node.date_start}）
              </option>
            ))}
          </select>
        </label>
        <label htmlFor="checklist-due">期限（可选，优先于节点日期）
          <input
            id="checklist-due"
            type="date"
            value={dueDate}
            disabled={readOnly || busy}
            onChange={(event) => setDueDate(event.target.value)}
          />
        </label>
        <button
          type="button"
          disabled={readOnly || busy || !stageKey}
          onClick={() => void initChecklist()}
        >
          初始化核查清单
        </button>
      </div>
      {checklists.length === 0 ? (
        <p className="muted">尚未生成阶段核查清单。</p>
      ) : (
        <div className="checklist-list">
          {checklists.map((cl) => (
            <article key={cl.id} className="checklist-card">
              <h3>
                {cl.title}
                {cl.due_date ? <small className="muted">（期限 {cl.due_date}）</small> : null}
              </h3>
              <ul className="checklist-items">
                {cl.items.map((item) => (
                  <li key={item.id} className="checklist-item-row">
                    <span className="checklist-item-title">
                      {item.title}
                      {item.required ? <strong aria-label="必交"> *</strong> : null}
                    </span>
                    <label>
                      <span className="sr-only">状态：{item.title}</span>
                      <select
                        aria-label={`状态：${item.title}`}
                        value={item.status}
                        disabled={readOnly || busy}
                        onChange={(event) => void changeStatus(
                          cl.id, item.id, item.revision,
                          event.target.value as ChecklistItemStatus,
                        )}
                      >
                        {(['pending', 'ready', 'not_applicable'] as const).map((st) => (
                          <option key={st} value={st}>{STATUS_LABEL[st]}</option>
                        ))}
                      </select>
                    </label>
                    <label>
                      <span className="sr-only">关联材料：{item.title}</span>
                      <select
                        aria-label={`关联材料：${item.title}`}
                        value={item.linked_material_id ?? ''}
                        disabled={readOnly || busy}
                        onChange={(event) => void bindMaterial(
                          cl.id, item.id, item.revision, event.target.value,
                        )}
                      >
                        <option value="">未关联材料</option>
                        {propMaterials.map((mat) => (
                          <option key={mat.id} value={mat.id}>
                            {mat.title}
                          </option>
                        ))}
                      </select>
                    </label>
                    <button
                      type="button"
                      disabled={readOnly || busy}
                      onClick={() => void removeItem(cl.id, item.id, item.revision)}
                    >
                      移除
                    </button>
                  </li>
                ))}
              </ul>
            </article>
          ))}
        </div>
      )}
      {materialsError ? (
        <p className="muted" role="alert">材料清单读取失败：{materialsError}
          <button type="button" disabled={materialsLoading || !onLoadMoreMaterials}
            onClick={() => onLoadMoreMaterials?.()}>重试</button>
        </p>
      ) : propMaterials.length < materialsTotal ? (
        <p className="muted">关联材料已显示 {propMaterials.length} / {materialsTotal} 项。
          <button type="button" disabled={materialsLoading || !onLoadMoreMaterials}
            onClick={() => onLoadMoreMaterials?.()}>加载更多</button>
        </p>
      ) : null}
    </section>
  );
}
