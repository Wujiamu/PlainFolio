/**
 * 跨案工时负荷与期限月历只读面板（P2-H8 / TP-2.5B）：
 * 严格保持静态离线 CSS 布局，不引入第三方重型图表库。
 */
import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router';
import { describeError } from '../api/client';
import { casesApi } from '../api/endpoints';
import type { WorkloadProjectionOut } from '../api/endpoints';
import { Button, ErrorState } from '../ui/primitives';
import { shanghaiToday } from '../ui/time';
import { palette, radius, spacing } from '../ui/tokens';

function currentMonthShanghai(): string {
  return shanghaiToday().slice(0, 7);
}

function shiftMonth(month: string, delta: number): string {
  const [y, m] = month.split('-').map(Number);
  const d = new Date(Date.UTC(y, m - 1 + delta, 1));
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, '0')}`;
}

export function WorkloadDashboardPanel() {
  const [open, setOpen] = useState(false);
  const [month, setMonth] = useState(currentMonthShanghai);
  const [data, setData] = useState<WorkloadProjectionOut | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async (targetMonth: string, signal?: AbortSignal) => {
    setLoading(true);
    setError('');
    try {
      const out = await casesApi.dashboardWorkload(targetMonth, signal);
      if (!signal?.aborted) setData(out);
    } catch (cause: unknown) {
      if (!signal?.aborted) setError(describeError(cause));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    void load(month, controller.signal);
    return () => controller.abort();
  }, [open, month, load]);

  const maxCaseHours = Math.max(
    ...(data?.by_case.map((r) => Number(r.total_hours) || 0) ?? [0]),
    0.25,
  );
  const maxMonthHours = Math.max(
    ...(data?.by_month.map((r) => Number(r.total_hours) || 0) ?? [0]),
    0.25,
  );

  return (
    <section
      aria-label="工时负荷与期限月历"
      style={{
        marginTop: spacing.lg,
        border: `1px solid ${palette.border}`,
        borderRadius: radius.md,
        background: palette.surface,
        padding: `${spacing.sm}px ${spacing.md}px`,
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: spacing.sm }}>
        <div>
          <strong style={{ fontSize: 14 }}>工时分布与期限月历（只读）</strong>
          <span style={{ fontSize: 12, color: palette.textMuted, marginLeft: spacing.sm }}>
            按案件 / 按月工时统计与同日期限扎堆密度
          </span>
        </div>
        <Button variant="quiet" onClick={() => setOpen((v) => !v)}>
          {open ? '收起负荷月历' : '展开负荷月历'}
        </Button>
      </div>

      {open ? (
        <div style={{ marginTop: spacing.md, display: 'grid', gap: spacing.md }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: spacing.sm }}>
            <Button variant="quiet" onClick={() => setMonth((m) => shiftMonth(m, -1))}>← 上月</Button>
            <strong style={{ fontSize: 13 }}>{month}</strong>
            <Button variant="quiet" onClick={() => setMonth((m) => shiftMonth(m, 1))}>下月 →</Button>
            {loading ? <span style={{ fontSize: 12, color: palette.textMuted }}>刷新中…</span> : null}
          </div>

          {error ? <ErrorState message={error} onRetry={() => void load(month)} /> : null}

          {data ? (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: spacing.md }}>
              <div>
                <h3 style={{ margin: `0 0 ${spacing.xs}px`, fontSize: 13 }}>案件工时分布</h3>
                {data.by_case.length === 0 ? (
                  <p style={{ fontSize: 12, color: palette.textMuted }}>暂无已记录工时。</p>
                ) : (
                  <div style={{ display: 'grid', gap: 6 }}>
                    {data.by_case.slice(0, 8).map((row) => {
                      const pct = Math.max(6, Math.round(((Number(row.total_hours) || 0) / maxCaseHours) * 100));
                      return (
                        <div key={row.case_id} style={{ fontSize: 12 }}>
                          <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                            <Link to={`/cases/${row.case_id}`} style={{ color: palette.text }}>
                              {row.case_title || row.case_id}
                            </Link>
                            <span>{row.total_hours}h（{row.entry_count} 笔）</span>
                          </div>
                          <div style={{ height: 6, background: palette.background, borderRadius: 3, marginTop: 2 }}>
                            <div style={{ width: `${pct}%`, height: '100%', background: palette.accent, borderRadius: 3 }} />
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              <div>
                <h3 style={{ margin: `0 0 ${spacing.xs}px`, fontSize: 13 }}>按月工时汇总</h3>
                {data.by_month.length === 0 ? (
                  <p style={{ fontSize: 12, color: palette.textMuted }}>暂无按月工时汇总。</p>
                ) : (
                  <div style={{ display: 'grid', gap: 6 }}>
                    {data.by_month.map((row) => {
                      const pct = Math.max(6, Math.round(((Number(row.total_hours) || 0) / maxMonthHours) * 100));
                      return (
                        <div key={row.month} style={{ fontSize: 12 }}>
                          <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                            <span>{row.month}</span>
                            <span>{row.total_hours}h（{row.entry_count} 笔）</span>
                          </div>
                          <div style={{ height: 6, background: palette.background, borderRadius: 3, marginTop: 2 }}>
                            <div style={{ width: `${pct}%`, height: '100%', background: palette.accent, borderRadius: 3 }} />
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              <div>
                <h3 style={{ margin: `0 0 ${spacing.xs}px`, fontSize: 13 }}>{month} 期限密度日历</h3>
                {data.calendar_days.length === 0 ? (
                  <p style={{ fontSize: 12, color: palette.textMuted }}>本月暂无在办案件期限。</p>
                ) : (
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(150px, 1fr))', gap: 8 }}>
                    {data.calendar_days.map((day) => (
                      <div
                        key={day.date}
                        style={{
                          border: `1px solid ${day.crowded ? palette.danger : palette.border}`,
                          background: day.crowded ? palette.dangerSoft : palette.background,
                          borderRadius: radius.sm,
                          padding: spacing.xs,
                          fontSize: 12,
                        }}
                      >
                        <div style={{ display: 'flex', justifyContent: 'space-between', fontWeight: 600 }}>
                          <span>{day.date}</span>
                          <span>{day.crowded ? `扎堆 ${day.count} 项` : `${day.count} 项`}</span>
                        </div>
                        <ul style={{ margin: '4px 0 0', paddingLeft: 16 }}>
                          {day.items.map((item, idx) => (
                            <li key={`${item.case_id}-${idx}`}>
                              <Link to={`/cases/${item.case_id}`} style={{ color: palette.text }}>
                                {item.case_title}：{item.label}
                              </Link>
                            </li>
                          ))}
                        </ul>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
