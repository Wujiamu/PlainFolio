/**
 * 真实案件「证据目录」页签：与关系图共用同一份工作区快照（编号唯一来源），
 * 单独列出分组、条目、绑定与待确认复核；导入与 CSV 导出都走真实接口。
 */
import { useCallback, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router';
import { describeError } from '../api/client';
import { AppBrand, ThemeSwitcher } from '../components/BrandMark';
import { CaseNavBar } from '../components/CaseNavBar';
import { SourcePreview } from '../components/SourcePreview';
import { evidenceApi, searchApi } from '../api/endpoints';
import { EvidenceCatalogPanel } from './EvidenceCatalogPanel';
import { EvidenceFactMatrixView, segmentRefId } from './EvidenceFactMatrixView';
import { EvidenceImportPanel } from './EvidenceImportPanel';
import { createHttpGraphSource } from './httpExecutor';
import { useGraphWorkspace } from './useGraphWorkspace';
import './graph.css';

interface PreviewTarget {
  versionId: string;
  name: string;
  page?: number;
  segmentId?: string;
  nonce: number;
}

export default function CaseEvidencePage() {
  const { caseId = '' } = useParams();
  return <CaseEvidence key={caseId} caseId={caseId} />;
}

function CaseEvidence({ caseId }: { caseId: string }) {
  const [view, setView] = useState<'catalog' | 'matrix'>('catalog');
  const [preview, setPreview] = useState<PreviewTarget | null>(null);
  const source = useMemo(() => createHttpGraphSource(caseId), [caseId]);
  const workspace = useGraphWorkspace({ caseId, source });
  const { snapshot: ws } = workspace;
  const runAgent = useMemo(() => async () => ({
    ok: false as const, code: 'read_only' as const,
    message: '网页入口不以 Agent 身份写入。',
  }), []);

  /** 矩阵单元格出处：seg:<uuid> 与裸 UUID 才按同案片段解析并打开 SourcePreview；自由文字无动作。 */
  const openSourceRef = useCallback(async (sourceRef: string) => {
    const segmentId = segmentRefId(sourceRef);
    if (!segmentId) return;
    try {
      const hit = await searchApi.readSource(caseId, segmentId, 120);
      const page = (hit.locator as { page?: number }).page;
      setPreview((current: PreviewTarget | null) => ({
        versionId: hit.file_version_id,
        name: hit.display_name || '出处材料',
        page: typeof page === 'number' ? page : undefined,
        segmentId,
        nonce: (current?.nonce ?? 0) + 1,
      }));
    } catch (cause) {
      workspace.setError(describeError(cause) || '出处定位失败，可稍后重试。');
    }
  }, [caseId, workspace]);

  if (!ws) {
    if (workspace.loadError) {
      return (
        <p role="alert" className="graph-error" style={{ margin: 24 }}>
          错误：{workspace.loadError}
          <button type="button" onClick={() => void workspace.reload()}>重试</button>
        </p>
      );
    }
    return <p className="progress-loading" style={{ margin: 24 }}>加载中…</p>;
  }

  return (
    <div className="graph-prototype">
      <header className="app-bar"><div className="app-bar-inner">
        <AppBrand />
        <span className="app-section">证据目录</span>
        <Link to="/">← 案件工作表</Link>
        <ThemeSwitcher />
      </div></header>
      <CaseNavBar caseId={caseId} active="evidence" />
      <main className="graph-main">
        <div className="page-heading graph-heading">
          <div>
            <h1>{ws.case_title}</h1>
            <p className="muted graph-subtitle">
              证据编号唯一来源：分组与条目调序后，关系图出处立即按「证据{'{组}'}-{'{序}'}」更新。
            </p>
          </div>
          <div className="progress-view-switch" role="group" aria-label="证据工作台视图">
            <button
              type="button"
              aria-pressed={view === 'catalog'}
              onClick={() => setView('catalog')}
            >
              证据目录
            </button>
            <button
              type="button"
              aria-pressed={view === 'matrix'}
              onClick={() => setView('matrix')}
            >
              待证事实覆盖矩阵
            </button>
          </div>
        </div>
        {ws.archived ? (
          <p role="status" className="graph-archived">
            本案已归档：证据目录只读；查看、CSV 导出与一键装卷仍可用。
          </p>
        ) : null}
        {workspace.loadError ? (
          <p role="alert" className="graph-error">
            刷新失败：{workspace.loadError}
            <button type="button" onClick={() => void workspace.reload()}>重试刷新</button>
          </p>
        ) : null}
        {workspace.error ? (
          <p role="alert" className="graph-error">
            {workspace.error}
            <button type="button" onClick={workspace.dismissError}>关闭</button>
          </p>
        ) : null}
        {view === 'catalog' ? (
          <EvidenceCatalogPanel
            ws={ws}
            readOnly={ws.archived}
            run={workspace.run}
            runAgent={runAgent}
            exportHref={evidenceApi.exportUrl(caseId)}
            bundleHref={evidenceApi.bundleUrl(caseId)}
            importSlot={(
              <EvidenceImportPanel caseId={caseId} ws={ws} readOnly={ws.archived}
                onImported={() => { void workspace.reload(); }} />
            )}
          />
        ) : (
          <EvidenceFactMatrixView
            caseId={caseId}
            readOnly={ws.archived}
            caseTitle={ws.case_title}
            onOpenSource={(ref) => { void openSourceRef(ref); }}
          />
        )}
      </main>
      {preview ? (
        <SourcePreview key={`${preview.versionId}-${preview.nonce}`} defaultOpen
          caseId={caseId} versionId={preview.versionId}
          name={preview.name} page={preview.page}
          segmentId={preview.segmentId} archived={ws.archived} />
      ) : null}
    </div>
  );
}
