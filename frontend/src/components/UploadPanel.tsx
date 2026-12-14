/** Batch upload from the browser: real relative paths, per-file outcome, retry. */
import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { ApiError, describeError } from '../api/client';
import { materialsApi } from '../api/endpoints';
import type { IntakeItem, JobStatusOutput } from '../api/endpoints';
import { Button, Field, StatusText, inputStyle } from '../ui/primitives';
import { palette, radius, spacing } from '../ui/tokens';

const MAX_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024;
// The running batch has to survive a reload or a collapsed panel: keeping it in
// component state alone meant the job kept running with nothing tracking it.
const TRACK_KEY = (caseId: string) => `lwb.intake.${caseId}`;
const ITEM_PAGE = 200;

type Batch = { intakeId: string; jobId: string };

function recall(caseId: string): Batch[] {
  try {
    const raw = window.sessionStorage.getItem(TRACK_KEY(caseId));
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    const entries: unknown[] = Array.isArray(parsed) ? parsed : [parsed];
    return entries.filter((value): value is Batch => {
      if (typeof value !== 'object' || value === null) return false;
      const batch = value as Partial<Batch>;
      return typeof batch.intakeId === 'string' && typeof batch.jobId === 'string';
    });
  } catch {
    return [];
  }
}

function remember(caseId: string, batches: Batch[]) {
  try {
    if (batches.length) window.sessionStorage.setItem(TRACK_KEY(caseId), JSON.stringify(batches));
    else window.sessionStorage.removeItem(TRACK_KEY(caseId));
  } catch {
    // Tracking continues for this page if browser storage is blocked.
  }
}

function forgetBatch(caseId: string, jobId: string) {
  remember(caseId, recall(caseId).filter((batch) => batch.jobId !== jobId));
}

export interface UploadOutcome {
  intakeId: string;
  jobId: string;
  succeeded: number;
  failed: number;
}

const STATUS_TEXT: Record<IntakeItem['status'], string> = {
  pending: '待处理',
  copying: '复制中',
  published: '已发布',
  ready: '就绪',
  failed: '失败',
  skipped: '已跳过',
};

