import { useCallback, useEffect, useRef, useState } from 'react';
import { describeError } from '../api/client';
import { factEventsApi } from '../api/endpoints';
import type {
  FactDateCandidateOut,
  FactEventOut,
  FactEventTrack,
} from '../api/endpoints';

const TRACKS: { key: FactEventTrack; label: string }[] = [
  { key: 'contract', label: '合同流' },
  { key: 'fund', label: '资金流' },
  { key: 'communication', label: '沟通催告' },
  { key: 'procedure', label: '程序节点' },
];

export function FactTimelineWorkspace({
  caseId,
  readOnly,
  onSelectSourceRef,
}: {
  caseId: string;
  readOnly: boolean;
  onSelectSourceRef?: (sourceRef: string, materialId: string | null) => void;
}) {
  const composing = useRef(false);
  const [events, setEvents] = useState<FactEventOut[]>([]);
  const [candidates, setCandidates] = useState<FactDateCandidateOut[]>([]);
  const [confirmedOnly, setConfirmedOnly] = useState(false);
  const [track, setTrack] = useState<FactEventTrack>('contract');
  const [occurredOn, setOccurredOn] = useState('2026-10-01');
  const [title, setTitle] = useState('');
  const [summary, setSummary] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async (signal?: AbortSignal) => {
    setError('');
    try {
      const out = await factEventsApi.list(caseId, undefined, signal);
      if (!signal?.aborted) {
        setEvents(out.events);
        setCandidates(out.date_candidates);
      }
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
    if (readOnly || busy || composing.current || !title.trim() || !occurredOn) return;
    setBusy(true);
    setError('');
    try {
      await factEventsApi.create(caseId, {
        track,
        occurred_on: occurredOn,
        title: title.trim(),
        summary: summary.trim() || null,
        amount_cents: null,
        currency: null,
        material_id: null,
        source_ref: null,
      });
      setTitle('');
      setSummary('');
      await load();
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  async function promoteCandidate(cand: FactDateCandidateOut) {
    if (readOnly || busy) return;
    const targetDate = cand.normalized_date && /^\d{4}-\d{2}-\d{2}$/.test(cand.normalized_date)
      ? cand.normalized_date
      : occurredOn;
    setBusy(true);
    setError('');
    try {
      await factEventsApi.create(caseId, {
        track,
        occurred_on: targetDate,
        title: `${cand.material_title}（${cand.raw_text}）`.slice(0, 200),
        summary: null,
        amount_cents: null,
        currency: null,
        material_id: cand.material_id,
        source_ref: cand.source_ref,
      });
      await load();
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  async function reviewEvent(ev: FactEventOut, state: 'confirmed' | 'rejected') {
    if (readOnly || busy) return;
    setBusy(true);
    setError('');
    try {
      await factEventsApi.update(caseId, ev.id, {
        expected_revision: ev.revision,
        review_state: state,
      });
      await load();
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  async function removeEvent(ev: FactEventOut) {
    if (readOnly || busy) return;
    setBusy(true);
    setError('');
    try {
      await factEventsApi.remove(caseId, ev.id, ev.revision);
      await load();
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  const visibleEvents = confirmedOnly
    ? events.filter((ev) => ev.review_state === 'confirmed')
    : events;

  return (
    <section className="fact-timeline-workspace" aria-label="多轨案件事实时间线">
      <header className="progress-review-head">
        <h2>多轨案件事实时间线</h2>
        <label>
          <input
            type="checkbox"
            checked={confirmedOnly}
            onChange={(event) => setConfirmedOnly(event.target.checked)}
          />
          仅显示已确认（对外呈递口径）
        </label>
      </header>
      {error ? <p role="alert" className="progress-error">错误：{error}</p> : null}

      <form className="fact-add-form" onSubmit={(event) => void submit(event)}>
        <label htmlFor="fact-track">泳道
          <select
            id="fact-track"
            value={track}
            disabled={readOnly || busy}
            onChange={(event) => setTrack(event.target.value as FactEventTrack)}
          >
            {TRACKS.map((t) => (
              <option key={t.key} value={t.key}>{t.label}</option>
            ))}
          </select>
        </label>
        <label htmlFor="fact-date">发生日期
          <input
            id="fact-date"
            type="date"
            value={occurredOn}
            disabled={readOnly || busy}
            onChange={(event) => setOccurredOn(event.target.value)}
            required
          />
        </label>
        <label htmlFor="fact-title">事实标题
          <input
            id="fact-title"
            value={title}
            disabled={readOnly || busy}
            onCompositionStart={() => { composing.current = true; }}
            onCompositionEnd={() => { composing.current = false; }}
            onChange={(event) => setTitle(event.target.value)}
            placeholder="例如：双方签署补充协议"
            required
          />
        </label>
        <button type="submit" disabled={readOnly || busy || !title.trim()}>
          入轨事件
        </button>
      </form>

      {candidates.length > 0 ? (
        <section className="fact-candidates" aria-label="日期候选一键入轨">
          <strong>案卷识别日期候选</strong>
          <ul>
            {candidates.slice(0, 8).map((cand) => (
              <li key={`${cand.segment_id}-${cand.raw_text}`}>
                <span>{cand.material_title}：{cand.raw_text}</span>
                {cand.normalized_date ? <small className="muted">（{cand.normalized_date}）</small> : null}
                <button
                  type="button"
                  disabled={readOnly || busy}
                  onClick={() => void promoteCandidate(cand)}
                >
                  一键入轨
                </button>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <div className="fact-swimlanes" role="region" aria-label="四泳道事实轨道">
        {TRACKS.map((lane) => {
          const laneEvents = visibleEvents.filter((ev) => ev.track === lane.key);
          return (
            <article key={lane.key} className="fact-lane" aria-label={lane.label}>
              <h3>{lane.label}（{laneEvents.length}）</h3>
              {laneEvents.length === 0 ? (
                <p className="muted">该泳道暂无事实事件。</p>
              ) : (
                <ul>
                  {laneEvents.map((ev) => (
                    <li key={ev.id} className="fact-event-card">
                      <time dateTime={ev.occurred_on}>{ev.occurred_on}</time>
                      {' · '}
                      <strong>{ev.title}</strong>
                      {ev.review_state !== 'confirmed' ? (
                        <small className="muted">（待确认）</small>
                      ) : null}
                      {ev.review_state === 'pending' ? (
                        <span className="fact-review">
                          <button
                            type="button"
                            disabled={readOnly || busy}
                            onClick={() => void reviewEvent(ev, 'confirmed')}
                          >
                            确认入轨
                          </button>
                          <button
                            type="button"
                            disabled={readOnly || busy}
                            onClick={() => void reviewEvent(ev, 'rejected')}
                          >
                            驳回
                          </button>
                        </span>
                      ) : null}
                      {ev.source_ref && onSelectSourceRef ? (
                        <button
                          type="button"
                          onClick={() => onSelectSourceRef(ev.source_ref!, ev.material_id ?? null)}
                        >
                          查原文
                        </button>
                      ) : null}
                      <button
                        type="button"
                        disabled={readOnly || busy}
                        onClick={() => void removeEvent(ev)}
                      >
                        移除
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </article>
          );
        })}
      </div>
    </section>
  );
}
