import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api/endpoints', async () => {
  const actual = await vi.importActual<typeof import('../api/endpoints')>('../api/endpoints');
  return {
    ...actual,
    casesApi: {
      ...actual.casesApi,
      overview: vi.fn(),
      reviewInbox: vi.fn(),
    },
    annotationsApi: { ...actual.annotationsApi, review: vi.fn() },
    analysisApi: { ...actual.analysisApi, review: vi.fn() },
    progressApi: {
      ...actual.progressApi,
      acceptChange: vi.fn(),
      revertChange: vi.fn(),
    },
    graphApi: {
      ...actual.graphApi,
      acceptChange: vi.fn(),
      revertChange: vi.fn(),
    },
    evidenceApi: {
      ...actual.evidenceApi,
      acceptChange: vi.fn(),
      revertChange: vi.fn(),
    },
    claimsApi: {
      ...actual.claimsApi,
      acceptChange: vi.fn(),
      revertChange: vi.fn(),
    },
  };
});

vi.mock('react-router', async () => {
  const actual = await vi.importActual<typeof import('react-router')>('react-router');
  return { ...actual, useParams: () => ({ caseId: 'case-inbox-1' }) };
});

import { analysisApi, casesApi, progressApi } from '../api/endpoints';
import CaseReviewInboxPage from './CaseReviewInboxPage';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function makeOverview(archivedAt: string | null = null) {
  return {
    case_id: 'case-inbox-1',
    title: 'TEST-ONLY 待复核测试案件',
    description: null,
    case_number: null,
    plaintiff: null,
    defendant: null,
    work_status: 'normal' as const,
    stage: null,
    active_stage: null,
    next_action: null,
    deadlines: [],
    revision: 1,
    archived_at: archivedAt,
    created_at: '2026-12-01T00:00:00Z',
  };
}

function makeInboxResponse() {
  return {
    case_id: 'case-inbox-1',
    total: 2,
    filtered_total: 2,
    offset: 0,
    limit: 100,
    counts_by_domain: {
      annotations: 0,
      analyses: 1,
      progress: 1,
      graph: 0,
      evidence: 0,
      claims: 0,
    },
    items: [
      {
        domain: 'progress' as const,
        item_id: 'chg-prog-1',
        parent_id: null,
        title: '新增节点：立案受理',
        summary: 'Agent 新增节点：立案受理',
        excerpt: '法院已立案受理并送达传票',
        file_version_id: null,
        file_name: null,
        page: null,
        raster: false,
        source_ref: null,
        expected_revision: null,
        created_at: '2026-12-02T08:00:00Z',
        actor: 'agent',
        target_url: '/cases/case-inbox-1/progress',
      },
      {
        domain: 'analyses' as const,
        item_id: 'ver-ana-1',
        parent_id: 'note-1',
        title: '争议焦点初稿 v1',
        summary: '待人工审核',
        excerpt: '本案核心争议在于借款合意与交付凭证是否闭环',
        file_version_id: null,
        file_name: null,
        page: null,
        raster: false,
        source_ref: null,
        expected_revision: 3,
        created_at: '2026-12-02T07:00:00Z',
        actor: 'agent',
        target_url: '/cases/case-inbox-1',
      },
    ],
  };
}

describe('CaseReviewInboxPage', () => {
  it('渲染跨 6 域计数，支持按域筛选并在列表内直接确认/退回', async () => {
    vi.mocked(casesApi.overview).mockResolvedValue(makeOverview(null));
    vi.mocked(casesApi.reviewInbox).mockResolvedValue(makeInboxResponse());
    vi.mocked(progressApi.acceptChange).mockResolvedValue({} as never);
    vi.mocked(analysisApi.review).mockResolvedValue({} as never);

    render(<MemoryRouter><CaseReviewInboxPage /></MemoryRouter>);

    await screen.findByRole('button', { name: '全部（2）' });
    expect(screen.getByRole('button', { name: '办案进度（1）' })).toBeTruthy();
    expect(screen.getByRole('button', { name: '分析版本（1）' })).toBeTruthy();
    expect(screen.getByRole('button', { name: '关系图（0）' })).toBeTruthy();

    const user = userEvent.setup();
    const confirmButtons = screen.getAllByRole('button', { name: '确认' });
    await user.click(confirmButtons[0]);

    await waitFor(() => {
      expect(progressApi.acceptChange).toHaveBeenCalledWith('case-inbox-1', 'chg-prog-1');
    });

    const rejectButton = screen.getByRole('button', { name: '退回' });
    await user.click(rejectButton);

    await waitFor(() => {
      expect(analysisApi.review).toHaveBeenCalledWith('case-inbox-1', 'note-1', 'ver-ana-1', 3, 'rejected');
    });

    await user.click(screen.getByRole('button', { name: '办案进度（1）' }));
    await waitFor(() => {
      expect(casesApi.reviewInbox).toHaveBeenCalledWith(
        'case-inbox-1',
        { domain: 'progress', offset: 0, limit: 100 },
        expect.any(AbortSignal),
      );
    });
  });

  it('已归档案件禁用确认、退回与撤回按钮', async () => {
    vi.mocked(casesApi.overview).mockResolvedValue(makeOverview('2026-12-01T12:00:00Z'));
    vi.mocked(casesApi.reviewInbox).mockResolvedValue(makeInboxResponse());

    render(<MemoryRouter><CaseReviewInboxPage /></MemoryRouter>);

    await screen.findByRole('status');
    expect(screen.getByRole('status').textContent).toContain('案件已归档');
    for (const btn of screen.getAllByRole('button', { name: '确认' })) {
      expect((btn as HTMLButtonElement).disabled).toBe(true);
    }
    expect((screen.getByRole('button', { name: '撤回' }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole('button', { name: '退回' }) as HTMLButtonElement).disabled).toBe(true);
  });
});
