/**
 * 主体与关系事实表格视图（P2-G4 / TP-2.8）：
 * 与画布共用同一份工作区快照和 CAS `revision` 写命令，支持中文输入法组词防误触及归档只读锁。
 */
import { useMemo, useRef, useState } from 'react';
import type {
  CaseEntity,
  CaseRelation,
  Credibility,
  GraphCommandRunner,
  GraphRules,
  GraphSnapshot,
  RelationAttrs,
} from './types';

function EntityRowEditor({
  entity,
  rules,
  readOnly,
  onSave,
}: {
  entity: CaseEntity;
  rules: GraphRules;
  readOnly: boolean;
  onSave: (patch: { name: string; kind: string; note: string | null }) => Promise<void>;
}) {
  const [name, setName] = useState(entity.name);
  const [kind, setKind] = useState(entity.kind);
  const [note, setNote] = useState(entity.note ?? '');
  const [busy, setBusy] = useState(false);
  const composing = useRef(false);

  const dirty = name !== entity.name || kind !== entity.kind || (note || null) !== (entity.note ?? null);

  async function submit() {
    if (readOnly || busy || !name.trim()) return;
    setBusy(true);
    try {
      await onSave({ name: name.trim(), kind, note: note.trim() || null });
    } finally {
      setBusy(false);
    }
  }

  return (
    <tr>
      <td>
        <input
          type="text"
          aria-label={`主体名称-${entity.name}`}
          value={name}
          disabled={readOnly || busy}
          onChange={(e) => setName(e.target.value)}
          onCompositionStart={() => { composing.current = true; }}
          onCompositionEnd={() => { composing.current = false; }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !composing.current && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void submit();
            }
          }}
        />
      </td>
      <td>
        <select
          aria-label={`主体类别-${entity.name}`}
          value={kind}
          disabled={readOnly || busy}
          onChange={(e) => setKind(e.target.value)}
        >
          {rules.entity_kinds.map((opt) => (
            <option key={opt.value} value={opt.value}>{opt.label}</option>
          ))}
        </select>
      </td>
      <td>{entity.roles.join('、') || '—'}</td>
      <td>
        <input
          type="text"
          aria-label={`主体备注-${entity.name}`}
          value={note}
          disabled={readOnly || busy}
          onChange={(e) => setNote(e.target.value)}
          onCompositionStart={() => { composing.current = true; }}
          onCompositionEnd={() => { composing.current = false; }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !composing.current && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void submit();
            }
          }}
        />
      </td>
      <td>v{entity.revision}</td>
      <td>
        <button
          type="button"
          disabled={readOnly || busy || !dirty || !name.trim()}
          onClick={() => void submit()}
        >
          {busy ? '保存中…' : '保存主体'}
        </button>
      </td>
    </tr>
  );
}

