/** Multi-version document visual diff dialog (P2-H7 / TP-2.3B). */
import { useCallback, useEffect, useRef, useState } from 'react';
import { describeError } from '../api/client';
import { materialsApi } from '../api/endpoints';
import type { FileVersionDiffOutput, FileVersionSummary } from '../api/endpoints';
import { Button, EmptyState, ErrorState, LoadingState } from '../ui/primitives';
import { palette, radius, spacing } from '../ui/tokens';

type DiffSide = FileVersionDiffOutput['left'];

/**
 * Parse-run statuses that mean the stored segments are the version's text.
 * `extracted`/`ocr_done` are the per-unit equivalents; keeping them here makes
 * the dialog tolerant of the unit-level status while the API reports run status.
 */
const TEXT_STATUSES = new Set(['complete', 'partial', 'extracted', 'ocr_done']);
/** Statuses where text exists but extraction did not finish cleanly. */
const INCOMPLETE_STATUSES = new Set(['partial']);

function hasComparableText(side: DiffSide): boolean {
  return side.segment_count > 0 && TEXT_STATUSES.has(side.parse_status);
}

export function MaterialVersionDiffDialog({
  caseId,
  materialId,
  currentVersionId,
  onClose,
}: {
  caseId: string;
  materialId: string;
  currentVersionId?: string;
  onClose: () => void;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [versions, setVersions] = useState<FileVersionSummary[]>([]);
  const [leftId, setLeftId] = useState('');
  const [rightId, setRightId] = useState('');
  const [onlyChanged, setOnlyChanged] = useState(true);
  const [diff, setDiff] = useState<FileVersionDiffOutput | null>(null);
  const [loading, setLoading] = useState(false);
  const [versionsError, setVersionsError] = useState<string | null>(null);
  const [diffError, setDiffError] = useState<string | null>(null);
  const [versionsToken, setVersionsToken] = useState(0);
  const [diffToken, setDiffToken] = useState(0);
  // Every diff request gets a sequence number.  Manual retries and automatic
  // pair changes share this counter, so a late response from an older attempt
  // can never write the current pair's body, summary or counts.
  const diffSequence = useRef(0);

  useEffect(() => {
    const el = dialogRef.current;
    if (!el) return;
    if (!el.open && typeof el.showModal === 'function') {
      try {
        el.showModal();
      } catch {
        el.setAttribute('open', '');
      }
    } else if (!el.open) {
      el.setAttribute('open', '');
    }
  }, []);

  // Switching material (or case) destroys the previous comparison and its
  // selection before the new version list arrives.
  useEffect(() => {
    setVersions([]);
    setLeftId('');
    setRightId('');
    setDiff(null);
    setLoading(false);
    setVersionsError(null);
    setDiffError(null);
  }, [caseId, materialId]);

  useEffect(() => {
    const controller = new AbortController();
    setVersionsError(null);
    materialsApi.fileVersions(caseId, undefined, controller.signal)
      .then((out) => {
        if (controller.signal.aborted) return;
        setVersions(out.items);
        const sameMat = out.items.filter((v) => v.material_id === materialId);
        const pool = sameMat.length >= 2 ? sameMat : out.items;
        if (pool.length >= 2) {
          setLeftId(pool[0].file_version_id);
          setRightId(
            currentVersionId && pool.some((v) => v.file_version_id === currentVersionId && v.file_version_id !== pool[0].file_version_id)
              ? currentVersionId
              : pool[pool.length - 1].file_version_id,
          );
        } else if (pool.length === 1) {
          setLeftId(pool[0].file_version_id);
          setRightId(pool[0].file_version_id);
        }
      })
      .catch((cause: unknown) => {
        if (!controller.signal.aborted) setVersionsError(describeError(cause));
      });
    return () => controller.abort();
  }, [caseId, materialId, currentVersionId, versionsToken]);

  useEffect(() => {
    if (!leftId || !rightId) {
      setDiff(null);
      setDiffError(null);
      setLoading(false);
      return;
    }
    const sequence = ++diffSequence.current;
    const controller = new AbortController();
    // Never leave the previous pair on screen while the new pair loads.
    setDiff(null);
    setDiffError(null);
    setLoading(true);
    materialsApi.diffVersions(caseId, leftId, rightId, controller.signal)
      .then((out) => {
        if (diffSequence.current === sequence) setDiff(out);
      })
      .catch((cause: unknown) => {
        if (diffSequence.current === sequence && !controller.signal.aborted) {
          setDiffError(describeError(cause));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted && diffSequence.current === sequence) setLoading(false);
      });
    return () => controller.abort();
  }, [caseId, leftId, rightId, diffToken]);

  const chooseLeft = useCallback((value: string) => {
    setDiff(null);
    setDiffError(null);
    setLeftId(value);
  }, []);

  const chooseRight = useCallback((value: string) => {
    setDiff(null);
    setDiffError(null);
    setRightId(value);
  }, []);

  const comparable = diff !== null
    && hasComparableText(diff.left)
    && hasComparableText(diff.right);
  const incomplete = diff !== null
    && comparable
    && (INCOMPLETE_STATUSES.has(diff.left.parse_status)
      || INCOMPLETE_STATUSES.has(diff.right.parse_status));
  const visibleBlocks = diff && comparable
    ? diff.blocks.filter((b) => (onlyChanged ? b.op !== 'equal' : true))
    : [];
  const missingSides = diff
    ? [
        hasComparableText(diff.left) ? null : '基准版',
        hasComparableText(diff.right) ? null : '对照版',
      ].filter((side): side is string => side !== null)
    : [];

  return (
    <dialog
      ref={dialogRef}
      className="work-dialog"
      aria-label="多版本文书对照"
      onClose={onClose}
      style={{ width: 'min(960px, 94vw)', maxHeight: '86vh', overflow: 'auto' }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: spacing.sm }}>
        <h2 style={{ margin: 0, fontSize: 16 }}>多版本文书视觉 Diff</h2>
        <Button variant="quiet" onClick={onClose}>关闭</Button>
      </div>

      <div style={{ display: 'flex', gap: spacing.sm, flexWrap: 'wrap', alignItems: 'center', marginBottom: spacing.md }}>
        <label style={{ fontSize: 13 }}>
          基准版：
          <select aria-label="基准版本" value={leftId} onChange={(e) => chooseLeft(e.target.value)} style={{ marginLeft: 4 }}>
            {versions.map((v) => (
              <option key={v.file_version_id} value={v.file_version_id}>
                {v.material_name}（{v.kind === 'original' ? '原件' : '工作版'} · {v.file_version_id.slice(0, 8)}）
              </option>
            ))}
          </select>
        </label>
        <label style={{ fontSize: 13 }}>
          对照版：
          <select aria-label="对照版本" value={rightId} onChange={(e) => chooseRight(e.target.value)} style={{ marginLeft: 4 }}>
            {versions.map((v) => (
              <option key={v.file_version_id} value={v.file_version_id}>
                {v.material_name}（{v.kind === 'original' ? '原件' : '工作版'} · {v.file_version_id.slice(0, 8)}）
              </option>
            ))}
          </select>
        </label>
        <label style={{ fontSize: 13, display: 'inline-flex', alignItems: 'center', gap: 4 }}>
          <input
            type="checkbox"
            checked={onlyChanged}
            onChange={(e) => setOnlyChanged(e.target.checked)}
          />
          仅看变更块
        </label>
      </div>

      {versionsError ? (
        <ErrorState message={versionsError} onRetry={() => setVersionsToken((token) => token + 1)} />
      ) : null}
      {diffError ? (
        <ErrorState message={diffError} onRetry={() => setDiffToken((token) => token + 1)} />
      ) : null}
      {loading ? <LoadingState label="正在对比提取文本…" /> : null}

      {!loading && diff && comparable ? (
        <p style={{ fontSize: 12, color: palette.textMuted, margin: `0 0 ${spacing.sm}px` }}>
          变更块 {diff.summary.changed_blocks} 处 · 新增 {diff.summary.added_lines} 行 · 删除 {diff.summary.deleted_lines} 行 · 相同 {diff.summary.equal_lines} 行
        </p>
      ) : null}
      {!loading && diff && incomplete ? (
        <p role="status" style={{ fontSize: 12, color: palette.textMuted, margin: `0 0 ${spacing.sm}px` }}>
          至少一个版本仅完成部分解析，对比结果可能不完整。
        </p>
      ) : null}

      {!loading && diff && !comparable ? (
        <EmptyState
          title="无可比较文本"
          detail={`${missingSides.join('、')}没有可提取文本（未解析完成或解析失败），请先完成解析或选择其他版本。`}
        />
      ) : null}

      {!loading && diff && comparable && visibleBlocks.length === 0 ? (
        <EmptyState title="两版本文本完全一致" detail="可取消勾选「仅看变更块」查看全文。" />
      ) : null}

      {!loading && visibleBlocks.length > 0 ? (
        <div style={{ display: 'grid', gap: spacing.xs }}>
          {visibleBlocks.map((block, index) => (
            <div
              key={`${block.op}-${index}`}
              style={{
                display: 'grid',
                gridTemplateColumns: '1fr 1fr',
                gap: spacing.sm,
                border: `1px solid ${palette.border}`,
                borderRadius: radius.sm,
                padding: spacing.xs,
                fontSize: 13,
                fontFamily: 'inherit',
              }}
            >
              <div style={{
                background: block.op === 'delete' || block.op === 'replace' ? 'rgba(179, 38, 30, 0.08)' : 'transparent',
                padding: spacing.xs,
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-word',
              }}>
                {block.left_unit ? <div style={{ fontSize: 11, color: palette.textMuted }}>{block.left_unit}</div> : null}
                {block.left_lines.length ? block.left_lines.map((line, i) => <div key={i}>- {line}</div>) : <span style={{ color: palette.textMuted }}>（无）</span>}
              </div>
              <div style={{
                background: block.op === 'insert' || block.op === 'replace' ? 'rgba(47, 93, 80, 0.10)' : 'transparent',
                padding: spacing.xs,
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-word',
              }}>
                {block.right_unit ? <div style={{ fontSize: 11, color: palette.textMuted }}>{block.right_unit}</div> : null}
                {block.right_lines.length ? block.right_lines.map((line, i) => <div key={i}>+ {line}</div>) : <span style={{ color: palette.textMuted }}>（无）</span>}
              </div>
            </div>
          ))}
        </div>
      ) : null}
    </dialog>
  );
}
