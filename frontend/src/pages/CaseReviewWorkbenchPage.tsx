import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router';
import { describeError } from '../api/client';
import {
  analysisApi,
  casesApi,
  reviewWorkbenchApi,
  searchApi,
} from '../api/endpoints';
import type {
  AnalysisSummary,
  DocReviewLinkOut,
  ReadSourceOutput,
  ReviewWorkbenchOutput,
} from '../api/endpoints';
import { AnalysisCoveragePanel } from '../components/AnalysisCoveragePanel';
import { AppBrand, ThemeSwitcher } from '../components/BrandMark';
import { CaseNavBar } from '../components/CaseNavBar';
import { SourcePreview } from '../components/SourcePreview';

const KIND_LABELS: Record<DocReviewLinkOut['anchor_kind'], string> = {
  number: '数字/金额',
  date: '日期',
  entity: '主体',
  identifier: '证照/案号',
  legal_relation: '法律关系/归纳',
};

const STATUS_LABELS: Record<DocReviewLinkOut['status'], string> = {
  pending: '待核对',
  confirmed: '已确认',
  rejected: '已驳回',
};

export default function CaseReviewWorkbenchPage() {
  const { caseId = '' } = useParams();
  return <CaseReviewWorkbench key={caseId} caseId={caseId} />;
}

