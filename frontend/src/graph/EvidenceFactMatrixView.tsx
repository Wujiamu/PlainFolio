import { useCallback, useEffect, useRef, useState } from 'react';
import { describeError } from '../api/client';
import { evidenceMatrixApi } from '../api/endpoints';
import type {
  EvidenceMatrixOutput,
  FactMatrixStrength,
  MatrixCellOut,
  MatrixProposalOut,
} from '../api/endpoints';
import { EXPORT_SVG_FONT_FAMILY } from '../ui/exportMeta';
import { downloadSvgFile } from './exportSvg';

const STRENGTH_LABELS: Record<FactMatrixStrength, string> = {
  direct: '直接证明',
  indirect: '间接印证',
  isolated: '孤证',
  rebutted: '已被反驳',
};

const FONT = EXPORT_SVG_FONT_FAMILY;

const SEGMENT_UUID_RE =
  /^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;

/**
 * 与后端 `resolve_fact_source_ref` 同一判定：只有 `seg:<uuid>` 与裸片段 UUID 才是
 * 可定位的同案片段引用；其余自由文字（如「合同第 3 页第 2 段」）按原文展示，不当链接。
 * 返回规范化后的裸片段 UUID，非片段引用返回 null。
 */
export function segmentRefId(sourceRef: string): string | null {
  const trimmed = sourceRef.trim();
  const body = /^seg:/i.test(trimmed) ? trimmed.slice(4).trim() : trimmed;
  return SEGMENT_UUID_RE.test(body) ? body : null;
}

function escapeXml(value: string): string {
  return value.replace(/[&<>"']/g, (char) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&apos;',
  })[char] ?? char);
}

function textWidth(text: string, size: number): number {
  let units = 0;
  for (const char of text) {
    units += /[\u2e80-\u9fff\uff00-\uffef]/.test(char) ? 1 : 0.56;
  }
  return units * size;
}

function truncate(text: string, maxWidth: number, size: number): string {
  if (textWidth(text, size) <= maxWidth) return text;
  let result = '';
  for (const char of text) {
    if (textWidth(`${result}${char}…`, size) > maxWidth) break;
    result += char;
  }
  return `${result}…`;
}

function cellText(cell: MatrixCellOut | undefined): string {
  if (!cell) return '未覆盖';
  const label = STRENGTH_LABELS[cell.strength] ?? cell.strength;
  return cell.note ? `${label}（${cell.note}）` : label;
}

