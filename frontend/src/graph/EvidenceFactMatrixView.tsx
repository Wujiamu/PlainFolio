import { useCallback, useEffect, useRef, useState } from 'react';
import { describeError } from '../api/client';
import { evidenceMatrixApi } from '../api/endpoints';
import type {
  EvidenceMatrixOutput,
  FactMatrixStrength,
  MatrixCellOut,
} from '../api/endpoints';

const STRENGTH_LABELS: Record<FactMatrixStrength, string> = {
  direct: '直接证明',
  indirect: '间接印证',
  isolated: '孤证',
  rebutted: '已被反驳',
};

export function EvidenceFactMatrixView({
  caseId,
  readOnly,
}: {
  caseId: string;
  readOnly: boolean;
}) {
  const composing = useRef(false);
  const [matrix, setMatrix] = useState<EvidenceMatrixOutput | null>(null);
  const [propTitle, setPropTitle] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async (signal?: AbortSignal) => {
    setError('');
    try {
      const data = await evidenceMatrixApi.get(caseId, signal);
      if (!signal?.aborted) setMatrix(data);
    } catch (cause) {
      if (!signal?.aborted) setError(describeError(cause));
    }
  }, [caseId]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  async function addProposition(event: React.FormEvent) {
    event.preventDefault();
    if (readOnly || busy || composing.current || !propTitle.trim()) return;
    setBusy(true);
    setError('');
    try {
      const next = await evidenceMatrixApi.addProposition(caseId, {
        title: propTitle.trim(),
      });
      setPropTitle('');
      setMatrix(next);
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  async function setCell(
    row: EvidenceMatrixOutput['rows'][number],
    propositionId: string,
    existing: MatrixCellOut | undefined,
    value: string,
  ) {
    if (readOnly || busy) return;
    setBusy(true);
    setError('');
    try {
      if (!value && existing) {
        setMatrix(await evidenceMatrixApi.removeCell(caseId, existing.id, existing.revision));
      } else if (value) {
        setMatrix(await evidenceMatrixApi.upsertCell(caseId, {
          proposition_id: propositionId,
          evidence_item_id: row.target_kind === 'evidence_item' ? row.target_id : null,
          material_id: row.target_kind === 'material' ? row.target_id : null,
          strength: value as FactMatrixStrength,
          note: existing?.note ?? null,
          source_ref: existing?.source_ref ?? null,
          expected_revision: existing?.revision ?? null,
        }));
      }
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  if (!matrix) {
    return error
      ? <p role="alert" className="graph-error">错误：{error}</p>
      : <p className="progress-loading">覆盖矩阵加载中…</p>;
  }

  const cellMap = new Map<string, MatrixCellOut>();
  for (const cell of matrix.cells) {
    const key = cell.evidence_item_id
      ? `evidence_item:${cell.evidence_item_id}:${cell.proposition_id}`
      : `material:${cell.material_id}:${cell.proposition_id}`;
    cellMap.set(key, cell);
  }

  return (
    <section className="evidence-fact-matrix" aria-label="证据与待证事实覆盖矩阵">
      <header className="progress-review-head">
        <div>
          <h2>证据—待证事实二维覆盖矩阵</h2>
          <p className="muted">
            空白列（致命缺口）：{matrix.blank_proposition_ids.length} ·
            孤证列：{matrix.isolated_proposition_ids.length} ·
            被反驳列：{matrix.rebutted_proposition_ids.length}
          </p>
        </div>
        <a
          className="export-link"
          href={evidenceMatrixApi.exportUrl(caseId)}
          download="待证事实覆盖矩阵.csv"
        >
          导出矩阵 CSV
        </a>
      </header>

      {error ? <p role="alert" className="graph-error">错误：{error}</p> : null}

      <form className="matrix-add-prop" onSubmit={(event) => void addProposition(event)}>
        <label htmlFor="matrix-prop-title">新增待证事实列
          <input
            id="matrix-prop-title"
            value={propTitle}
            disabled={readOnly || busy}
            onCompositionStart={() => { composing.current = true; }}
            onCompositionEnd={() => { composing.current = false; }}
            onChange={(event) => setPropTitle(event.target.value)}
            placeholder="例如：被告已收货未付款"
            required
          />
        </label>
        <button type="submit" disabled={readOnly || busy || !propTitle.trim()}>
          添加待证事实
        </button>
      </form>

      {matrix.propositions.length === 0 ? (
        <p className="muted">请先添加至少一项待证事实列。</p>
      ) : (
        <div className="matrix-table-wrap">
          <table className="evidence-matrix-table">
            <thead>
              <tr>
                <th scope="col">证据 / 材料</th>
                {matrix.propositions.map((prop) => (
                  <th
                    key={prop.id}
                    scope="col"
                    className={
                      prop.is_blank
                        ? 'matrix-col-blank'
                        : prop.has_rebutted
                          ? 'matrix-col-rebutted'
                          : prop.is_isolated
                            ? 'matrix-col-isolated'
                            : undefined
                    }
                  >
                    <div>{prop.title}</div>
                    {prop.is_blank ? <small>举证致命缺口</small> : null}
                    {prop.has_rebutted ? <small>含已被反驳点</small> : null}
                    {!prop.is_blank && prop.is_isolated ? <small>单格孤证</small> : null}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {matrix.rows.map((row) => (
                <tr key={`${row.target_kind}:${row.target_id}`}>
                  <th scope="row">
                    {row.code ? <strong>{row.code} · </strong> : null}
                    <span>{row.title}</span>
                  </th>
                  {matrix.propositions.map((prop) => {
                    const existing = cellMap.get(`${row.target_kind}:${row.target_id}:${prop.id}`);
                    return (
                      <td
                        key={prop.id}
                        className={existing ? `matrix-cell strength-${existing.strength}` : 'matrix-cell-empty'}
                      >
                        <select
                          aria-label={`${row.title} × ${prop.title}`}
                          value={existing?.strength ?? ''}
                          disabled={readOnly || busy}
                          onChange={(event) => void setCell(row, prop.id, existing, event.target.value)}
                        >
                          <option value="">未覆盖</option>
                          {(['direct', 'indirect', 'isolated', 'rebutted'] as const).map((st) => (
                            <option key={st} value={st}>{STRENGTH_LABELS[st]}</option>
                          ))}
                        </select>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
