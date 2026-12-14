import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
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

type BodyState = 'empty' | 'loading' | 'ready' | 'error';
type SourceState = 'idle' | 'loading' | 'ready' | 'error';

/**
 * Keep only the links that belong to the current analysis scope.  The API
 * treats a missing `analysis_id` as “all links of the case”, so a blank-paste
 * scan/update answers with foreign links that must never leak into this pane.
 */
function scopeLinks(data: ReviewWorkbenchOutput, analysisId: string): ReviewWorkbenchOutput {
  const links = data.links.filter((link) =>
    analysisId ? link.analysis_id === analysisId : link.analysis_id === null);
  return {
    ...data,
    links,
    pending_count: links.filter((link) => link.status === 'pending').length,
    confirmed_count: links.filter((link) => link.status === 'confirmed').length,
    rejected_count: links.filter((link) => link.status === 'rejected').length,
  };
}

/** Version and page must come from one locator, never a mix of hit and anchor. */
function sourceLocation(
  link: DocReviewLinkOut,
  hit: ReadSourceOutput | null,
): { versionId: string; page?: number } {
  if (hit) {
    const page = (hit.locator as { page?: unknown } | null)?.page;
    return {
      versionId: hit.file_version_id,
      page: typeof page === 'number' ? page : link.page_no ?? undefined,
    };
  }
  return { versionId: link.target_file_version_id ?? '', page: link.page_no ?? undefined };
}

