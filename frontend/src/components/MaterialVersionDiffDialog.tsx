/** Multi-version document visual diff dialog (P2-H7 / TP-2.3B). */
import { useCallback, useEffect, useRef, useState } from 'react';
import { describeError } from '../api/client';
import { materialsApi } from '../api/endpoints';
import type { FileVersionDiffOutput, FileVersionSummary } from '../api/endpoints';
import { Button, EmptyState, ErrorState, LoadingState } from '../ui/primitives';
import { palette, radius, spacing } from '../ui/tokens';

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
  const [error, setError] = useState<string | null>(null);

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

  useEffect(() => {
    const controller = new AbortController();
    setError(null);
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
        if (!controller.signal.aborted) setError(describeError(cause));
      });
    return () => controller.abort();
  }, [caseId, materialId, currentVersionId]);

  const runDiff = useCallback(async (l: string, r: string, signal?: AbortSignal) => {
    if (!l || !r) return;
    setLoading(true);
    setError(null);
    try {
      const out = await materialsApi.diffVersions(caseId, l, r, signal);
      if (!signal?.aborted) setDiff(out);
    } catch (cause: unknown) {
      if (!signal?.aborted) setError(describeError(cause));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [caseId]);

  useEffect(() => {
    if (!leftId || !rightId) return;
    const controller = new AbortController();
    void runDiff(leftId, rightId, controller.signal);
    return () => controller.abort();
  }, [leftId, rightId, runDiff]);

  const visibleBlocks = (diff?.blocks ?? []).filter((b) => (onlyChanged ? b.op !== 'equal' : true));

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
          <select aria-label="基准版本" value={leftId} onChange={(e) => setLeftId(e.target.value)} style={{ marginLeft: 4 }}>
            {versions.map((v) => (
              <option key={v.file_version_id} value={v.file_version_id}>
                {v.material_name}（{v.kind === 'original' ? '原件' : '工作版'} · {v.file_version_id.slice(0, 8)}）
              </option>
            ))}
          </select>
        </label>
        <label style={{ fontSize: 13 }}>
          对照版：
          <select aria-label="对照版本" value={rightId} onChange={(e) => setRightId(e.target.value)} style={{ marginLeft: 4 }}>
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

      {diff ? (
        <p style={{ fontSize: 12, color: palette.textMuted, margin: `0 0 ${spacing.sm}px` }}>
          变更块 {diff.summary.changed_blocks} 处 · 新增 {diff.summary.added_lines} 行 · 删除 {diff.summary.deleted_lines} 行 · 相同 {diff.summary.equal_lines} 行
        </p>
      ) : null}

      {error ? <ErrorState message={error} onRetry={() => void runDiff(leftId, rightId)} /> : null}
      {loading ? <LoadingState label="正在对比提取文本…" /> : null}

      {!loading && diff && visibleBlocks.length === 0 ? (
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
