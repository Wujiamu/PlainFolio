/**
 * 覆盖度底稿定向回归（TEST-ONLY 合成数据，无后端）。
 *
 * 切换 analysis/version 时，上一版本已显示的底稿必须立即撤出；上一版本的
 * 迟到响应不得重新写回当前版本。
 */
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api/endpoints', async () => {
  const actual = await vi.importActual<typeof import('../api/endpoints')>('../api/endpoints');
  return {
    ...actual,
    analysisApi: { ...actual.analysisApi, coverage: vi.fn() },
  };
});

import { analysisApi } from '../api/endpoints';
import type { CoverageLedgerOut } from '../api/endpoints';
import { AnalysisCoveragePanel } from './AnalysisCoveragePanel';

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}

function ledger(versionId: string, materialTitle: string): CoverageLedgerOut {
  return {
    ledger_id: `l-${versionId}`,
    case_id: 'case-1',
    analysis_version_id: versionId,
    actor: 'agent',
    created_at: '2026-12-01T00:00:00Z',
    full_count: 1,
    partial_count: 0,
    unread_count: 0,
    parse_error_count: 0,
    items: [
      {
        id: `ci-${versionId}`,
        material_id: 'm1',
        material_title: materialTitle,
        file_version_id: 'fv1',
        read_scope: 'full',
        pages_read: [1],
        total_pages: 1,
      },
    ],
  } as CoverageLedgerOut;
}

const coverage = vi.mocked(analysisApi.coverage);

beforeEach(() => {
  coverage.mockReset();
});

afterEach(cleanup);

describe('AnalysisCoveragePanel · 版本切换', () => {
  it('切换版本后旧底稿立即撤出，旧版本迟到响应不得写回', async () => {
    const slowV1 = deferred<CoverageLedgerOut>();
    const slowV2 = deferred<CoverageLedgerOut>();
    coverage.mockImplementation(((_case: string, _analysis: string, versionId: string) => {
      if (versionId === 'v1') return slowV1.promise;
      return slowV2.promise;
    }) as never);

    const { rerender } = render(
      <AnalysisCoveragePanel caseId="case-1" analysisId="a1" versionId="v1" />,
    );
    expect(screen.getByText(/正在加载阅卷覆盖度底稿/)).toBeTruthy();

    rerender(<AnalysisCoveragePanel caseId="case-1" analysisId="a1" versionId="v2" />);
    expect(screen.getByText(/正在加载阅卷覆盖度底稿/)).toBeTruthy();

    // v1 的响应在切换后才到，不得出现在 v2 的底稿里。
    await act(async () => { slowV1.resolve(ledger('v1', '甲版本材料.pdf')); });
    expect(screen.queryByText('甲版本材料.pdf')).toBeNull();
    expect(screen.getByText(/正在加载阅卷覆盖度底稿/)).toBeTruthy();

    await act(async () => { slowV2.resolve(ledger('v2', '乙版本材料.pdf')); });
    expect(await screen.findByText('乙版本材料.pdf')).toBeTruthy();
    expect(screen.queryByText('甲版本材料.pdf')).toBeNull();
  });

  it('已显示的底稿在切到新版本时立即撤出', async () => {
    coverage.mockImplementation(((_case: string, _analysis: string, versionId: string) =>
      Promise.resolve(ledger(versionId, versionId === 'v1' ? '甲版本材料.pdf' : '乙版本材料.pdf'))) as never);

    const { rerender } = render(
      <AnalysisCoveragePanel caseId="case-1" analysisId="a1" versionId="v1" />,
    );
    expect(await screen.findByText('甲版本材料.pdf')).toBeTruthy();

    rerender(<AnalysisCoveragePanel caseId="case-1" analysisId="a2" versionId="v2" />);
    expect(screen.queryByText('甲版本材料.pdf')).toBeNull();

    expect(await screen.findByText('乙版本材料.pdf')).toBeTruthy();
  });

  it('回包版本与请求版本不一致时不显示，并提示失败', async () => {
    coverage.mockImplementation((() => Promise.resolve(ledger('v1', '甲版本材料.pdf'))) as never);

    render(<AnalysisCoveragePanel caseId="case-1" analysisId="a1" versionId="v2" />);

    expect(await screen.findByRole('alert')).toBeTruthy();
    expect(screen.queryByText('甲版本材料.pdf')).toBeNull();
  });
});