/** 与屏幕表格同一份投影生成 SVG 工作表：白底、固定列宽、文字截断与 XML 转义。 */
export function buildMatrixSvg(
  matrix: EvidenceMatrixOutput,
  caseTitle: string,
  generatedAt = new Date(),
): { svg: string; width: number; height: number } {
  const firstCol = 200;
  const colWidth = 150;
  const rowHeight = 42;
  const headerHeight = 96;
  const pad = 24;
  const width = pad * 2 + firstCol + Math.max(matrix.propositions.length, 1) * colWidth;
  const height = headerHeight + rowHeight * Math.max(matrix.rows.length, 1) + 44;
  const stamp = new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  }).format(generatedAt);
  const cellMap = new Map<string, MatrixCellOut>();
  for (const cell of matrix.cells) {
    const key = cell.evidence_item_id
      ? `evidence_item:${cell.evidence_item_id}:${cell.proposition_id}`
      : `material:${cell.material_id}:${cell.proposition_id}`;
    cellMap.set(key, cell);
  }
  const parts: string[] = [
    `<!-- 由法律工作台按当前生效的矩阵投影导出，仅含本案已登记证据与待证事实；生成于 ${stamp} -->`,
    `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" `
      + `viewBox="0 0 ${width} ${height}" font-family='${FONT}'>`,
    '<metadata><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
      + 'xmlns:dc="http://purl.org/dc/elements/1.1/"><rdf:Description>'
      + `<dc:title>${escapeXml('证据—待证事实覆盖矩阵')}</dc:title>`
      + '<dc:creator>PlainFolio (素章)</dc:creator>'
      + '</rdf:Description></rdf:RDF></metadata>',
    `<rect width="${width}" height="${height}" fill="#ffffff"/>`,
    `<text x="${pad}" y="34" font-size="18" font-weight="700" fill="#202c29">`
      + `${escapeXml('证据—待证事实覆盖矩阵')}</text>`,
    `<text x="${pad}" y="56" font-size="12" fill="#53635c">`
      + `${escapeXml(caseTitle)} · 空白列 ${matrix.blank_proposition_ids.length} · `
      + `孤证列 ${matrix.isolated_proposition_ids.length} · `
      + `被反驳列 ${matrix.rebutted_proposition_ids.length}</text>`,
    `<line x1="${pad}" y1="68" x2="${width - pad}" y2="68" stroke="#d7ded7"/>`,
  ];

  // 表头：第一列固定，待证事实列按投影顺序。
  parts.push(`<rect x="${pad}" y="${headerHeight - 26}" width="${firstCol}" height="26" `
    + 'fill="#eef3ef" stroke="#c6d0c8"/>');
  parts.push(`<text x="${pad + 8}" y="${headerHeight - 8}" font-size="11" font-weight="700" `
    + `fill="#44574d">${escapeXml('证据 / 材料')}</text>`);
  matrix.propositions.forEach((prop, index) => {
    const x = pad + firstCol + index * colWidth;
    const fill = prop.is_blank ? '#fdecec' : prop.has_rebutted ? '#fff3cd'
      : prop.is_isolated ? '#eef3ef' : '#f7f9f7';
    parts.push(`<rect x="${x}" y="${headerHeight - 26}" width="${colWidth}" height="26" `
      + `fill="${fill}" stroke="#c6d0c8"/>`);
    parts.push(`<text x="${x + 6}" y="${headerHeight - 8}" font-size="11" font-weight="700" `
      + `fill="#202c29">${escapeXml(truncate(prop.title, colWidth - 12, 11))}</text>`);
  });

  if (matrix.rows.length === 0) {
    parts.push(`<text x="${pad}" y="${headerHeight + 22}" font-size="12" fill="#6b6862">`
      + `${escapeXml('本案暂无证据条目或材料。')}</text>`);
  }
  matrix.rows.forEach((row, rowIndex) => {
    const y = headerHeight + rowIndex * rowHeight;
    parts.push(`<rect x="${pad}" y="${y}" width="${firstCol}" height="${rowHeight}" `
      + 'fill="#ffffff" stroke="#d7ded7"/>');
    const label = `${row.code ? `${row.code} · ` : ''}${row.title}`;
    parts.push(`<text x="${pad + 8}" y="${y + 25}" font-size="11" fill="#202c29">`
      + `${escapeXml(truncate(label, firstCol - 16, 11))}</text>`);
    matrix.propositions.forEach((prop, colIndex) => {
      const x = pad + firstCol + colIndex * colWidth;
      const cell = cellMap.get(`${row.target_kind}:${row.target_id}:${prop.id}`);
      const fill = !cell ? '#fbfbfa' : cell.strength === 'rebutted' ? '#fdecec'
        : cell.strength === 'isolated' ? '#fff8e6' : '#f2f7f3';
      parts.push(`<rect x="${x}" y="${y}" width="${colWidth}" height="${rowHeight}" `
        + `fill="${fill}" stroke="#d7ded7"/>`);
      parts.push(`<text x="${x + 6}" y="${y + 25}" font-size="10.5" `
        + `fill="${cell ? '#202c29' : '#8b8f8b'}">`
        + `${escapeXml(truncate(cellText(cell), colWidth - 12, 10.5))}</text>`);
    });
  });

  parts.push(`<text x="${pad}" y="${height - 16}" font-size="10" fill="#6b6862">`
    + `${escapeXml(`内部工作表 · 导出 ${stamp} · 仅含已确认编号，待确认提案不在本表`)}</text>`);
  parts.push('</svg>');
  return { svg: parts.join(''), width, height };
}

export function matrixSvgFileName(date = new Date()): string {
  const stamp = new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  }).format(date);
  return `待证事实覆盖矩阵-${stamp}.svg`;
}

