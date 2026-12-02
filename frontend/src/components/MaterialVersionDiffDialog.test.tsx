import { cleanup, render, screen, waitFor } from '@testing-library/react';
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
    },
  };
});

import { materialsApi } from '../api/endpoints';
import { MaterialVersionDiffDialog } from './MaterialVersionDiffDialog';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('MaterialVersionDiffDialog', () => {
  it('加载版本列表并渲染双栏红绿 Diff、摘要计数与仅看变更块开关', async () => {
    vi.mocked(materialsApi.fileVersions).mockResolvedValue({
      items: [
        {
          file_version_id: 'ver-left-11111111',
          material_id: 'mat-1',
          material_name: '民事起诉状',
          kind: 'original',
          parent_version_id: null,
          has_text: true,
          created_at: '2026-12-01T00:00:00Z',
        },
        {
          file_version_id: 'ver-right-22222222',
          material_id: 'mat-1',
          material_name: '民事起诉状',
          kind: 'working',
          parent_version_id: 'ver-left-11111111',
          has_text: true,
          created_at: '2026-12-02T00:00:00Z',
        },
      ],
    });
    vi.mocked(materialsApi.diffVersions).mockResolvedValue({
      left: {
        file_version_id: 'ver-left-11111111',
        material_id: 'mat-1',
        material_name: '民事起诉状',
        kind: 'original',
        parse_status: 'extracted',
        segment_count: 1,
        created_at: '2026-12-01T00:00:00Z',
      },
      right: {
        file_version_id: 'ver-right-22222222',
        material_id: 'mat-1',
        material_name: '民事起诉状',
        kind: 'working',
        parse_status: 'extracted',
        segment_count: 1,
        created_at: '2026-12-02T00:00:00Z',
      },
      summary: {
        changed_blocks: 1,
        added_lines: 1,
        deleted_lines: 1,
        equal_lines: 1,
      },
      blocks: [
        {
          op: 'equal',
          left_unit: '第 1 段',
          right_unit: '第 1 段',
          left_lines: ['原告请求判令被告归还本金。'],
          right_lines: ['原告请求判令被告归还本金。'],
          inline_spans: [],
        },
        {
          op: 'replace',
          left_unit: '第 2 段',
          right_unit: '第 2 段',
          left_lines: ['逾期利息暂计 10 万元。'],
          right_lines: ['逾期利息暂计 15 万元。'],
          inline_spans: [],
        },
      ],
    });

    const onClose = vi.fn();
    render(
      <MaterialVersionDiffDialog
        caseId="case-diff-1"
        materialId="mat-1"
        currentVersionId="ver-right-22222222"
        onClose={onClose}
      />,
    );

    await waitFor(() => {
      expect(materialsApi.diffVersions).toHaveBeenCalledWith(
        'case-diff-1',
        'ver-left-11111111',
        'ver-right-22222222',
        expect.any(AbortSignal),
      );
    });

    expect(screen.getByText('变更块 1 处 · 新增 1 行 · 删除 1 行 · 相同 1 行')).toBeTruthy();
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
});
