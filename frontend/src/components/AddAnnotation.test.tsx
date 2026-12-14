/**
 * 材料详情的人工框选入口（TEST-ONLY 合成数据，无后端）。
 *
 * 复现的缺口：AddAnnotation 只有页码/帧号输入框，没有可拖框的预览；即便保存了 bbox，
 * 多帧图片也无法记录是哪一帧。这里走真实入口——展开 details、点「查看对应版本」打开
 * 预览、在 DOM 舞台上发指针拖框、关掉预览后保存——断言保存请求带归一化 bbox 与所选帧，
 * 且切帧会清掉旧框。
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api/endpoints', async () => {
  const actual = await vi.importActual<typeof import('../api/endpoints')>('../api/endpoints');
  return {
    ...actual,
    annotationsApi: { ...actual.annotationsApi, create: vi.fn() },
  };
});

import { annotationsApi } from '../api/endpoints';
import { AddAnnotation } from './Annotations';

const create = vi.mocked(annotationsApi.create);
const CASE = 'case-test';
const VERSION = 'ver-test';

/** jsdom 没有布局：给预览舞台一个确定的 200×100 矩形，拖框才有意义。 */
function stubStageRect() {
  return vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
    left: 0, top: 0, width: 200, height: 100,
    right: 200, bottom: 100, x: 0, y: 0, toJSON: () => ({}),
  } as DOMRect);
}

/** 展开「添加人工标注」细节块（jsdom 未必实现 summary 切换，直接置 open 更稳）。 */
function expandForm() {
  const details = document.querySelector('details.annotation-add') as HTMLDetailsElement;
  fireEvent.click(details.querySelector('summary')!);
  details.open = true;
}

/** 走真实入口打开预览：点「查看对应版本」，等 DOM 舞台出现。 */
async function openStage(): Promise<HTMLElement> {
  fireEvent.click(screen.getByRole('button', { name: '查看对应版本' }));
  await waitFor(() => {
    expect(document.querySelector('.preview-image-stage')).not.toBeNull();
  });
  return document.querySelector('.preview-image-stage') as HTMLElement;
}

/** jsdom 不真正加载图片；SourcePreview 只在加载成功后才允许画框，这里对当前 img 派发 load。 */
async function loadStageImage(stage: HTMLElement) {
  const img = stage.querySelector('img');
  expect(img).not.toBeNull();
  fireEvent.load(img!);
  await waitFor(() => expect(screen.queryByText('正在加载文件…')).toBeNull());
}

/** jsdom 不构造带坐标的 PointerEvent；React 按原生事件名派发，用 MouseEvent 携带坐标即可。 */
function pointerEvent(type: 'pointerdown' | 'pointerup', x: number, y: number) {
  return new window.MouseEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y });
}

function dragStage(stage: HTMLElement, from: [number, number], to: [number, number]) {
  fireEvent(stage, pointerEvent('pointerdown', from[0], from[1]));
  fireEvent(stage, pointerEvent('pointerup', to[0], to[1]));
}

beforeEach(() => {
  create.mockReset();
  create.mockResolvedValue({ annotation_id: 'ann-1' } as never);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('AddAnnotation 框选入口', () => {
  it('在多帧图片上拖框后保存 bbox 与所选帧号', async () => {
    stubStageRect();
    render(
      <AddAnnotation caseId={CASE} versionId={VERSION} name="TEST-ONLY 扫描件.tiff"
                     pdf={false} image />,
    );
    expandForm();
    // 选第 2 帧（界面 1 基，接口 0 基）
    fireEvent.change(screen.getByLabelText(/图片帧/), { target: { value: '2' } });
    const stage = await openStage();
    await loadStageImage(stage);
    // 框选模式下必须关闭 img 的原生拖拽，否则浏览器会先发 dragstart/pointercancel，指针手势画不出框。
    expect((stage.querySelector('img') as HTMLImageElement).draggable).toBe(false);
    dragStage(stage, [20, 10], [120, 60]);
    expect(screen.getByText(/已框选区域/)).toBeTruthy();

    fireEvent.change(screen.getByLabelText('标注内容'), { target: { value: 'TEST-ONLY 印章' } });
    fireEvent.click(screen.getByRole('button', { name: '关闭预览' }));
    fireEvent.click(screen.getByRole('button', { name: '保存人工标注' }));

    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(create).toHaveBeenCalledWith(CASE, {
      file_version_id: VERSION,
      kind: 'transcription',
      body: 'TEST-ONLY 印章',
      page: null,
      bbox: { x: 0.1, y: 0.1, w: 0.5, h: 0.5 },
      frame: 1,
    });
  });

  it('纯文本标注（不拖框）仍按原有流程提交，不带 bbox/frame', async () => {
    render(
      <AddAnnotation caseId={CASE} versionId={VERSION} name="TEST-ONLY 说明.txt" pdf={false} />,
    );
    expandForm();
    fireEvent.change(screen.getByLabelText('标注内容'), { target: { value: 'TEST-ONLY 纯文本' } });
    fireEvent.click(screen.getByRole('button', { name: '保存人工标注' }));

    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    const payload = create.mock.calls[0][1];
    expect(payload.bbox).toBeNull();
    expect(payload.frame).toBeUndefined();
    expect(payload.page).toBeNull();
  });

  it('切换帧后旧框被清除，不会存到新帧上', async () => {
    stubStageRect();
    render(
      <AddAnnotation caseId={CASE} versionId={VERSION} name="TEST-ONLY 扫描件.tiff"
                     pdf={false} image />,
    );
    expandForm();
    const stage = await openStage();
    await loadStageImage(stage);
    dragStage(stage, [20, 10], [120, 60]);
    expect(screen.getByText(/已框选区域/)).toBeTruthy();

    fireEvent.change(screen.getByLabelText(/图片帧/), { target: { value: '2' } });
    await waitFor(() => expect(screen.queryByText(/已框选区域/)).toBeNull());
  });
});