export function EvidenceFactMatrixView({
  caseId,
  readOnly,
  caseTitle = '',
  onOpenSource,
}: {
  caseId: string;
  readOnly: boolean;
  caseTitle?: string;
  /** 有 source_ref 的单元格跳同案原文；由页面复用现有 SourcePreview。 */
  onOpenSource?: (sourceRef: string) => void;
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
        // 人工只改证明力时只提交 strength、目标与 expected_revision：共享后端按
        // 省略字段保留原 note/source_ref，避免把本格已存的人工出处回传触发校验
        // （数据库若保留旧失效引用，会被新增校验驳回当前更新）。
        const body = {
          proposition_id: propositionId,
          evidence_item_id: row.target_kind === 'evidence_item' ? row.target_id : null,
          material_id: row.target_kind === 'material' ? row.target_id : null,
          strength: value as FactMatrixStrength,
          expected_revision: existing?.revision ?? null,
        } as Parameters<typeof evidenceMatrixApi.upsertCell>[1];
        setMatrix(await evidenceMatrixApi.upsertCell(caseId, body));
      }
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  async function reviewProposal(proposal: MatrixProposalOut, action: 'accept' | 'reject') {
    if (readOnly || busy) return;
    setBusy(true);
    setError('');
    try {
      setMatrix(action === 'accept'
        ? await evidenceMatrixApi.acceptProposal(caseId, proposal.id)
        : await evidenceMatrixApi.rejectProposal(caseId, proposal.id));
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
  const proposals = matrix.pending_proposals ?? [];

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
        <button
          type="button"
          className="export-link"
          onClick={() => {
            const { svg } = buildMatrixSvg(matrix, caseTitle);
            downloadSvgFile(matrixSvgFileName(), svg);
          }}
        >
          导出矩阵 SVG
        </button>
      </header>

      {error ? <p role="alert" className="graph-error">错误：{error}</p> : null}

      {proposals.length > 0 ? (
        <section className="matrix-proposals" aria-label="待确认的 Agent 矩阵改动">
          <h3>待确认的 Agent 改动（{matrix.pending_count ?? proposals.length}）</h3>
          <p className="muted">
            这些改动尚未写入正式矩阵，不参与缺口统计与 CSV 导出；确认后才生效。
          </p>
          <ul>
            {proposals.map((proposal) => (
              <li key={proposal.id} className="matrix-proposal-item">
                <div>
                  <span className="graph-badge pending">待确认</span>
                  <strong>
                    {proposal.kind === 'proposition' ? '新增待证事实列' : '单元格修订'}
                  </strong>
                  <ProposalSummary proposal={proposal} matrix={matrix} />
                </div>
                <div className="matrix-proposal-actions">
                  <button type="button" disabled={readOnly || busy}
                    onClick={() => void reviewProposal(proposal, 'accept')}>
                    接受
                  </button>
                  <button type="button" disabled={readOnly || busy}
                    onClick={() => void reviewProposal(proposal, 'reject')}>
                    驳回
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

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
                    // 只有 `seg:<uuid>` / 裸片段 UUID 才是可定位出处；自由文字按原文展示，不包装成「查原文」。
                    const refId = existing?.source_ref ? segmentRefId(existing.source_ref) : null;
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
                        {refId && onOpenSource ? (
                          <button
                            type="button"
                            className="matrix-source-link"
                            onClick={() => onOpenSource(existing!.source_ref!)}
                          >
                            查原文
                          </button>
                        ) : existing?.source_ref ? (
                          <span className="matrix-source-note">{existing.source_ref}</span>
                        ) : null}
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

function _shortValue(value: unknown, limit = 16): string {
  const text = typeof value === 'string' ? value : value == null ? '' : String(value);
  return text.length > limit ? `${text.slice(0, limit)}…` : text;
}

/**
 * 区分「字段被省略（保留原值）」与「显式 null（清除）」。
 * omitted → 返回 null（不提示）；显式 null → “清除备注/清除出处”，并列出旧短值便于比对。
 */
function _changeSummary(
  label: string,
  present: boolean,
  value: unknown,
  previous: unknown,
): string | null {
  if (!present) return null;
  if (typeof value === 'string' && value) return `${label}：${value}`;
  const old = typeof previous === 'string' && previous ? `：原「${_shortValue(previous)}」` : '';
  return `清除${label}${old}`;
}

function ProposalSummary({
  proposal,
  matrix,
}: {
  proposal: MatrixProposalOut;
  matrix: EvidenceMatrixOutput;
}) {
  const payload = proposal.payload as Record<string, unknown>;
  const propTitle = (id: unknown) =>
    matrix.propositions.find((prop) => prop.id === id)?.title ?? '未知待证事实';
  if (proposal.kind === 'proposition') {
    return (
      <span className="matrix-proposal-detail">
        {' '}「{String(payload.title ?? '')}」
        {payload.category ? `（${String(payload.category)}）` : null}
      </span>
    );
  }
  const targetKind = payload.evidence_item_id ? 'evidence_item' : 'material';
  const targetId = String(payload.evidence_item_id ?? payload.material_id ?? '');
  const row = matrix.rows.find(
    (item) => item.target_kind === targetKind && item.target_id === targetId,
  );
  const before = proposal.target_snapshot as Record<string, unknown> | null;
  const strength = payload.strength as FactMatrixStrength | undefined;
  const beforeLabel = before
    ? STRENGTH_LABELS[before.strength as FactMatrixStrength] ?? String(before.strength)
    : '未覆盖';
  // payload 里「键是否存在」才是语义边界：省略=保留，显式为 null=清除。
  const hasNote = Object.prototype.hasOwnProperty.call(payload, 'note');
  const hasSource = Object.prototype.hasOwnProperty.call(payload, 'source_ref');
  const noteChange = _changeSummary('备注', hasNote, payload.note, before?.note);
  const sourceChange = _changeSummary('出处', hasSource, payload.source_ref, before?.source_ref);
  return (
    <span className="matrix-proposal-detail">
      {' '}{row?.code ? `${row.code} · ` : ''}{row?.title ?? '未知证据 / 材料'}
      {' × '}{propTitle(payload.proposition_id)}
      {'：'}{beforeLabel}{' → '}{strength ? STRENGTH_LABELS[strength] : String(payload.strength)}
      {noteChange ? `（${noteChange}）` : null}
      {sourceChange ? `（${sourceChange}）` : null}
    </span>
  );
}
