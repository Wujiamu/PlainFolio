import { useEffect, useRef, useState } from 'react';
import { materialsApi } from '../api/endpoints';
import type { AnnotationBBox } from '../api/endpoints';
import { Button } from '../ui/primitives';
import { SendToGraphDialog } from './SendToGraphDialog';

export function SourcePreview({ caseId, versionId, name, page, frame, raster, original = true,
  defaultOpen = false, segmentId, annotationId, archived = false, excerpt,
  bbox = null, onSelectBBox }: {
  caseId: string;
  versionId: string;
  name: string;
  page?: number;
  frame?: number;
  raster?: boolean;
  original?: boolean;
  /** 由调用方控制打开（例如出处行点击后直接显示预览，不再多一次按钮点击）。 */
  defaultOpen?: boolean;
  segmentId?: string;
  annotationId?: string;
  archived?: boolean;
  excerpt?: string;
  bbox?: AnnotationBBox | null;
  onSelectBBox?: (next: AnnotationBBox) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const frameRef = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(defaultOpen);
  const [imageState, setImageState] = useState<'loading' | 'loaded' | 'failed'>('loading');
  const [sendOpen, setSendOpen] = useState(false);
  const [sentNotice, setSentNotice] = useState(false);
  const [dragStart, setDragStart] = useState<{ x: number; y: number } | null>(null);
  const [activeBox, setActiveBox] = useState<AnnotationBBox | null>(bbox ?? null);

  useEffect(() => {
    setActiveBox(bbox ?? null);
  }, [bbox]);

  const canSendToGraph = Boolean(segmentId || annotationId);
  const base = `/api/v1/cases/${caseId}/file-versions/${versionId}`;
  const fullFile = `${base}/preview`;
  const preview = page ? `${base}/page-preview?page=${page}` : `${fullFile}${frame === undefined ? '' : `?frame=${frame}`}`;
  const image = !!page || raster || /\.(png|jpe?g|gif|webp|tiff?|bmp)$/i.test(name);
  const showFullFile = !!page && imageState === 'failed';
  const label = original ? '原件' : '对应版本';
  const title = `${name}${page && !showFullFile ? ` · 第 ${page} 页` : showFullFile && page ? ' · 完整文件' : ''}`;
  const displayBox = activeBox ?? bbox;
  const boxedUrl = displayBox ? materialsApi.boxedExcerptUrl(caseId, versionId, displayBox, page) : '';
  useEffect(() => { if (open) dialog.current?.showModal(); }, [open]);

  function normalizeClientPoint(clientX: number, clientY: number): { x: number; y: number } | null {
    const rect = frameRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0 || rect.height <= 0) return null;
    return {
      x: Math.max(0, Math.min(1, (clientX - rect.left) / rect.width)),
      y: Math.max(0, Math.min(1, (clientY - rect.top) / rect.height)),
    };
  }

  return <>
    {defaultOpen ? null : (
      <Button variant="quiet" onClick={() => { setImageState('loading'); setSentNotice(false); setOpen(true); }}>
        {page ? `打开${label}第 ${page} 页` : `查看${label}`}
      </Button>
    )}
    {open ? <dialog ref={dialog} className="work-dialog preview-dialog" aria-label={`${label}预览`}
                    onClose={() => { setSendOpen(false); setOpen(false); }}>
      <div className="page-heading"><h2>{title}</h2>
        <Button variant="quiet" onClick={() => dialog.current?.close()}>关闭预览</Button>
      </div>
      {image && !showFullFile ? <>
        {imageState === 'loading' ? <p role="status">正在加载文件…</p> : null}
        {imageState === 'failed' ? <p role="alert">无法读取此位置。可尝试打开完整文件或下载核对。</p> : null}
        <div
          ref={frameRef}
          className="preview-image-stage"
          style={{ position: 'relative', display: 'inline-block', maxWidth: '100%' }}
          onPointerDown={(event) => {
            if (!onSelectBBox) return;
            const pt = normalizeClientPoint(event.clientX, event.clientY);
            if (pt) setDragStart(pt);
          }}
          onPointerUp={(event) => {
            if (!onSelectBBox || !dragStart) return;
            const end = normalizeClientPoint(event.clientX, event.clientY);
            setDragStart(null);
            if (!end) return;
            const x = Math.min(dragStart.x, end.x);
            const y = Math.min(dragStart.y, end.y);
            const w = Math.abs(end.x - dragStart.x);
            const h = Math.abs(end.y - dragStart.y);
            if (w > 0.01 && h > 0.01) {
              const next = {
                x: Number(x.toFixed(4)),
                y: Number(y.toFixed(4)),
                w: Number(w.toFixed(4)),
                h: Number(h.toFixed(4)),
              };
              setActiveBox(next);
              onSelectBBox(next);
            }
          }}
        >
          <img hidden={imageState === 'failed'} src={preview} alt={page ? `原文件第 ${page} 页` : name}
               onLoad={() => setImageState('loaded')}
               onError={() => setImageState('failed')} />
          {displayBox && imageState !== 'failed' ? (
            <div
              data-testid="bbox-overlay"
              className="preview-bbox-overlay"
              style={{
                position: 'absolute',
                left: `${displayBox.x * 100}%`,
                top: `${displayBox.y * 100}%`,
                width: `${displayBox.w * 100}%`,
                height: `${displayBox.h * 100}%`,
                border: '2px solid #dc2626',
                boxSizing: 'border-box',
                pointerEvents: 'none',
              }}
            />
          ) : null}
        </div>
      </> : <>
        {page ? <p role="status">无法显示第 {page} 页的图片，已改为显示完整文件。</p> : null}
        <iframe title={`${name}${page ? '完整文件' : ''}预览`} src={showFullFile ? fullFile : preview} />
      </>}
      <div className="work-actions"><a href={fullFile} target="_blank" rel="noreferrer">打开完整文件</a>
        <a href={`${base}/download`}>下载文件</a>
        {displayBox ? (
          <a href={boxedUrl} download={`excerpt-p${page ?? 1}.png`}>导出带框摘录 PNG</a>
        ) : null}
        {canSendToGraph ? (
          <Button variant="quiet" disabled={archived} onClick={() => setSendOpen(true)}>
            送入关系图
          </Button>
        ) : null}
      </div>
      {sentNotice ? <p role="status">已送入关系图</p> : null}
    </dialog> : null}
    {sendOpen && canSendToGraph ? (
      <SendToGraphDialog
        caseId={caseId}
        segmentId={segmentId}
        annotationId={annotationId}
        excerpt={excerpt}
        onClose={() => setSendOpen(false)}
        onCreated={() => setSentNotice(true)}
      />
    ) : null}
  </>;
}
