import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError, describeError } from '../api/client';
import { disputesApi } from '../api/endpoints';
import type {
  DisputeNodeKind,
  DisputeNodeOut,
  DisputeNodeSide,
  DisputeNodeStrength,
  DisputeTreeOutput,
} from '../api/endpoints';

const KIND_LABELS: Record<DisputeNodeKind, string> = {
  claim: '诉讼请求',
  element: '法定要件',
  issue: '争议焦点',
  offense: '我方攻击',
  defense: '对方抗辩',
};

const SIDE_LABELS: Record<DisputeNodeSide, string> = {
  ours: '我方',
  theirs: '对方',
  neutral: '争点/中立',
};

const STRENGTH_LABELS: Record<DisputeNodeStrength, string> = {
  strong: '强支撑',
  medium: '中等',
  weak: '薄弱',
};

/** 移除非叶节点时服务端返回结构化 child_count，给出比通用提示更明确的原因。 */
function describeRemoveError(cause: unknown): string {
  if (cause instanceof ApiError && cause.code === 'invalid_input') {
    const count = cause.details.child_count;
    if (typeof count === 'number') {
      return `该节点仍有 ${count} 个未移除的子节点，请先移除子节点。`;
    }
  }
  return describeError(cause);
}

export function DisputeTreeView({
  caseId,
  readOnly,
}: {
  caseId: string;
  readOnly: boolean;
}) {
  const composing = useRef(false);
  const [tree, setTree] = useState<DisputeTreeOutput | null>(null);
  const [parentId, setParentId] = useState('');
  const [kind, setKind] = useState<DisputeNodeKind>('element');
  const [side, setSide] = useState<DisputeNodeSide>('ours');
  const [strength, setStrength] = useState<DisputeNodeStrength>('medium');
  const [title, setTitle] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async (signal?: AbortSignal) => {
    setError('');
    try {
      const data = await disputesApi.tree(caseId, signal);
      if (!signal?.aborted) setTree(data);
    } catch (cause) {
      if (!signal?.aborted) setError(describeError(cause));
    }
  }, [caseId]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (readOnly || busy || composing.current || !title.trim()) return;
    setBusy(true);
    setError('');
    try {
      const next = await disputesApi.addNode(caseId, {
        parent_id: parentId || null,
        kind,
        side,
        title: title.trim(),
        summary: null,
        strength,
        claim_item_id: null,
        source_ref: null,
        position: null,
      });
      setTitle('');
      setTree(next);
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  async function review(node: DisputeNodeOut, reviewState: 'confirmed' | 'rejected') {
    if (readOnly || busy) return;
    setBusy(true);
    setError('');
    try {
      setTree(await disputesApi.reviewNode(caseId, node.id, node.revision, reviewState));
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  async function remove(node: DisputeNodeOut) {
    if (readOnly || busy) return;
    setBusy(true);
    setError('');
    try {
      setTree(await disputesApi.removeNode(caseId, node.id, node.revision));
    } catch (cause) {
      setError(describeRemoveError(cause));
    } finally {
      setBusy(false);
    }
  }

  if (!tree) {
    return error
      ? <p role="alert" className="claims-error">错误：{error}</p>
      : <p className="progress-loading">争点攻防树加载中…</p>;
  }

  const childrenMap = new Map<string | null, DisputeNodeOut[]>();
  for (const node of tree.nodes) {
    const key = node.parent_id ?? null;
    const list = childrenMap.get(key) ?? [];
    list.push(node);
    childrenMap.set(key, list);
  }

  function renderBranch(parentKey: string | null, depth: number) {
    const list = childrenMap.get(parentKey) ?? [];
    if (list.length === 0) return null;
    return (
      <ul role={depth === 0 ? 'tree' : 'group'} aria-label={depth === 0 ? '争点攻防树' : undefined}>
        {list.map((node) => (
          <li
            key={node.id}
            role="treeitem"
            aria-expanded="true"
            className={node.is_weak ? 'dispute-node-weak' : undefined}
          >
            <div className="dispute-node-row">
              <span>[{KIND_LABELS[node.kind]} · {SIDE_LABELS[node.side]}]</span>
              <strong>{node.title}</strong>
              {node.strength ? <small>（{STRENGTH_LABELS[node.strength]}）</small> : null}
              {node.is_weak ? <span className="badge-weak">薄弱要件</span> : null}
              {node.review_state === 'rejected' ? <small className="claims-invalid">已驳回</small> : null}
              {node.review_state === 'pending' ? (
                <>
                  <small className="muted">待确认</small>
                  <button
                    type="button"
                    disabled={readOnly || busy}
                    onClick={() => void review(node, 'confirmed')}
                  >
                    确认
                  </button>
                  <button
                    type="button"
                    disabled={readOnly || busy}
                    onClick={() => void review(node, 'rejected')}
                  >
                    驳回
                  </button>
                </>
              ) : null}
              <button
                type="button"
                disabled={readOnly || busy}
                onClick={() => void remove(node)}
              >
                移除
              </button>
            </div>
            {renderBranch(node.id, depth + 1)}
          </li>
        ))}
      </ul>
    );
  }

  return (
    <section className="dispute-tree-view" aria-label="争点与要件攻防树">
      <header className="progress-review-head">
        <h2>争点—要件攻防树</h2>
        <p className="muted">
          薄弱要件：{tree.weak_node_ids.length} 项 · 待确认节点：{tree.pending_count} 项
        </p>
      </header>
      {error ? <p role="alert" className="claims-error">错误：{error}</p> : null}

      <form className="dispute-add-form" onSubmit={(event) => void submit(event)}>
        <label htmlFor="dispute-parent">父节点
          <select
            id="dispute-parent"
            value={parentId}
            disabled={readOnly || busy}
            onChange={(event) => setParentId(event.target.value)}
          >
            <option value="">根级</option>
            {tree.nodes.map((n) => (
              <option key={n.id} value={n.id}>
                [{KIND_LABELS[n.kind]}] {n.title}
              </option>
            ))}
          </select>
        </label>
        <label htmlFor="dispute-kind">类型
          <select
            id="dispute-kind"
            value={kind}
            disabled={readOnly || busy}
            onChange={(event) => setKind(event.target.value as DisputeNodeKind)}
          >
            {(Object.keys(KIND_LABELS) as DisputeNodeKind[]).map((k) => (
              <option key={k} value={k}>{KIND_LABELS[k]}</option>
            ))}
          </select>
        </label>
        <label htmlFor="dispute-side">立场
          <select
            id="dispute-side"
            value={side}
            disabled={readOnly || busy}
            onChange={(event) => setSide(event.target.value as DisputeNodeSide)}
          >
            {(Object.keys(SIDE_LABELS) as DisputeNodeSide[]).map((s) => (
              <option key={s} value={s}>{SIDE_LABELS[s]}</option>
            ))}
          </select>
        </label>
        <label htmlFor="dispute-strength">支撑度
          <select
            id="dispute-strength"
            value={strength}
            disabled={readOnly || busy}
            onChange={(event) => setStrength(event.target.value as DisputeNodeStrength)}
          >
            {(Object.keys(STRENGTH_LABELS) as DisputeNodeStrength[]).map((st) => (
              <option key={st} value={st}>{STRENGTH_LABELS[st]}</option>
            ))}
          </select>
        </label>
        <label htmlFor="dispute-title">标题
          <input
            id="dispute-title"
            value={title}
            disabled={readOnly || busy}
            onCompositionStart={() => { composing.current = true; }}
            onCompositionEnd={() => { composing.current = false; }}
            onChange={(event) => setTitle(event.target.value)}
            placeholder="例如：交货签收单原件缺失"
            required
          />
        </label>
        <button type="submit" disabled={readOnly || busy || !title.trim()}>
          添加争点节点
        </button>
      </form>

      {tree.nodes.length === 0 ? (
        <p className="muted">暂无争点攻防节点。</p>
      ) : (
        renderBranch(null, 0)
      )}
    </section>
  );
}
