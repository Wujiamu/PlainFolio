import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api/endpoints', async () => {
  const actual = await vi.importActual<typeof import('../api/endpoints')>('../api/endpoints');
  return {
    ...actual,
    casesApi: { ...actual.casesApi, overview: vi.fn() },
    analysisApi: {
      ...actual.analysisApi,
      list: vi.fn(),
      version: vi.fn(),
      coverage: vi.fn(),
    },
    reviewWorkbenchApi: {
      links: vi.fn(),
      scan: vi.fn(),
      create: vi.fn(),
      update: vi.fn(),
      remove: vi.fn(),
    },
    searchApi: {
      ...actual.searchApi,
      readSource: vi.fn(),
    },
  };
});

vi.mock('react-router', async () => {
  const actual = await vi.importActual<typeof import('react-router')>('react-router');
  return { ...actual, useParams: () => ({ caseId: 'case-1' }) };
});

import {
  analysisApi,
  casesApi,
  reviewWorkbenchApi,
  searchApi,
} from '../api/endpoints';
import CaseReviewWorkbenchPage from './CaseReviewWorkbenchPage';

describe('CaseReviewWorkbenchPage · 左右分屏核对台', () => {
  beforeEach(() => {
    vi.mocked(casesApi.overview).mockResolvedValue({
      case_id: 'case-1',
      title: 'TEST-ONLY 核对案',
      archived_at: null,
      revision: 0,
    } as never);
    vi.mocked(analysisApi.list).mockResolvedValue({
      items: [
        {
          analysis_id: 'a1',
          title: '一审代理意见',
          revision: 0,
          current_version_id: 'av1',
          review_status: 'pending',
          created_at: '2026-12-01T00:00:00Z',
        },
      ],
      offset: 0,
      limit: 50,
      total: 1,
    } as never);
    vi.mocked(analysisApi.version).mockResolvedValue({
      version_id: 'av1',
      content: '被告应当支付货款 100,000.00 元。',
    } as never);
    vi.mocked(analysisApi.coverage).mockResolvedValue({
      ledger_id: 'l1',
      case_id: 'case-1',
      analysis_version_id: 'av1',
      actor: 'agent',
      created_at: '2026-12-01T00:00:00Z',
      full_count: 1,
      partial_count: 0,
      unread_count: 1,
      parse_error_count: 0,
      items: [
        {
          id: 'ci1',
          material_id: 'm1',
          material_title: '供货合同.pdf',
          file_version_id: 'fv1',
          read_scope: 'full',
          pages_read: [1, 2],
          total_pages: 2,
        },
      ],
    } as never);
    vi.mocked(searchApi.readSource).mockResolvedValue({
      text: '【供货合同第2页】价款共计 100,000.00 元',
      context_before: '',
      context_after: '',
      file_version_id: 'fv1',
      display_name: '供货合同.pdf',
      locator: { page: 2 },
    } as never);
    vi.mocked(reviewWorkbenchApi.links).mockResolvedValue({
      links: [
        {
          id: 'lk1',
          case_id: 'case-1',
          analysis_id: 'a1',
          anchor_text: '100,000.00',
          anchor_kind: 'number',
          char_start: 9,
          char_end: 19,
          source_ref: 'seg1',
          target_material_id: 'm1',
          target_file_version_id: 'fv1',
          target_material_title: '供货合同.pdf',
          page_no: 2,
          bbox: null,
          origin: 'program',
          status: 'pending',
          note: null,
          revision: 0,
        },
      ],
      pending_count: 1,
      confirmed_count: 0,
      rejected_count: 0,
    } as never);
    vi.mocked(reviewWorkbenchApi.update).mockResolvedValue({
      links: [],
      pending_count: 0,
      confirmed_count: 1,
      rejected_count: 0,
    } as never);
  });

  it('左侧点击高亮锚点联动右侧原文片段，支持确认并切换阅卷覆盖度底稿', async () => {
    render(
      <MemoryRouter>
        <CaseReviewWorkbenchPage />
      </MemoryRouter>,
    );

    const anchorBtn = await screen.findByRole('button', { name: '100,000.00' });
    fireEvent.click(anchorBtn);

    expect(await screen.findByText(/【供货合同第2页】价款共计 100,000\.00 元/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '确认一致' }));
    await waitFor(() => expect(reviewWorkbenchApi.update).toHaveBeenCalledWith(
      'case-1',
      'lk1',
      { expected_revision: 0, status: 'confirmed' },
    ));

    fireEvent.click(screen.getByRole('button', { name: '阅卷覆盖度底稿' }));
    const region = await screen.findByRole('region', { name: '阅卷覆盖度底稿' });
    expect(within(region).getByText('供货合同.pdf')).toBeTruthy();
    expect(within(region).getByText('全文已读')).toBeTruthy();
  });
});
