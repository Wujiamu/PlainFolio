/**
 * 质证压力测试的异步归属回归（TEST-ONLY 合成案卷）。
 * 受控 Promise 精确控制响应到达顺序，覆盖：
 * 1. 切图后旧图响应不得恢复高亮、计数与跳转；
 * 2. 请求进行中清除立即生效，迟到的旧响应不得写回；
 * 3. 旧请求的 loading 与错误不串到新作用域。
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

vi.mock('../api/endpoints', async () => {
  const actual = await vi.importActual<typeof import('../api/endpoints')>('../api/endpoints');
  return {
    ...actual,
    graphAssistApi: { ...actual.graphAssistApi, materialImpact: vi.fn() },
  };
});

import { graphAssistApi } from '../api/endpoints';
import type { MaterialImpactOut } from '../api/endpoints';
import { buildGraphFixture } from './fixtures';
import { GraphWorkspace } from './GraphWorkspace';
import { defaultRules } from './rules';
import type { CommandResult } from './types';

const impactMock = vi.mocked(graphAssistApi.materialImpact);

beforeAll(() => {
  class ResizeObserverMock {
    callback: ResizeObserverCallback;
    constructor(callback: ResizeObserverCallback) { this.callback = callback; }
    observe(target: Element) {
      setTimeout(() => {
        this.callback([{ target, contentRect: { width: 1200, height: 800 } } as ResizeObserverEntry],
          this as unknown as ResizeObserver);
      }, 0);
    }
    unobserve() {}
    disconnect() {}
  }
  vi.stubGlobal('ResizeObserver', ResizeObserverMock);
  class DOMMatrixMock {
    a = 1; b = 0; c = 0; d = 1; e = 0; f = 0;
    m11 = 1; m12 = 0; m13 = 0; m14 = 0;
    m21 = 0; m22 = 1; m23 = 0; m24 = 0;
    m31 = 0; m32 = 0; m33 = 1; m34 = 0;
    m41 = 0; m42 = 0; m43 = 0; m44 = 1;
    is2D = true; isIdentity = true;
    multiply() { return this; }
    translate() { return this; }
    scale() { return this; }
    inverse() { return this; }
    transformPoint(point: { x: number; y: number }) { return point; }
  }
  vi.stubGlobal('DOMMatrix', DOMMatrixMock);
  vi.stubGlobal('DOMMatrixReadOnly', DOMMatrixMock);
  Object.defineProperty(HTMLElement.prototype, 'offsetWidth', {
    configurable: true, get() { return 132; },
  });
  Object.defineProperty(HTMLElement.prototype, 'offsetHeight', {
    configurable: true, get() { return 52; },
  });
  Element.prototype.getBoundingClientRect = function getBoundingClientRect() {
    return {
      x: 0, y: 0, top: 0, left: 0, right: 132, bottom: 52, width: 132, height: 52,
      toJSON: () => ({}),
    } as DOMRect;
  };
  (SVGElement.prototype as unknown as { getBBox(): DOMRect }).getBBox = () =>
    ({ x: 0, y: 0, width: 40, height: 16 } as DOMRect);
  HTMLDialogElement.prototype.showModal = function showModal(this: HTMLDialogElement) {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function close(this: HTMLDialogElement) {
    this.open = false;
  };
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (cause: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

function impact(soleCount: number): MaterialImpactOut {
  return {
    target_material_ids: ['mat-contract'],
    sole_count: soleCount,
    corroborated_count: 0,
    edges: [],
  };
}

const run = vi.fn(async (): Promise<CommandResult> => ({
  ok: false, code: 'validation', message: '本用例不提交写命令',
}));

function renderWorkspace() {
  const ws = buildGraphFixture().getSnapshot();
  render(
    <GraphWorkspace
      caseId="case-impact-1"
      snapshot={ws}
      rules={defaultRules}
      run={run}
    />,
  );
  return ws;
}

function impactSelect(): HTMLSelectElement {
  return screen.getByLabelText('质证压力测试目标') as HTMLSelectElement;
}

describe('质证压力测试 · 异步归属', () => {
  it('切图后旧图响应不恢复计数与高亮', async () => {
    const slowA = deferred<MaterialImpactOut>();
    impactMock.mockImplementationOnce(() => slowA.promise);
    renderWorkspace();

    fireEvent.change(impactSelect(), { target: { value: 'material:mat-contract' } });
    expect(impactSelect().disabled).toBe(true);

    // 切到第二张图：压测作用域与下拉选择一并清空。
    fireEvent.click(screen.getByRole('tab', { name: /履约与资金往来/ }));
    await waitFor(() => { expect(impactSelect().value).toBe(''); });

    await act(async () => { slowA.resolve(impact(9)); });

    expect(screen.queryByText('质证压力测试：')).toBeNull();
    expect(impactSelect().disabled).toBe(false);
    expect(impactSelect().value).toBe('');
  });

  it('请求进行中清除立即生效，迟到响应不写回结果与 loading', async () => {
    const slow = deferred<MaterialImpactOut>();
    impactMock.mockImplementationOnce(() => slow.promise);
    renderWorkspace();

    fireEvent.change(impactSelect(), { target: { value: 'material:mat-contract' } });
    expect(impactSelect().disabled).toBe(true);

    fireEvent.click(screen.getByRole('button', { name: '清除压测' }));
    expect(impactSelect().value).toBe('');
    expect(impactSelect().disabled).toBe(false);
    expect(screen.queryByText('质证压力测试：')).toBeNull();

    await act(async () => { slow.resolve(impact(5)); });

    expect(screen.queryByText('质证压力测试：')).toBeNull();
    expect(impactSelect().disabled).toBe(false);
  });

  it('旧请求失败不污染新请求的错误与 loading', async () => {
    const slowOld = deferred<MaterialImpactOut>();
    const slowNew = deferred<MaterialImpactOut>();
    impactMock
      .mockImplementationOnce(() => slowOld.promise)
      .mockImplementationOnce(() => slowNew.promise);
    renderWorkspace();

    fireEvent.change(impactSelect(), { target: { value: 'material:mat-contract' } });
    // 进行中先清除，再对同一图选另一个目标：两次请求真正重叠。
    fireEvent.click(screen.getByRole('button', { name: '清除压测' }));
    fireEvent.change(impactSelect(), { target: { value: 'material:mat-registry' } });
    expect(impactSelect().disabled).toBe(true);

    await act(async () => { slowOld.reject(new Error('旧请求失败')); });
    expect(screen.queryByText(/质证压力测试失败/)).toBeNull();
    expect(impactSelect().disabled).toBe(true);

    await act(async () => { slowNew.resolve(impact(1)); });
    expect(await screen.findByText('质证压力测试：')).toBeTruthy();
    expect(screen.queryByText(/质证压力测试失败/)).toBeNull();
    expect(impactSelect().disabled).toBe(false);
  });
});