function RelationRowEditor({
  relation,
  entityNames,
  rules,
  readOnly,
  onSave,
}: {
  relation: CaseRelation;
  entityNames: Map<string, string>;
  rules: GraphRules;
  readOnly: boolean;
  onSave: (patch: {
    label: string | null;
    kind: string;
    credibility: Credibility;
    attrs: RelationAttrs;
    note: string | null;
  }) => Promise<void>;
}) {
  const [label, setLabel] = useState(relation.label ?? '');
  const [kind, setKind] = useState(relation.kind);
  const [credibility, setCredibility] = useState<Credibility>(relation.credibility);
  const [amountYuan, setAmountYuan] = useState(
    relation.attrs.amount_cents != null ? String(relation.attrs.amount_cents / 100) : '',
  );
  const [currency, setCurrency] = useState(relation.attrs.currency ?? '');
  const [note, setNote] = useState(relation.note ?? '');
  // 只有用户真正改动金额/币种时才写回，避免仅改文字时覆盖原有 attrs。
  const [amountDirty, setAmountDirty] = useState(false);
  const [currencyDirty, setCurrencyDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const composing = useRef(false);

  const parsedCents = useMemo(() => {
    const trimmed = amountYuan.trim();
    if (!trimmed) return null;
    const num = Number(trimmed);
    if (!Number.isFinite(num) || num < 0) return NaN;
    return Math.round(num * 100);
  }, [amountYuan]);

  async function submit() {
    if (readOnly || busy || Number.isNaN(parsedCents)) return;
    setBusy(true);
    try {
      const attrs: RelationAttrs = { ...relation.attrs };
      if (amountDirty) attrs.amount_cents = parsedCents;
      if (currencyDirty) attrs.currency = currency.trim() || null;
      await onSave({
        label: label.trim() || null,
        kind,
        credibility,
        attrs,
        note: note.trim() || null,
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <tr>
      <td>{entityNames.get(relation.from_entity_id) ?? '（已删除）'}</td>
      <td>{entityNames.get(relation.to_entity_id) ?? '（已删除）'}</td>
      <td>
        <select
          aria-label={`关系类型-${relation.id}`}
          value={kind}
          disabled={readOnly || busy}
          onChange={(e) => setKind(e.target.value)}
        >
          {rules.relation_kinds.map((opt) => (
            <option key={opt.value} value={opt.value}>{opt.label}</option>
          ))}
        </select>
      </td>
      <td>
        <input
          type="text"
          aria-label={`关系说明-${relation.id}`}
          value={label}
          disabled={readOnly || busy}
          onChange={(e) => setLabel(e.target.value)}
          onCompositionStart={() => { composing.current = true; }}
          onCompositionEnd={() => { composing.current = false; }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !composing.current && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void submit();
            }
          }}
        />
      </td>
      <td>
        <select
          aria-label={`可信状态-${relation.id}`}
          value={credibility}
          disabled={readOnly || busy}
          onChange={(e) => setCredibility(e.target.value as Credibility)}
        >
          {rules.credibility.map((opt) => (
            <option key={opt.value} value={opt.value}>{opt.label}</option>
          ))}
        </select>
      </td>
      <td>
        <input
          type="text"
          aria-label={`金额元-${relation.id}`}
          value={amountYuan}
          placeholder="元"
          style={{ width: 92 }}
          disabled={readOnly || busy}
          onChange={(e) => {
            setAmountYuan(e.target.value);
            setAmountDirty(true);
          }}
        />
      </td>
      <td>
        <input
          type="text"
          aria-label={`币种-${relation.id}`}
          value={currency}
          style={{ width: 56 }}
          disabled={readOnly || busy}
          onChange={(e) => {
            setCurrency(e.target.value);
            setCurrencyDirty(true);
          }}
        />
      </td>
      <td>
        <input
          type="text"
          aria-label={`关系备注-${relation.id}`}
          value={note}
          disabled={readOnly || busy}
          onChange={(e) => setNote(e.target.value)}
        />
      </td>
      <td>
        <button
          type="button"
          disabled={readOnly || busy || Number.isNaN(parsedCents)}
          onClick={() => void submit()}
        >
          {busy ? '保存中…' : '保存关系'}
        </button>
      </td>
    </tr>
  );
}

export function GraphFactTableView({
  ws,
  rules,
  readOnly,
  run,
}: {
  ws: GraphSnapshot;
  rules: GraphRules;
  readOnly: boolean;
  run: GraphCommandRunner;
}) {
  const [tab, setTab] = useState<'entities' | 'relations'>('entities');
  const [statusMsg, setStatusMsg] = useState('');
  const [errorMsg, setErrorMsg] = useState('');

  const activeEntities = useMemo(() => ws.entities.filter((e) => !e.removed_at), [ws.entities]);
  const activeRelations = useMemo(() => ws.relations.filter((r) => !r.removed_at), [ws.relations]);
  const entityNames = useMemo(
    () => new Map(activeEntities.map((e) => [e.id, e.name])),
    [activeEntities],
  );

  return (
    <section aria-label="主体与关系事实表格" style={{ padding: 16, display: 'grid', gap: 12 }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <button
          type="button"
          aria-pressed={tab === 'entities'}
          onClick={() => setTab('entities')}
        >
          主体表（{activeEntities.length}）
        </button>
        <button
          type="button"
          aria-pressed={tab === 'relations'}
          onClick={() => setTab('relations')}
        >
          关系表（{activeRelations.length}）
        </button>
        {readOnly ? <span className="muted" style={{ fontSize: 12 }}>案件已归档，表格仅可查阅</span> : null}
        {statusMsg ? <span role="status" style={{ fontSize: 12, color: '#2f5d50' }}>{statusMsg}</span> : null}
        {errorMsg ? <span role="alert" style={{ fontSize: 12, color: '#b3261e' }}>{errorMsg}</span> : null}
      </div>

      {tab === 'entities' ? (
        <div style={{ overflowX: 'auto' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
            <thead>
              <tr>
                <th align="left">主体名称</th>
                <th align="left">类别</th>
                <th align="left">角色</th>
                <th align="left">备注</th>
                <th align="left">版本</th>
                <th align="left">操作</th>
              </tr>
            </thead>
            <tbody>
              {activeEntities.map((entity) => (
                <EntityRowEditor
                  key={`${entity.id}:${entity.revision}`}
                  entity={entity}
                  rules={rules}
                  readOnly={readOnly}
                  onSave={async (patch) => {
                    setErrorMsg('');
                    setStatusMsg('');
                    const res = await run({
                      type: 'update_entity',
                      entity_id: entity.id,
                      expected_revision: entity.revision,
                      changes: patch,
                    });
                    if (res.ok) setStatusMsg(`已保存主体：${patch.name}`);
                    else setErrorMsg(res.message);
                  }}
                />
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div style={{ overflowX: 'auto' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
            <thead>
              <tr>
                <th align="left">起点</th>
                <th align="left">终点</th>
                <th align="left">关系类型</th>
                <th align="left">关系说明</th>
                <th align="left">可信状态</th>
                <th align="left">金额（元）</th>
                <th align="left">币种</th>
                <th align="left">备注</th>
                <th align="left">操作</th>
              </tr>
            </thead>
            <tbody>
              {activeRelations.map((relation) => (
                <RelationRowEditor
                  key={`${relation.id}:${relation.revision}`}
                  relation={relation}
                  entityNames={entityNames}
                  rules={rules}
                  readOnly={readOnly}
                  onSave={async (patch) => {
                    setErrorMsg('');
                    setStatusMsg('');
                    const res = await run({
                      type: 'update_relation',
                      relation_id: relation.id,
                      expected_revision: relation.revision,
                      changes: {
                        kind: patch.kind,
                        label: patch.label,
                        credibility: patch.credibility,
                        note: patch.note,
                        attrs: patch.attrs,
                      },
                    });
                    if (res.ok) setStatusMsg('已保存关系修改');
                    else setErrorMsg(res.message);
                  }}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