function CaseReviewWorkbench({ caseId }: { caseId: string }) {
  const composing = useRef(false);
  const [caseTitle, setCaseTitle] = useState('');
  const [archived, setArchived] = useState(false);
  const [analyses, setAnalyses] = useState<AnalysisSummary[]>([]);
  const [selectedAnalysisId, setSelectedAnalysisId] = useState('');
  const [selectedVersionId, setSelectedVersionId] = useState('');
  const [docText, setDocText] = useState('');
  const [workbench, setWorkbench] = useState<ReviewWorkbenchOutput | null>(null);
  const [selectedLinkId, setSelectedLinkId] = useState<string | null>(null);
  const [sourceHit, setSourceHit] = useState<ReadSourceOutput | null>(null);
  const [rightPane, setRightPane] = useState<'source' | 'coverage'>('source');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const loadBase = useCallback(async (signal?: AbortSignal) => {
    setError('');
    try {
      const [overview, listPage, linksData] = await Promise.all([
        casesApi.overview(caseId, signal),
        analysisApi.list(caseId, 0, 50, signal),
        reviewWorkbenchApi.links(caseId, undefined, signal),
      ]);
      if (signal?.aborted) return;
      setCaseTitle(overview.title);
      setArchived(Boolean(overview.archived_at));
      setAnalyses(listPage.items);
      setWorkbench(linksData);
      if (listPage.items.length > 0 && !selectedAnalysisId) {
        const first = listPage.items[0];
        setSelectedAnalysisId(first.analysis_id);
        setSelectedVersionId(first.current_version_id);
      }
    } catch (cause) {
      if (!signal?.aborted) setError(describeError(cause));
    }
  }, [caseId, selectedAnalysisId]);

  useEffect(() => {
    const controller = new AbortController();
    void loadBase(controller.signal);
    return () => controller.abort();
  }, [loadBase]);

  useEffect(() => {
    if (!selectedAnalysisId || !selectedVersionId) return;
    const controller = new AbortController();
    analysisApi.version(caseId, selectedAnalysisId, selectedVersionId, controller.signal)
      .then((ver) => { if (!controller.signal.aborted) setDocText(ver.content); })
      .catch(() => { /* 允许无版本时手动粘贴待核对正文 */ });
    reviewWorkbenchApi.links(caseId, selectedAnalysisId, controller.signal)
      .then((data) => { if (!controller.signal.aborted) setWorkbench(data); })
      .catch(() => { /* ignore */ });
    return () => controller.abort();
  }, [caseId, selectedAnalysisId, selectedVersionId]);

  const activeLink = workbench?.links.find((l) => l.id === selectedLinkId) ?? workbench?.links[0] ?? null;

  useEffect(() => {
    if (!activeLink?.source_ref) {
      setSourceHit(null);
      return;
    }
    const controller = new AbortController();
    searchApi.readSource(caseId, activeLink.source_ref, 160, controller.signal)
      .then((hit) => { if (!controller.signal.aborted) setSourceHit(hit); })
      .catch(() => { if (!controller.signal.aborted) setSourceHit(null); });
    return () => controller.abort();
  }, [caseId, activeLink?.id, activeLink?.source_ref]);

  async function scanDocument() {
    if (archived || busy || composing.current || !docText.trim()) return;
    setBusy(true);
    setError('');
    try {
      const next = await reviewWorkbenchApi.scan(caseId, {
        analysis_id: selectedAnalysisId || null,
        document_text: docText,
      });
      setWorkbench(next);
      setSelectedLinkId(next.links[0]?.id ?? null);
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  async function updateStatus(link: DocReviewLinkOut, status: DocReviewLinkOut['status']) {
    if (archived || busy) return;
    setBusy(true);
    setError('');
    try {
      const next = await reviewWorkbenchApi.update(caseId, link.id, {
        expected_revision: link.revision,
        status,
      });
      setWorkbench(next);
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  function renderHighlightedDocument() {
    const links = [...(workbench?.links ?? [])].sort((a, b) => a.char_start - b.char_start);
    if (!docText) return <p className="muted">选择上方分析文书或粘贴文本进行核对。</p>;
    const nodes: React.ReactNode[] = [];
    let cursor = 0;
    for (const link of links) {
      if (link.char_start < cursor || link.char_end > docText.length) continue;
      if (link.char_start > cursor) {
        nodes.push(<span key={`t-${cursor}`}>{docText.slice(cursor, link.char_start)}</span>);
      }
      nodes.push(
        <button
          key={link.id}
          type="button"
          className={`review-anchor kind-${link.anchor_kind} status-${link.status}`}
          aria-pressed={activeLink?.id === link.id}
          onClick={() => {
            setSelectedLinkId(link.id);
            setRightPane('source');
          }}
        >
          {docText.slice(link.char_start, link.char_end)}
        </button>,
      );
      cursor = link.char_end;
    }
    if (cursor < docText.length) {
      nodes.push(<span key={`t-${cursor}`}>{docText.slice(cursor)}</span>);
    }
    return <div className="review-document-body">{nodes}</div>;
  }

  return (
    <div className="review-workbench-page">
      <header className="app-bar"><div className="app-bar-inner">
        <AppBrand />
        <span className="app-section">核对台</span>
        <Link to="/">← 案件工作表</Link>
        <ThemeSwitcher />
      </div></header>
      <CaseNavBar caseId={caseId} active="review-workbench" />
      <main className="review-workbench-main" style={{ padding: '16px 24px' }}>
        <div className="page-heading">
          <div>
            <h1>{caseTitle || '左右分屏文件核对台'}</h1>
            <p className="muted">
              待核对 {workbench?.pending_count ?? 0} ·
              已确认 {workbench?.confirmed_count ?? 0} ·
              已驳回 {workbench?.rejected_count ?? 0}
            </p>
          </div>
          <div className="progress-view-switch" role="group" aria-label="右屏视图切换">
            <button
              type="button"
              aria-pressed={rightPane === 'source'}
              onClick={() => setRightPane('source')}
            >
              原文对照
            </button>
            <button
              type="button"
              aria-pressed={rightPane === 'coverage'}
              disabled={!selectedAnalysisId || !selectedVersionId}
              onClick={() => setRightPane('coverage')}
            >
              阅卷覆盖度底稿
            </button>
          </div>
        </div>
        {error ? <p role="alert" className="progress-error">错误：{error}</p> : null}

        <div
          className="review-split-grid"
          style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '16px', marginTop: '12px' }}
        >
          <section className="review-left-pane" aria-label="左屏待核对文书">
            <div className="work-actions">
              <label htmlFor="review-analysis-select">分析文书
                <select
                  id="review-analysis-select"
                  value={selectedAnalysisId}
                  onChange={(event) => {
                    const id = event.target.value;
                    setSelectedAnalysisId(id);
                    const found = analyses.find((a) => a.analysis_id === id);
                    setSelectedVersionId(found?.current_version_id ?? '');
                  }}
                >
                  <option value="">自由粘贴文书</option>
                  {analyses.map((a) => (
                    <option key={a.analysis_id} value={a.analysis_id}>{a.title}</option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                disabled={archived || busy || !docText.trim()}
                onClick={() => void scanDocument()}
              >
                确定性扫描锚点
              </button>
            </div>
            <label htmlFor="review-doc-editor" className="sr-only">待核对文书正文</label>
            <textarea
              id="review-doc-editor"
              rows={6}
              style={{ width: '100%', marginTop: '8px' }}
              value={docText}
              disabled={archived}
              onCompositionStart={() => { composing.current = true; }}
              onCompositionEnd={() => { composing.current = false; }}
              onChange={(event) => setDocText(event.target.value)}
              placeholder="在此输入或选择分析文书正文…"
            />
            {renderHighlightedDocument()}
          </section>

          <section className="review-right-pane" aria-label="右屏原文对照与覆盖度">
            {rightPane === 'coverage' && selectedAnalysisId && selectedVersionId ? (
              <AnalysisCoveragePanel
                caseId={caseId}
                analysisId={selectedAnalysisId}
                versionId={selectedVersionId}
              />
            ) : activeLink ? (
              <div className="review-source-detail">
                <h2>
                  [{KIND_LABELS[activeLink.anchor_kind]}] {activeLink.anchor_text}
                </h2>
                <p className="muted">
                  状态：{STATUS_LABELS[activeLink.status]} · 来源：{activeLink.origin}
                  {activeLink.target_material_title ? ` · 材料：${activeLink.target_material_title}` : ''}
                  {activeLink.page_no ? ` · 第 ${activeLink.page_no} 页` : ''}
                </p>
                {activeLink.note ? <p>{activeLink.note}</p> : null}
                <div className="work-actions">
                  <button
                    type="button"
                    disabled={archived || busy}
                    onClick={() => void updateStatus(activeLink, 'confirmed')}
                  >
                    确认一致
                  </button>
                  <button
                    type="button"
                    disabled={archived || busy}
                    onClick={() => void updateStatus(activeLink, 'rejected')}
                  >
                    标记存疑/驳回
                  </button>
                </div>
                {sourceHit ? (
                  <blockquote className="source-snippet" style={{ marginTop: '8px' }}>
                    {sourceHit.context_before ?? ''}{sourceHit.text}{sourceHit.context_after}
                  </blockquote>
                ) : null}
                {(sourceHit?.file_version_id || activeLink.target_file_version_id) ? (
                  <SourcePreview
                    key={`${activeLink.id}-${activeLink.page_no ?? 0}`}
                    caseId={caseId}
                    versionId={(sourceHit?.file_version_id || activeLink.target_file_version_id)!}
                    name={sourceHit?.display_name ?? activeLink.target_material_title ?? '出处原件'}
                    page={activeLink.page_no ?? ((sourceHit?.locator as { page?: number })?.page)}
                    bbox={activeLink.bbox}
                    defaultOpen={false}
                  />
                ) : null}
              </div>
            ) : (
              <p className="muted">点击左侧任意高亮锚点以在右侧对照原文。</p>
            )}
          </section>
        </div>
      </main>
    </div>
  );
}