type AnchorSpan = {
  link: DocReviewLinkOut;
  start: number;
  end: number;
  text: string;
  aligned: boolean;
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
  const [analysesLoaded, setAnalysesLoaded] = useState(false);
  const [selectedAnalysisId, setSelectedAnalysisId] = useState('');
  const [selectedVersionId, setSelectedVersionId] = useState('');
  const [docText, setDocText] = useState('');
  const [loadedText, setLoadedText] = useState('');
  const [bodyState, setBodyState] = useState<BodyState>('empty');
  const [workbench, setWorkbench] = useState<ReviewWorkbenchOutput | null>(null);
  const [selectedLinkId, setSelectedLinkId] = useState<string | null>(null);
  const [sourceHit, setSourceHit] = useState<ReadSourceOutput | null>(null);
  const [sourceState, setSourceState] = useState<SourceState>('idle');
  const [rightPane, setRightPane] = useState<'source' | 'coverage'>('source');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  // 每次切换分析/发起写操作都换一个令牌；旧回包令牌不符时不得改当前界面。
  const mutationSeq = useRef(0);

  const loadBase = useCallback(async (signal?: AbortSignal) => {
    setError('');
    try {
      const [overview, listPage] = await Promise.all([
        casesApi.overview(caseId, signal),
        analysisApi.list(caseId, 0, 50, signal),
      ]);
      if (signal?.aborted) return;
      setCaseTitle(overview.title);
      setArchived(Boolean(overview.archived_at));
      setAnalyses(listPage.items);
      setAnalysesLoaded(true);
      const first = listPage.items[0];
      if (first) {
        setSelectedAnalysisId((prev) => prev || first.analysis_id);
        setSelectedVersionId((prev) => prev || first.current_version_id);
      }
    } catch (cause) {
      if (!signal?.aborted) {
        setError(describeError(cause));
        setAnalysesLoaded(true);
      }
    }
  }, [caseId]);

  useEffect(() => {
    const controller = new AbortController();
    void loadBase(controller.signal);
    return () => controller.abort();
  }, [loadBase]);

  // 正文只属于当前分析版本：切换时先清空，旧回包一律丢弃。
  useEffect(() => {
    if (!selectedAnalysisId) {
      setBodyState('empty');
      return;
    }
    if (!selectedVersionId) {
      setDocText('');
      setLoadedText('');
      setBodyState('error');
      return;
    }
    let cancelled = false;
    const controller = new AbortController();
    setDocText('');
    setLoadedText('');
    setBodyState('loading');
    analysisApi.version(caseId, selectedAnalysisId, selectedVersionId, controller.signal)
      .then((ver) => {
        if (cancelled) return;
        if (ver.version_id && ver.version_id !== selectedVersionId) return;
        setDocText(ver.content);
        setLoadedText(ver.content);
        setBodyState('ready');
      })
      .catch(() => {
        if (cancelled) return;
        setDocText('');
        setLoadedText('');
        setBodyState('error');
      });
    return () => { cancelled = true; controller.abort(); };
  }, [caseId, selectedAnalysisId, selectedVersionId]);

  // 链接与正文共用同一个确切版本：已选分析但版本未就绪时不发链接请求，
  // 否则省略 analysis_version_id 会让服务端隐式切到最新版本。
  // 自由粘贴没有作用域，绝不发案件级 GET——只接受该次扫描返回的结果。
  useEffect(() => {
    if (!analysesLoaded) return;
    let cancelled = false;
    setWorkbench(null);
    setSelectedLinkId(null);
    if (!selectedAnalysisId || !selectedVersionId) return;
    const controller = new AbortController();
    reviewWorkbenchApi.links(caseId, selectedAnalysisId, controller.signal, selectedVersionId)
      .then((data) => {
        if (cancelled) return;
        // 回包若带版本标识，必须与请求版本一致，否则视为过期结果丢弃。
        const returned = (data as { analysis_version_id?: string | null }).analysis_version_id;
        if (returned && returned !== selectedVersionId) return;
        setWorkbench(scopeLinks(data, selectedAnalysisId));
      })
      .catch(() => { if (!cancelled) setWorkbench(null); });
    return () => { cancelled = true; controller.abort(); };
  }, [caseId, analysesLoaded, selectedAnalysisId, selectedVersionId]);

  const links = workbench?.links;
  const activeLink = links?.find((l) => l.id === selectedLinkId) ?? links?.[0] ?? null;

  // 锚点偏移是码点，不是 UTF-16 下标；按码点切片后再核对文本，错位即不可核对。
  const codePoints = useMemo(() => Array.from(docText), [docText]);
  const anchorSpans = useMemo<AnchorSpan[]>(() => {
    const ordered = [...(links ?? [])].sort((a, b) => a.char_start - b.char_start);
    const spans: AnchorSpan[] = [];
    let cursor = 0;
    for (const link of ordered) {
      const start = link.char_start;
      const end = link.char_end;
      const inRange = Number.isInteger(start) && Number.isInteger(end)
        && start >= 0 && end > start && end <= codePoints.length;
      const text = inRange ? codePoints.slice(start, end).join('') : '';
      const aligned = inRange && start >= cursor && text === link.anchor_text;
      if (aligned) cursor = end;
      spans.push({ link, start, end, text, aligned });
    }
    return spans;
  }, [links, codePoints]);
  const invalidAnchors = anchorSpans.filter((span) => !span.aligned).length;
  const activeSpan = anchorSpans.find((span) => span.link.id === activeLink?.id) ?? null;

  // 原文片段必须属于当前锚点的 source_ref，否则视同尚未返回。
  const hit = sourceHit
    && (!activeLink?.source_ref || !sourceHit.source_ref || sourceHit.source_ref === activeLink.source_ref)
    ? sourceHit
    : null;
  const location = activeLink ? sourceLocation(activeLink, hit) : null;
  const sourceNeeded = Boolean(activeLink?.source_ref);
  const sourceReady = !sourceNeeded || Boolean(hit);
  // 需要原文时，预览只认已返回的 sourceHit；加载中不拿锚点旧位置充数。
  const previewLocation = sourceNeeded ? (hit ? location : null) : location;
  const canReview = !archived && !busy && Boolean(activeLink)
    && Boolean(activeSpan?.aligned) && sourceReady;

  // 选中的锚点变了就立即撤下上一段原文，旧回包不得贴到新锚点下。
  useEffect(() => {
    setSourceHit(null);
    if (!activeLink?.source_ref) {
      setSourceState('idle');
      return;
    }
    let cancelled = false;
    const controller = new AbortController();
    const sourceRef = activeLink.source_ref;
    setSourceState('loading');
    searchApi.readSource(caseId, sourceRef, 160, controller.signal)
      .then((next) => {
        if (cancelled) return;
        if (next.source_ref && next.source_ref !== sourceRef) {
          setSourceHit(null);
          setSourceState('error');
          return;
        }
        setSourceHit(next);
        setSourceState('ready');
      })
      .catch(() => {
        if (cancelled) return;
        setSourceHit(null);
        setSourceState('error');
      });
    return () => { cancelled = true; controller.abort(); };
  }, [caseId, activeLink?.id, activeLink?.source_ref]);

  function selectAnalysis(id: string) {
    if (id === selectedAnalysisId) return;
    mutationSeq.current += 1;
    setBusy(false);
    setError('');
    setSelectedAnalysisId(id);
    const found = analyses.find((a) => a.analysis_id === id);
    setSelectedVersionId(found?.current_version_id ?? '');
    setDocText('');
    setLoadedText('');
    setBodyState(id ? 'loading' : 'empty');
    setWorkbench(null);
    setSelectedLinkId(null);
    setSourceHit(null);
    setSourceState('idle');
  }

  function selectLink(link: DocReviewLinkOut) {
    setRightPane('source');
    // 同一锚点重复点击不清空已取回的原文；换锚点才立即撤出。
    if (link.id === activeLink?.id) return;
    setSelectedLinkId(link.id);
    setSourceHit(null);
    setSourceState(link.source_ref ? 'loading' : 'idle');
  }

  function editDocument(next: string) {
    setDocText(next);
    // 自由粘贴换文后，旧锚点指向的已不是这段文字，必须同步撤出；
    // 粘贴正文可改，若有扫描在途则作废其余包并恢复按钮状态。
    if (!selectedAnalysisId) {
      mutationSeq.current += 1;
      setBusy(false);
      setWorkbench(null);
      setSelectedLinkId(null);
      setSourceHit(null);
      setSourceState('idle');
    }
  }

  async function scanDocument() {
    if (archived || busy || composing.current) return;
    if (!docText.trim()) return;
    // 已保存分析的正文只用于核对：未加载完或被改动过，不得以同一 analysis_id 扫描。
    if (selectedAnalysisId && (bodyState !== 'ready' || docText !== loadedText)) return;
    const token = ++mutationSeq.current;
    setBusy(true);
    setError('');
    try {
      // 已保存正文只钉版本：传 analysis_id + analysis_version_id，不传正文；
      // 临时草稿仍按文本扫描（analysis_id 为 null，客户端只收 analysis_id=null 的锚点）。
      const next = selectedAnalysisId
        ? await reviewWorkbenchApi.scan(caseId, {
            analysis_id: selectedAnalysisId,
            analysis_version_id: selectedVersionId,
          })
        : await reviewWorkbenchApi.scan(caseId, {
            analysis_id: null,
            document_text: docText,
          });
      if (mutationSeq.current !== token) return;
      const scoped = scopeLinks(next, selectedAnalysisId);
      setWorkbench(scoped);
      setSelectedLinkId(scoped.links[0]?.id ?? null);
    } catch (cause) {
      if (mutationSeq.current !== token) return;
      setError(describeError(cause));
    } finally {
      if (mutationSeq.current === token) setBusy(false);
    }
  }

  async function updateStatus(link: DocReviewLinkOut, status: DocReviewLinkOut['status']) {
    if (archived || busy) return;
    const token = ++mutationSeq.current;
    setBusy(true);
    setError('');
    try {
      const next = await reviewWorkbenchApi.update(caseId, link.id, {
        expected_revision: link.revision,
        status,
      });
      if (mutationSeq.current !== token) return;
      setWorkbench(scopeLinks(next, selectedAnalysisId));
    } catch (cause) {
      if (mutationSeq.current !== token) return;
      setError(describeError(cause));
    } finally {
      if (mutationSeq.current === token) setBusy(false);
    }
  }

  function renderHighlightedDocument() {
    if (!docText) {
      if (selectedAnalysisId && bodyState === 'loading') {
        return <p className="muted" role="status">正在加载分析正文…</p>;
      }
      if (selectedAnalysisId && bodyState === 'error') {
        return <p className="progress-error">分析正文未能加载，请改用自由粘贴文书。</p>;
      }
      return <p className="muted">选择上方分析文书或粘贴文本进行核对。</p>;
    }
    const nodes: React.ReactNode[] = [];
    let cursor = 0;
    for (const span of anchorSpans) {
      if (!span.aligned) continue;
      if (span.start > cursor) {
        nodes.push(<span key={`t-${cursor}`}>{codePoints.slice(cursor, span.start).join('')}</span>);
      }
      nodes.push(
        <button
          key={span.link.id}
          type="button"
          className={`review-anchor kind-${span.link.anchor_kind} status-${span.link.status}`}
          aria-pressed={activeLink?.id === span.link.id}
          onClick={() => selectLink(span.link)}
        >
          {span.text}
        </button>,
      );
      cursor = span.end;
    }
    if (cursor < codePoints.length) {
      nodes.push(<span key={`t-${cursor}`}>{codePoints.slice(cursor).join('')}</span>);
    }
    return <div className="review-document-body">{nodes}</div>;
  }

  const canScan = !archived && !busy && Boolean(docText.trim())
    && (!selectedAnalysisId || (bodyState === 'ready' && docText === loadedText));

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
                  onChange={(event) => selectAnalysis(event.target.value)}
                >
                  <option value="">自由粘贴文书</option>
                  {analyses.map((a) => (
                    <option key={a.analysis_id} value={a.analysis_id}>{a.title}</option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                disabled={!canScan}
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
              readOnly={Boolean(selectedAnalysisId)}
              onCompositionStart={() => { composing.current = true; }}
              onCompositionEnd={() => { composing.current = false; }}
              onChange={(event) => editDocument(event.target.value)}
              placeholder="在此输入或选择分析文书正文…"
            />
            {selectedAnalysisId && bodyState === 'ready' ? (
              <p className="muted">正文来自已保存的分析版本，仅供核对；如需修改请另存分析或改用自由粘贴。</p>
            ) : null}
            {invalidAnchors > 0 && docText ? (
              <p className="progress-error">锚点与正文不一致，已禁止核对（{invalidAnchors} 处）</p>
            ) : null}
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
                    disabled={!canReview}
                    onClick={() => void updateStatus(activeLink, 'confirmed')}
                  >
                    确认一致
                  </button>
                  <button
                    type="button"
                    disabled={!canReview}
                    onClick={() => void updateStatus(activeLink, 'rejected')}
                  >
                    标记存疑/驳回
                  </button>
                </div>
                {activeSpan && !activeSpan.aligned ? (
                  <p className="progress-error">锚点与当前正文不一致，已禁止核对。</p>
                ) : null}
                {sourceNeeded && sourceState === 'loading' ? (
                  <p className="muted" role="status">正在读取原文…</p>
                ) : null}
                {sourceNeeded && sourceState === 'error' ? (
                  <p className="progress-error">原文未能读取，暂不能确认。</p>
                ) : null}
                {hit ? (
                  <blockquote className="source-snippet" style={{ marginTop: '8px' }}>
                    {hit.context_before ?? ''}{hit.text}{hit.context_after}
                  </blockquote>
                ) : null}
                {previewLocation?.versionId ? (
                  <SourcePreview
                    key={`${activeLink.id}-${previewLocation.versionId}-${previewLocation.page ?? 0}`}
                    caseId={caseId}
                    versionId={previewLocation.versionId}
                    name={hit?.display_name ?? activeLink.target_material_title ?? '出处原件'}
                    page={previewLocation.page}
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
