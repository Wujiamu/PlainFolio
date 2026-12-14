import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api/endpoints', async () => {
  const actual = await vi.importActual<typeof import('../api/endpoints')>('../api/endpoints');
  return {
    ...actual,
    materialsApi: {
      ...actual.materialsApi,
      fileVersions: vi.fn(),
      diffVersions: vi.fn(),
      original: vi.fn(),
    },
    searchApi: { ...actual.searchApi, extractedText: vi.fn() },
  };
});

import { materialsApi, searchApi } from '../api/endpoints';
import type {
  FileVersionDiffOutput,
  FileVersionSummary,
  MaterialSummary,
} from '../api/endpoints';
import { MaterialDetail } from './MaterialDetail';
import { MaterialVersionDiffDialog } from './MaterialVersionDiffDialog';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const LEFT = 'ver-left-11111111';
const RIGHT = 'ver-right-22222222';
const THIRD = 'ver-third-33333333';

function version(
  id: string,
  materialId = 'mat-1',
  overrides: Partial<FileVersionSummary> = {},
): FileVersionSummary {
  return {
    file_version_id: id,
    material_id: materialId,
    material_name: '民事起诉状',
    kind: 'working',
    parent_version_id: null,
    has_text: true,
    created_at: '2026-12-02T00:00:00Z',
    ...overrides,
  };
}

function side(
  id: string,
  overrides: Partial<FileVersionDiffOutput['left']> = {},
): FileVersionDiffOutput['left'] {
  return {
    file_version_id: id,
    material_id: 'mat-1',
    material_name: '民事起诉状',
    kind: 'working',
    parse_status: 'complete',
    segment_count: 1,
    created_at: '2026-12-02T00:00:00Z',
    ...overrides,
  };
}

function block(
  op: FileVersionDiffOutput['blocks'][number]['op'],
  leftLines: string[],
  rightLines: string[],
): FileVersionDiffOutput['blocks'][number] {
  return {
    op,
    left_unit: leftLines.length ? '第 1 段' : null,
    right_unit: rightLines.length ? '第 1 段' : null,
    left_lines: leftLines,
    right_lines: rightLines,
    inline_spans: [],
  };
}

function summaryText(changed: number, added: number, deleted: number, equal: number) {
  return `变更块 ${changed} 处 · 新增 ${added} 行 · 删除 ${deleted} 行 · 相同 ${equal} 行`;
}

const DIFF_XY: FileVersionDiffOutput = {
  left: side(LEFT, { kind: 'original', parse_status: 'complete' }),
  right: side(RIGHT, { parse_status: 'complete' }),
  summary: { changed_blocks: 1, added_lines: 1, deleted_lines: 1, equal_lines: 1 },
  blocks: [
    block('equal', ['原告请求判令被告归还本金。'], ['原告请求判令被告归还本金。']),
    block('replace', ['逾期利息暂计 10 万元。'], ['逾期利息暂计 15 万元。']),
  ],
};

const DIFF_XZ: FileVersionDiffOutput = {
  left: side(LEFT, { kind: 'original', parse_status: 'complete' }),
  right: side(THIRD, { parse_status: 'complete' }),
  summary: { changed_blocks: 1, added_lines: 2, deleted_lines: 1, equal_lines: 3 },
  blocks: [block('replace', ['逾期利息暂计 10 万元。'], ['逾期利息暂计 18 万元。'])],
};

/** A promise plus its resolver, so a test can hold a response open. */
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (cause: unknown) => void;
  const promise = new Promise<T>((done, fail) => {
    resolve = done;
    reject = fail;
  });
  return { promise, resolve, reject };
}

function twoVersions(): void {
  vi.mocked(materialsApi.fileVersions).mockResolvedValue({
    items: [version(LEFT, 'mat-1', { kind: 'original' }), version(RIGHT)],
  });
}

function threeVersions(): void {
  vi.mocked(materialsApi.fileVersions).mockResolvedValue({
    items: [version(LEFT, 'mat-1', { kind: 'original' }), version(RIGHT), version(THIRD)],
  });
}

function renderDialog(overrides: Partial<Parameters<typeof MaterialVersionDiffDialog>[0]> = {}) {
  const onClose = vi.fn();
  render(
    <MaterialVersionDiffDialog
      caseId="case-diff-1"
      materialId="mat-1"
      currentVersionId={RIGHT}
      onClose={onClose}
      {...overrides}
    />,
  );
  return { onClose };
}