export function UploadPanel({ caseId, onUploaded, visible = true }: {
  caseId: string;
  visible?: boolean;
  onUploaded: (outcome: UploadOutcome) => void;
}) {
  const [files, setFiles] = useState<File[]>([]);
  const sourceId = useId();
  const [label, setLabel] = useState('');
  const [busy, setBusy] = useState(false);
  const [readError, setReadError] = useState<string | null>(null);
  const [requestError, setRequestError] = useState<string | null>(null);
  const error = requestError || readError;
  const [items, setItems] = useState<IntakeItem[] | null>(null);
  const [job, setJob] = useState<JobStatusOutput | null>(null);
  const active = useRef<Batch | null>(null);
  const trackers = useRef(new Map<string, AbortController>());
  const notified = useRef(new Set<string>());
  const mounted = useRef(false);
  const notifyUploaded = useRef(onUploaded);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const requestKey = useRef<string>(crypto.randomUUID());

  useEffect(() => { notifyUploaded.current = onUploaded; }, [onUploaded]);

  const watch = useCallback((batch: Batch) => {
    const running = trackers.current;
    running.get(batch.jobId)?.abort();
    const controller = new AbortController();
    const { signal } = controller;
    running.set(batch.jobId, controller);
    let timer: number | undefined;
    signal.addEventListener('abort', () => window.clearTimeout(timer), { once: true });

    async function read() {
      try {
        const status = await materialsApi.job(caseId, batch.jobId, signal);
        const all: IntakeItem[] = [];
        for (let offset = 0; !signal.aborted; offset += ITEM_PAGE) {
          const page = await materialsApi.intakeItems(caseId, batch.intakeId, offset, ITEM_PAGE, signal);
          all.push(...page.items);
          if (page.items.length < ITEM_PAGE) break;
        }
        if (signal.aborted) return;
        if (active.current === batch) {
          setItems(all);
          setJob(status);
          setReadError(null);
        }
        if (status.status === 'succeeded' || status.status === 'partial' || status.status === 'failed') {
          running.delete(batch.jobId);
          if (active.current !== batch) forgetBatch(caseId, batch.jobId);
          if (!notified.current.has(batch.jobId)) {
            notified.current.add(batch.jobId);
            notifyUploaded.current({
              ...batch,
              succeeded: all.filter((item) => item.status === 'ready').length,
              failed: all.filter((item) => item.status === 'failed').length,
            });
          }
          return;
        }
      } catch (cause) {
        if (signal.aborted) return;
        if (active.current === batch) setReadError(describeError(cause));
        if (cause instanceof ApiError && ['not_found', 'case_mismatch'].includes(cause.code)) {
          running.delete(batch.jobId);
          forgetBatch(caseId, batch.jobId);
          if (active.current === batch) {
            active.current = null;
            setJob(null);
            setItems(null);
          }
          return;
        }
      }
      if (!signal.aborted) timer = window.setTimeout(() => void read(), 1500);
    }

    void read();
  }, [caseId]);

  useEffect(() => {
    mounted.current = true;
    const running = trackers.current;
    const saved = recall(caseId);
    active.current = saved.at(-1) ?? null;
    saved.forEach(watch);
    return () => {
      mounted.current = false;
      running.forEach((controller) => controller.abort());
      running.clear();
    };
  }, [caseId, watch]);

  const totalBytes = files.reduce((sum, file) => sum + file.size, 0);
  const overLimit = totalBytes > MAX_UPLOAD_BYTES;

  function addFiles(list: FileList | null) {
    if (!list) return;
    requestKey.current = crypto.randomUUID();
    setFiles(Array.from(list));
    setRequestError(null);
  }

  async function upload() {
    if (files.length === 0 || overLimit) return;
    setBusy(true);
    setRequestError(null);
    try {
      const form = new FormData();
      form.set('source_label', label.trim() || '浏览器上传');
      form.set('request_key', requestKey.current);
      for (const file of files) {
        const relative = file.webkitRelativePath || file.name;
        form.append('relative_paths', relative);
        form.append('files', file, relative);
      }
      const created = await materialsApi.upload(caseId, form);
      const batch = { intakeId: created.intake_id, jobId: created.job_id };
      const pending = recall(caseId).filter((item) =>
        item.jobId !== batch.jobId && !notified.current.has(item.jobId));
      remember(caseId, [...pending, batch]);
      if (!mounted.current) return;
      active.current = batch;
      setReadError(null);
      notified.current.delete(batch.jobId);
      setItems(null);
      setJob(null);
      watch(batch);
    } catch (cause) {
      if (mounted.current) setRequestError(describeError(cause));
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  function refresh() {
    if (active.current) watch(active.current);
  }

  async function retry() {
    const batch = active.current;
    if (!batch || busy) return;
    setBusy(true);
    setRequestError(null);
    try {
      await materialsApi.retry(caseId, batch.jobId);
      if (!mounted.current || active.current !== batch) return;
      notified.current.delete(batch.jobId);
      setJob(null);
      setItems(null);
      watch(batch);
    } catch (cause) {
      if (mounted.current && active.current === batch) setRequestError(describeError(cause));
    } finally {
      if (mounted.current && active.current === batch) setBusy(false);
    }
  }

  if (!visible) return null;

  const ready = items?.filter((item) => item.status === 'ready').length ?? 0;
  const failed = items?.filter((item) => item.status === 'failed').length ?? 0;
  const skipped = items?.filter((item) => item.status === 'skipped').length ?? 0;

  return (
    <section style={{ border: `1px solid ${palette.border}`, borderRadius: radius.md,
                      padding: spacing.lg, marginBottom: spacing.lg, background: palette.surface }}>
      <Field label="来源说明" controlId={sourceId}
             hint="填写本批材料的导入说明。单份材料的取得方式可在材料详情登记。">
        <input id={sourceId} aria-describedby={`${sourceId}-hint`} value={label} onChange={(event) => setLabel(event.target.value)}
               placeholder="例如：委托人提供的合同材料" style={inputStyle} />
      </Field>

      <div style={{ display: 'flex', gap: spacing.sm, alignItems: 'center', flexWrap: 'wrap' }}>
        <input ref={inputRef} type="file" multiple hidden
               onChange={(event) => addFiles(event.target.files)} />
        <Button variant="quiet" onClick={() => inputRef.current?.click()}>选择文件</Button>
        <Button variant="quiet" disabled={busy} onClick={() => void upload()}>
          {busy ? '上传中…' : `上传 ${files.length} 个文件`}
        </Button>
        {files.length > 0 ? (
          <span style={{ fontSize: 12, color: palette.textMuted }}>
            合计 {(totalBytes / 1024 / 1024).toFixed(1)} MB
          </span>
        ) : null}
      </div>

      {overLimit ? (
        <p style={{ marginTop: spacing.sm }}>
          <StatusText tone="error">
            单批总大小上限为 {(MAX_UPLOAD_BYTES / 1024 / 1024 / 1024).toFixed(0)} GB，
            当前为 {(totalBytes / 1024 / 1024 / 1024).toFixed(2)} GB，请分批上传。
          </StatusText>
        </p>
      ) : null}

      {error ? <p style={{ marginTop: spacing.sm }}><StatusText tone="error">{error}</StatusText>
        {!job && active.current ? <Button variant="quiet" onClick={refresh}>刷新状态</Button> : null}
      </p> : null}

      {job ? (
        <p style={{ marginTop: spacing.md, fontSize: 13 }}>
          任务 {job.status === 'succeeded' ? '已完成' : job.status === 'partial' ? '部分完成'
            : job.status === 'failed' ? '失败' : '进行中'}
          （{job.completed_units}/{job.total_units}）· 就绪 {ready} · 失败 {failed} · 跳过 {skipped}
          {failed > 0 ? (
            <span style={{ marginLeft: spacing.sm }}>
              <Button variant="quiet" disabled={busy} onClick={() => void retry()}>重试失败项</Button>
            </span>
          ) : null}
          <span style={{ marginLeft: spacing.sm }}>
            <Button variant="quiet" onClick={refresh}>刷新状态</Button>
          </span>
        </p>
      ) : null}

      {items && items.length > 0 ? (
        <ul style={{ listStyle: 'none', margin: `${spacing.sm}px 0 0`, padding: 0,
                     maxHeight: 220, overflowY: 'auto', fontSize: 13 }}>
          {items.map((item) => (
            <li key={item.intake_item_id} style={{ padding: `${spacing.xs}px 0`,
                                                   borderTop: `1px solid ${palette.border}` }}>
              <span style={{ wordBreak: 'break-all' }}>{item.relative_source}</span>
              {' · '}
              <StatusText tone={item.status === 'ready' ? 'ok'
                : item.status === 'failed' ? 'error'
                : item.status === 'skipped' ? 'muted' : 'warn'}>
                {STATUS_TEXT[item.status]}
              </StatusText>
              {item.error_message ? (
                <span style={{ color: palette.danger }}> — {item.error_message}</span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}
