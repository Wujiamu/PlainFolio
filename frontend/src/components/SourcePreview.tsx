import { useCallback, useEffect, useRef, useState } from 'react';
import { materialsApi, isMultiFrameImage } from '../api/endpoints';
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
  const [imageStatus, setImageStatus] = useState<{ url: string; state: 'loaded' | 'failed' } | null>(null);
  const [sendOpen, setSendOpen] = useState(false);
  const [sentNotice, setSentNotice] = useState(false);
  const [dragStart, setDragStart] = useState<{ x: number; y: number } | null>(null);
  const [activeBox, setActiveBox] = useState<AnnotationBBox | null>(bbox ?? null);

  useEffect(() => {
    setActiveBox(bbox ?? null);
  }, [bbox, caseId, versionId, page, frame]);

  const canSendToGraph = Boolean(segmentId || annotationId);
  const base = `/api/v1/cases/${caseId}/file-versions/${versionId}`;
  const fullFile = `${base}/preview`;
  // 多帧图片（TIFF/GIF/WebP）必须固定到某一帧预览：留空时按首帧（0）取，
  // 否则浏览器会直接播放动态原图，拖出的框可能与保存/导出的帧不一致。
  const multiFrame = page === undefined && isMultiFrameImage(name);
  const effectiveFrame = multiFrame ? frame ?? 0 : frame;
  const preview = page
    ? `${base}/page-preview?page=${page}`
    : `${fullFile}${effectiveFrame === undefined ? '' : `?frame=${effectiveFrame}`}`;
  // 加载结果只适用于发起请求的 URL，换页或换帧时重新显示加载状态。
  const imageState: 'loading' | 'loaded' | 'failed' =
    imageStatus?.url === preview ? imageStatus.state : 'loading';

  // 换位置时丢弃进行中的拖框。
  useEffect(() => {
    setDragStart(null);
  }, [preview]);

  // 图像可能已从缓存解码，挂载时同步读取其状态。
  const imgRef = useCallback((node: HTMLImageElement | null) => {
    if (node?.complete && node.naturalWidth > 0) {
      setImageStatus({ url: preview, state: 'loaded' });
    }
  }, [preview]);
  const image = !!page || raster || /\.(png|jpe?g|gif|webp|tiff?|bmp)$/i.test(name);
  const showFullFile = !!page && imageState === 'failed';
  const label = original ? '原件' : '对应版本';
  const positionLabel = page && !showFullFile ? ` · 第 ${page} 页`
    : !page && effectiveFrame !== undefined ? ` · 第 ${effectiveFrame + 1} 帧` : '';
  const title = `${name}${showFullFile && page ? ' · 完整文件' : positionLabel}`;
  const displayBox = activeBox ?? bbox;
  const boxedUrl = displayBox
    ? materialsApi.boxedExcerptUrl(caseId, versionId, displayBox, page, effectiveFrame)
    : '';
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
      <Button variant="quiet" onClick={() => { setImageStatus(null); setSentNotice(false); setOpen(true); }}>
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
            // 画面尚未成功加载时不允许起框：坐标基于当前加载的图，切换/加载中拖框会存错位置。
            if (!onSelectBBox || imageState !== 'loaded') return;
            const pt = normalizeClientPoint(event.clientX, event.clientY);
            if (pt) setDragStart(pt);
          }}
          onPointerUp={(event) => {
            if (!onSelectBBox || imageState !== 'loaded' || !dragStart) return;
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
          <img key={preview} ref={imgRef} hidden={imageState === 'failed'} src={preview}
               alt={page ? `原文件第 ${page} 页` : name}
               draggable={onSelectBBox ? false : undefined}
               onLoad={() => setImageStatus({ url: preview, state: 'loaded' })}
               onError={() => setImageStatus({ url: preview, state: 'failed' })} />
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
          <a href={boxedUrl} download={`excerpt-${page ? `p${page}` : `f${(effectiveFrame ?? 0) + 1}`}.png`}>
            导出带框摘录 PNG
          </a>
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
