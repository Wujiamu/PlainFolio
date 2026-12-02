/**
 * 统一 Agent 待复核收件箱（Wave 2 / TP-2.1B）：
 * 紧凑列表 + 域筛选 + 右侧原文对照预览（遵循 D4 红线，不做大卡片看板墙）。
 * 确认/退回严格复用各域已有人工写接口与 CAS 校验。
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router';
import { describeError } from '../api/client';
import {
  analysisApi,
  annotationsApi,
  casesApi,
  claimsApi,
  evidenceApi,
  graphApi,
  progressApi,
} from '../api/endpoints';
import type {
  CaseOverview,
  ReviewInboxDomain,
  ReviewInboxItem,
  ReviewInboxOutput,
} from '../api/endpoints';
import { AppBrand, ThemeSwitcher } from '../components/BrandMark';
import { CaseNavBar } from '../components/CaseNavBar';
import { SourcePreview } from '../components/SourcePreview';
import { isModuleEnabled, useEnabledModules } from '../modules';
import { Button, EmptyState, ErrorState, LoadingState, StatusText } from '../ui/primitives';
import { formatTimestamp } from '../ui/time';
import { palette, radius, spacing } from '../ui/tokens';

const DOMAIN_META: { key: ReviewInboxDomain; label: string; module: 'notes' | 'progress' | 'graph' | 'evidence' | 'claims' }[] = [
  { key: 'annotations', label: '文件标注', module: 'notes' },
  { key: 'analyses', label: '分析版本', module: 'notes' },
  { key: 'progress', label: '办案进度', module: 'progress' },
  { key: 'graph', label: '关系图', module: 'graph' },
  { key: 'evidence', label: '证据目录', module: 'evidence' },
  { key: 'claims', label: '诉请金额', module: 'claims' },
];

export default function CaseReviewInboxPage() {
  const { caseId = '' } = useParams();
  const enabledModules = useEnabledModules();
  const [overview, setOverview] = useState<CaseOverview | null>(null);
  const [data, setData] = useState<ReviewInboxOutput | null>(null);
  const [domain, setDomain] = useState<ReviewInboxDomain | undefined>(undefined);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [actionMessage, setActionMessage] = useState<string | null>(null);

  const archived = Boolean(overview?.archived_at);

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const [ov, inbox] = await Promise.all([
        casesApi.overview(caseId, signal),
        casesApi.reviewInbox(caseId, { domain, offset: 0, limit: 100 }, signal),
      ]);
      if (signal?.aborted) return;
      setOverview(ov);
      setData(inbox);
      setSelectedId((prev) => (
        prev && inbox.items.some((item) => item.item_id === prev)
          ? prev
          : (inbox.items[0]?.item_id ?? null)
      ));
    } catch (cause: unknown) {
      if (!signal?.aborted) setError(describeError(cause));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [caseId, domain]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const selected = useMemo(
    () => data?.items.find((item) => item.item_id === selectedId) ?? null,
    [data, selectedId],
  );

  const visibleDomains = useMemo(
    () => DOMAIN_META.filter((d) => isModuleEnabled(enabledModules, d.module)),
    [enabledModules],
  );

  async function handleAction(item: ReviewInboxItem, mode: 'accept' | 'reject') {
    if (archived) return;
    setBusyId(item.item_id);
    setError(null);
    setActionMessage(null);
    try {
      if (item.domain === 'annotations') {
        const rev = item.expected_revision ?? 0;
        await annotationsApi.review(
          {
            annotation_id: item.item_id,
            display_name: item.title,
            case_id: caseId,
            file_version_id: item.file_version_id ?? '',
            page: item.page ?? null,
            author: 'agent',
            kind: 'interpretation',
            body: item.excerpt ?? item.summary,
            reviewed_text: null,
            bbox: null,
            revision: rev,
            created_at: item.created_at,
          },
          item.excerpt ?? item.summary,
        );
      } else if (item.domain === 'analyses') {
        await analysisApi.review(
          caseId,
          item.parent_id ?? '',
          item.item_id,
          item.expected_revision ?? 0,
          mode === 'accept' ? 'approved' : 'rejected',
        );
      } else if (item.domain === 'progress') {
        if (mode === 'accept') await progressApi.acceptChange(caseId, item.item_id);
        else await progressApi.revertChange(caseId, item.item_id);
      } else if (item.domain === 'graph') {
        if (mode === 'accept') await graphApi.acceptChange(caseId, item.item_id);
        else await graphApi.revertChange(caseId, item.item_id);
      } else if (item.domain === 'evidence') {
        if (mode === 'accept') await evidenceApi.acceptChange(caseId, item.item_id);
        else await evidenceApi.revertChange(caseId, item.item_id);
      } else if (item.domain === 'claims') {
        if (mode === 'accept') await claimsApi.acceptChange(caseId, item.item_id);
        else await claimsApi.revertChange(caseId, item.item_id);
      }
      setActionMessage(`已${mode === 'accept' ? '确认' : '退回/撤回'}：${item.title}`);
      await load();
    } catch (cause: unknown) {
      setError(describeError(cause));
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="shell">
      <header className="app-bar">
        <div className="app-bar-inner">
          <AppBrand />
          <span className="app-section">
            统一待复核收件箱{overview ? ` · ${overview.title}` : ''}
          </span>
          <Link to="/">← 案件工作表</Link>
          <ThemeSwitcher />
        </div>
      </header>
      <CaseNavBar caseId={caseId} active="inbox" />

      <div style={{ padding: `${spacing.md}px ${spacing.lg}px` }}>
        {archived ? (
          <p role="status" style={{
            padding: `${spacing.sm}px ${spacing.md}px`,
            borderRadius: radius.sm,
            border: `1px solid ${palette.border}`,
            background: palette.surface,
            fontSize: 13,
          }}>
            案件已归档（{overview?.archived_at?.slice(0, 10)}），待复核项仅可查阅，不可写入确认。
          </p>
        ) : null}

        <div style={{ display: 'flex', gap: spacing.xs, flexWrap: 'wrap', alignItems: 'center', marginBottom: spacing.md }}>
          <Button
            variant={domain === undefined ? 'primary' : 'quiet'}
            onClick={() => setDomain(undefined)}
          >
            全部（{data?.total ?? 0}）
          </Button>
          {visibleDomains.map((d) => (
            <Button
              key={d.key}
              variant={domain === d.key ? 'primary' : 'quiet'}
              onClick={() => setDomain(d.key)}
            >
              {d.label}（{data?.counts_by_domain[d.key] ?? 0}）
            </Button>
          ))}
        </div>

        {error ? <ErrorState message={error} onRetry={() => void load()} /> : null}
        {actionMessage ? (
          <p role="status" style={{ marginBottom: spacing.sm }}>
            <StatusText tone="ok">{actionMessage}</StatusText>
          </p>
        ) : null}

        <div style={{ display: 'grid', gridTemplateColumns: 'minmax(320px, 1fr) minmax(320px, 1fr)', gap: spacing.lg }}>
          <section aria-label="待复核紧凑列表" style={{
            border: `1px solid ${palette.border}`,
            borderRadius: radius.md,
            background: palette.surface,
            overflow: 'hidden',
          }}>
            {loading && !data ? (
              <LoadingState label="正在汇总各域待复核条目…" />
            ) : !data || data.items.length === 0 ? (
              <EmptyState title="暂无待复核项" detail="所有 Agent 提案与标注均已处理。" />
            ) : (
              <ul style={{ listStyle: 'none', margin: 0, padding: 0 }}>
                {data.items.map((item) => {
                  const isActive = item.item_id === selectedId;
                  return (
                    <li
                      key={`${item.domain}-${item.item_id}`}
                      style={{
                        borderBottom: `1px solid ${palette.border}`,
                        background: isActive ? palette.accentSoft : 'transparent',
                        padding: `${spacing.sm}px ${spacing.md}px`,
                        display: 'flex',
                        justifyContent: 'space-between',
                        gap: spacing.sm,
                        alignItems: 'center',
                      }}
                    >
                      <button
                        type="button"
                        onClick={() => setSelectedId(item.item_id)}
                        style={{
                          flex: 1,
                          textAlign: 'left',
                          border: 0,
                          background: 'transparent',
                          color: palette.text,
                          cursor: 'pointer',
                          padding: 0,
                          font: 'inherit',
                        }}
                      >
                        <div style={{ fontWeight: 600, fontSize: 13 }}>{item.title}</div>
                        <div style={{ fontSize: 12, color: palette.textMuted, marginTop: 2 }}>
                          {item.summary}
                        </div>
                        <div style={{ fontSize: 11, color: palette.textMuted, marginTop: 2 }}>
                          {formatTimestamp(item.created_at)}
                        </div>
                      </button>
                      <div style={{ display: 'flex', gap: spacing.xs, flexShrink: 0 }}>
                        <Button
                          variant="primary"
                          disabled={archived || busyId === item.item_id}
                          onClick={() => void handleAction(item, 'accept')}
                        >
                          确认
                        </Button>
                        {item.domain !== 'annotations' ? (
                          <Button
                            variant="quiet"
                            disabled={archived || busyId === item.item_id}
                            onClick={() => void handleAction(item, 'reject')}
                          >
                            {item.domain === 'analyses' ? '退回' : '撤回'}
                          </Button>
                        ) : null}
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>

          <aside aria-label="原文对照预览" style={{
            border: `1px solid ${palette.border}`,
            borderRadius: radius.md,
            background: palette.surface,
            padding: spacing.md,
          }}>
            {!selected ? (
              <EmptyState title="选择一条待复核项" detail="右侧将展示原文摘要、出处预览与原域跳转入口。" />
            ) : (
              <div>
                <h2 style={{ fontSize: 15, margin: `0 0 ${spacing.xs}px` }}>{selected.title}</h2>
                <p style={{ fontSize: 12, color: palette.textMuted, margin: `0 0 ${spacing.sm}px` }}>
                  域：{DOMAIN_META.find((d) => d.key === selected.domain)?.label ?? selected.domain}
                  {' · '}提交方：{selected.actor}
                  {' · '}{formatTimestamp(selected.created_at)}
                </p>
                <div style={{
                  padding: spacing.sm,
                  borderRadius: radius.sm,
                  border: `1px solid ${palette.border}`,
                  background: palette.background,
                  whiteSpace: 'pre-wrap',
                  fontSize: 13,
                  lineHeight: 1.6,
                  marginBottom: spacing.md,
                }}>
                  {selected.excerpt ?? selected.summary}
                </div>
                <div style={{ display: 'flex', gap: spacing.sm, flexWrap: 'wrap', alignItems: 'center' }}>
                  {selected.file_version_id ? (
                    <SourcePreview
                      caseId={caseId}
                      versionId={selected.file_version_id}
                      name={selected.file_name ?? '原文'}
                      page={selected.page ?? undefined}
                      raster={selected.raster}
                      segmentId={selected.source_ref ?? undefined}
                      annotationId={selected.domain === 'annotations' ? selected.item_id : undefined}
                      archived={archived}
                      excerpt={selected.excerpt ?? undefined}
                    />
                  ) : null}
                  <Link to={selected.target_url} style={{ fontSize: 13, color: palette.accent }}>
                    前往所属页签处理 →
                  </Link>
                </div>
              </div>
            )}
          </aside>
        </div>
      </div>
    </div>
  );
}