describe('MaterialVersionDiffDialog', () => {
  it('加载版本列表并渲染双栏红绿 Diff、摘要计数与仅看变更块开关', async () => {
    twoVersions();
    vi.mocked(materialsApi.diffVersions).mockResolvedValue(DIFF_XY);

    const { onClose } = renderDialog();

    await waitFor(() => {
      expect(materialsApi.diffVersions).toHaveBeenCalledWith(
        'case-diff-1',
        LEFT,
        RIGHT,
        expect.any(AbortSignal),
      );
    });

    expect(screen.getByText(summaryText(1, 1, 1, 1))).toBeTruthy();
    expect(screen.getByText('- 逾期利息暂计 10 万元。')).toBeTruthy();
    expect(screen.getByText('+ 逾期利息暂计 15 万元。')).toBeTruthy();
    expect(screen.queryByText('- 原告请求判令被告归还本金。')).toBeNull();

    const user = userEvent.setup();
    await user.click(screen.getByRole('checkbox', { name: '仅看变更块' }));
    expect(screen.getByText('- 原告请求判令被告归还本金。')).toBeTruthy();
    expect(screen.getByText('+ 原告请求判令被告归还本金。')).toBeTruthy();

    await user.click(screen.getByRole('button', { name: '关闭' }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('先成功比较 X/Y 再选 X/Z：加载期间不得继续显示上一对的正文、总结或计数', async () => {
    threeVersions();
    const held = deferred<FileVersionDiffOutput>();
    vi.mocked(materialsApi.diffVersions)
      .mockResolvedValueOnce(DIFF_XY)
      .mockReturnValueOnce(held.promise);

    renderDialog();
    await screen.findByText(summaryText(1, 1, 1, 1));

    const user = userEvent.setup();
    await user.selectOptions(screen.getByRole('combobox', { name: '对照版本' }), THIRD);

    expect(screen.getByText('正在对比提取文本…')).toBeTruthy();
    expect(screen.queryByText(summaryText(1, 1, 1, 1))).toBeNull();
    expect(screen.queryByText('- 逾期利息暂计 10 万元。')).toBeNull();
    expect(screen.queryByText('+ 逾期利息暂计 15 万元。')).toBeNull();

    await act(async () => { held.resolve(DIFF_XZ); });
    await screen.findByText(summaryText(1, 2, 1, 3));
    expect(screen.getByText('+ 逾期利息暂计 18 万元。')).toBeTruthy();
    expect(screen.queryByText(summaryText(1, 1, 1, 1))).toBeNull();
  });

  it('先成功比较 X/Y 再选 X/Z：失败后不得保留上一对的正文、总结或计数', async () => {
    threeVersions();
    vi.mocked(materialsApi.diffVersions)
      .mockResolvedValueOnce(DIFF_XY)
      .mockRejectedValueOnce(new Error('boom'));

    renderDialog();
    await screen.findByText(summaryText(1, 1, 1, 1));

    const user = userEvent.setup();
    await user.selectOptions(screen.getByRole('combobox', { name: '对照版本' }), THIRD);

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('无法连接本地服务。');
    expect(screen.queryByText(summaryText(1, 1, 1, 1))).toBeNull();
    expect(screen.queryByText('- 逾期利息暂计 10 万元。')).toBeNull();
    expect(screen.queryByText('+ 逾期利息暂计 15 万元。')).toBeNull();
  });

  it('手动重试与自动加载共享作用域：迟到的重试响应不能覆盖当前 pair', async () => {
    threeVersions();
    const retryHeld = deferred<FileVersionDiffOutput>();
    const pairHeld = deferred<FileVersionDiffOutput>();
    vi.mocked(materialsApi.diffVersions)
      .mockRejectedValueOnce(new Error('boom'))
      .mockReturnValueOnce(retryHeld.promise)
      .mockReturnValueOnce(pairHeld.promise);

    renderDialog();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: '重试' }));
    await waitFor(() => expect(materialsApi.diffVersions).toHaveBeenCalledTimes(2));

    await user.selectOptions(screen.getByRole('combobox', { name: '对照版本' }), THIRD);
    await waitFor(() => expect(materialsApi.diffVersions).toHaveBeenCalledTimes(3));

    // The retried X/Y request lands after X/Z is current; it must be discarded.
    await act(async () => { retryHeld.resolve(DIFF_XY); });
    expect(screen.queryByText(summaryText(1, 1, 1, 1))).toBeNull();
    expect(screen.queryByText('- 逾期利息暂计 10 万元。')).toBeNull();

    await act(async () => { pairHeld.resolve(DIFF_XZ); });
    await screen.findByText(summaryText(1, 2, 1, 3));
    expect(screen.getByText('+ 逾期利息暂计 18 万元。')).toBeTruthy();
  });

  it('两版都没有可比较文本时，不显示“完全一致”', async () => {
    twoVersions();
    vi.mocked(materialsApi.diffVersions).mockResolvedValue({
      left: side(LEFT, { parse_status: 'pending', segment_count: 0 }),
      right: side(RIGHT, { parse_status: 'pending', segment_count: 0 }),
      summary: { changed_blocks: 0, added_lines: 0, deleted_lines: 0, equal_lines: 0 },
      blocks: [],
    });

    renderDialog();

    await screen.findByText('无可比较文本');
    expect(screen.queryByText('两版本文本完全一致')).toBeNull();
    expect(screen.queryByText(summaryText(0, 0, 0, 0))).toBeNull();
    expect(screen.getByText(/基准版、对照版没有可提取文本/)).toBeTruthy();
  });

  it('一侧为空（空侧）时，不显示“完全一致”，也不把单侧内容当成完整对比', async () => {
    twoVersions();
    vi.mocked(materialsApi.diffVersions).mockResolvedValue({
      left: side(LEFT, { parse_status: 'complete', segment_count: 1 }),
      right: side(RIGHT, { parse_status: 'failed', segment_count: 0 }),
      summary: { changed_blocks: 1, added_lines: 0, deleted_lines: 1, equal_lines: 0 },
      blocks: [block('delete', ['只有基准版才有的正文。'], [])],
    });

    renderDialog();

    await screen.findByText('无可比较文本');
    expect(screen.queryByText('两版本文本完全一致')).toBeNull();
    expect(screen.getByText(/对照版没有可提取文本/)).toBeTruthy();
    expect(screen.queryByText('- 只有基准版才有的正文。')).toBeNull();
  });

  it('解析不完整但仍有可比较内容时，显示结果并给出限定', async () => {
    twoVersions();
    vi.mocked(materialsApi.diffVersions).mockResolvedValue({
      left: side(LEFT, { parse_status: 'partial', segment_count: 2 }),
      right: side(RIGHT, { parse_status: 'complete', segment_count: 1 }),
      summary: { changed_blocks: 1, added_lines: 1, deleted_lines: 1, equal_lines: 0 },
      blocks: [block('replace', ['部分提取的旧句。'], ['完整的新句。'])],
    });

    renderDialog();

    await screen.findByText(summaryText(1, 1, 1, 0));
    expect(screen.getByText('至少一个版本仅完成部分解析，对比结果可能不完整。')).toBeTruthy();
    expect(screen.getByText('- 部分提取的旧句。')).toBeTruthy();
    expect(screen.getByText('+ 完整的新句。')).toBeTruthy();
  });

  it('切换材料会销毁上一份材料的对比与选择', async () => {
    vi.mocked(materialsApi.fileVersions)
      .mockResolvedValueOnce({
        items: [version(LEFT, 'mat-1', { kind: 'original' }), version(RIGHT, 'mat-1')],
      })
      .mockResolvedValueOnce({
        items: [version('ver-m2-left', 'mat-2', { kind: 'original' }), version('ver-m2-right', 'mat-2')],
      });
    vi.mocked(materialsApi.diffVersions)
      .mockResolvedValueOnce(DIFF_XY)
      .mockResolvedValueOnce({
        left: side('ver-m2-left', { material_id: 'mat-2' }),
        right: side('ver-m2-right', { material_id: 'mat-2' }),
        summary: { changed_blocks: 2, added_lines: 4, deleted_lines: 0, equal_lines: 1 },
        blocks: [block('insert', [], ['乙材料新增内容。'])],
      });

    const { rerender } = render(
      <MaterialVersionDiffDialog
        caseId="case-diff-1"
        materialId="mat-1"
        currentVersionId={RIGHT}
        onClose={vi.fn()}
      />,
    );
    await screen.findByText(summaryText(1, 1, 1, 1));

    rerender(
      <MaterialVersionDiffDialog
        caseId="case-diff-1"
        materialId="mat-2"
        currentVersionId="ver-m2-right"
        onClose={vi.fn()}
      />,
    );

    // The old material's comparison and selected pair are gone immediately.
    expect(screen.queryByText(summaryText(1, 1, 1, 1))).toBeNull();
    expect(screen.queryByText('- 逾期利息暂计 10 万元。')).toBeNull();

    await waitFor(() => {
      expect(materialsApi.diffVersions).toHaveBeenLastCalledWith(
        'case-diff-1',
        'ver-m2-left',
        'ver-m2-right',
        expect.any(AbortSignal),
      );
    });
    await screen.findByText(summaryText(2, 4, 0, 1));
    expect(screen.getByText('+ 乙材料新增内容。')).toBeTruthy();
    expect(screen.queryByText(summaryText(1, 1, 1, 1))).toBeNull();
  });
});

function material(id: string, name: string): MaterialSummary {
  return {
    material_id: id,
    display_name: name,
    category: '待分类',
    status: 'ready',
    revision: 0,
    intake_id: 'i-1',
    acquisition: null,
    source_label: '虚构',
    relative_source: `虚构/${name}`,
    coverage: {
      total: 1, complete: 1, partial: 0, failed: 0, unsupported: 0,
      pending: 0, warnings: [],
    },
    created_at: '2026-01-01T00:00:00Z',
  } as MaterialSummary;
}

describe('材料详情的版本对比入口', () => {
  it('正常入口打开当前版本对比；切换材料后销毁对比，重新打开只比较新材料', async () => {
    vi.mocked(materialsApi.original).mockImplementation(((_case: string, materialId: string) =>
      Promise.resolve({
        material_id: materialId,
        file_version_id: `fv-${materialId}`,
        integrity_status: 'ok',
      }) as never) as never);
    vi.mocked(searchApi.extractedText).mockResolvedValue({ segments: [] } as never);
    vi.mocked(materialsApi.fileVersions)
      .mockResolvedValueOnce({
        items: [version('fv-m-1', 'm-1', { kind: 'original' }), version('fv-m-1b', 'm-1')],
      })
      .mockResolvedValueOnce({
        items: [version('fv-m-2', 'm-2', { kind: 'original' }), version('fv-m-2b', 'm-2')],
      });
    vi.mocked(materialsApi.diffVersions)
      .mockResolvedValueOnce(DIFF_XY)
      .mockResolvedValueOnce({
        left: side('fv-m-2', { material_id: 'm-2' }),
        right: side('fv-m-2b', { material_id: 'm-2' }),
        summary: { changed_blocks: 1, added_lines: 2, deleted_lines: 1, equal_lines: 3 },
        blocks: [block('replace', ['旧材料正文。'], ['新材料正文。'])],
      });

    const user = userEvent.setup();
    const { rerender } = render(
      <MaterialDetail caseId="case-diff-1" material={material('m-1', '甲材料.txt')} onChanged={vi.fn()} />,
    );

    const open = await screen.findByRole('button', { name: '版本对比' });
    await waitFor(() => expect((open as HTMLButtonElement).disabled).toBe(false));
    await user.click(open);

    await waitFor(() => {
      expect(materialsApi.diffVersions).toHaveBeenCalledWith(
        'case-diff-1',
        'fv-m-1',
        'fv-m-1b',
        expect.any(AbortSignal),
      );
    });
    await screen.findByText(summaryText(1, 1, 1, 1));
    expect(screen.getByRole('dialog', { name: '多版本文书对照' })).toBeTruthy();

    rerender(
      <MaterialDetail caseId="case-diff-1" material={material('m-2', '乙材料.txt')} onChanged={vi.fn()} />,
    );

    // The switch closes the dialog and discards the old pair before the new one loads.
    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: '多版本文书对照' })).toBeNull();
    });
    expect(screen.queryByText(summaryText(1, 1, 1, 1))).toBeNull();
    // The old dialog must be unmounted on the switch frame itself: no comparison
    // for the new material may be started until the user opens it again.
    expect(materialsApi.fileVersions).toHaveBeenCalledTimes(1);
    expect(materialsApi.diffVersions).toHaveBeenCalledTimes(1);

    const reopen = await screen.findByRole('button', { name: '版本对比' });
    await waitFor(() => expect((reopen as HTMLButtonElement).disabled).toBe(false));
    await user.click(reopen);

    await waitFor(() => {
      expect(materialsApi.diffVersions).toHaveBeenLastCalledWith(
        'case-diff-1',
        'fv-m-2',
        'fv-m-2b',
        expect.any(AbortSignal),
      );
    });
    await screen.findByText(summaryText(1, 2, 1, 3));
    expect(screen.getByText('+ 新材料正文。')).toBeTruthy();
    expect(screen.queryByText(summaryText(1, 1, 1, 1))).toBeNull();
  });
});
