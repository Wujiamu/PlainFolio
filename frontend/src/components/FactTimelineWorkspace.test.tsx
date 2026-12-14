import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api/endpoints', async () => {
  const actual = await vi.importActual<typeof import('../api/endpoints')>('../api/endpoints');
  return {
    ...actual,
    factEventsApi: {
      list: vi.fn(),
      create: vi.fn(),
      update: vi.fn(),
      remove: vi.fn(),
    },
  };
});

import { factEventsApi } from '../api/endpoints';
import { FactTimelineWorkspace } from './FactTimelineWorkspace';

describe('FactTimelineWorkspace · 多轨案件事实时间线', () => {
  beforeEach(() => {
    vi.mocked(factEventsApi.list).mockReset();
    vi.mocked(factEventsApi.create).mockReset();
    vi.mocked(factEventsApi.update).mockReset();
    vi.mocked(factEventsApi.remove).mockReset();
  });

  it('pending 事件可人工确认/驳回，带 revision CAS 且确认后 confirmed-only 可回显', async () => {
    const pending = {
      id: 'e2', case_id: 'case-1', track: 'fund', occurred_on: '2026-10-03',
      title: 'Agent 识别转账', summary: null, amount_cents: null, currency: null,
      material_id: null, source_ref: 'seg:seg-9', actor: 'agent', review_state: 'pending',
      revision: 3, removed_at: null, created_at: '2026-10-03T00:00:00Z',
      updated_at: '2026-10-03T00:00:00Z',
    };
    vi.mocked(factEventsApi.list)
      .mockResolvedValueOnce({ events: [pending], date_candidates: [] } as never)
      .mockResolvedValue({
        events: [{ ...pending, review_state: 'confirmed', revision: 4 }],
        date_candidates: [],
      } as never);
    vi.mocked(factEventsApi.update).mockResolvedValue({} as never);

    render(<FactTimelineWorkspace caseId="case-1" readOnly={false} />);
    const confirm = await screen.findByRole('button', { name: '确认入轨' });
    fireEvent.click(confirm);
    await waitFor(() => expect(factEventsApi.update).toHaveBeenCalledWith(
      'case-1', 'e2', { expected_revision: 3, review_state: 'confirmed' },
    ));
    // 确认后列表刷新，勾选「仅显示已确认」仍能看到该事件。
    fireEvent.click(await screen.findByRole('checkbox', { name: /仅显示已确认/ }));
    expect(await screen.findByText('Agent 识别转账')).toBeTruthy();
  });

  it('归档只读时确认/驳回不可用', async () => {
    vi.mocked(factEventsApi.list).mockResolvedValue({
      events: [{
        id: 'e3', case_id: 'case-1', track: 'fund', occurred_on: '2026-10-03',
        title: 'Agent 待核', summary: null, amount_cents: null, currency: null,
        material_id: null, source_ref: null, actor: 'agent', review_state: 'pending',
        revision: 0, removed_at: null, created_at: '2026-10-03T00:00:00Z',
        updated_at: '2026-10-03T00:00:00Z',
      }],
      date_candidates: [],
    } as never);
    render(<FactTimelineWorkspace caseId="case-1" readOnly />);
    const confirm = await screen.findByRole('button', { name: '确认入轨' });
    expect((confirm as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole('button', { name: '驳回' }) as HTMLButtonElement).disabled)
      .toBe(true);
  });

  it('有 source_ref 的事件把出处交给上层（seg: 前缀由页面剥离）', async () => {
    const onSelectSourceRef = vi.fn();
    vi.mocked(factEventsApi.list).mockResolvedValue({
      events: [{
        id: 'e4', case_id: 'case-1', track: 'contract', occurred_on: '2026-10-01',
        title: '签署合同', summary: null, amount_cents: null, currency: null,
        material_id: 'mat-1', source_ref: 'seg:seg-7', actor: 'human',
        review_state: 'confirmed', revision: 0, removed_at: null,
        created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-01T00:00:00Z',
      }],
      date_candidates: [],
    } as never);
    render(<FactTimelineWorkspace caseId="case-1" readOnly={false}
      onSelectSourceRef={onSelectSourceRef} />);
    fireEvent.click(await screen.findByRole('button', { name: '查原文' }));
    expect(onSelectSourceRef).toHaveBeenCalledWith('seg:seg-7', 'mat-1');
  });

  it('渲染四泳道，支持手工入轨、日期候选一键入轨及对外口径过滤', async () => {
    vi.mocked(factEventsApi.list)
      .mockResolvedValueOnce({
        events: [
          {
            id: 'e1',
            case_id: 'case-1',
            track: 'contract',
            occurred_on: '2026-10-01',
            title: '签署供货合同',
            summary: null,
            amount_cents: null,
            currency: null,
            material_id: null,
            source_ref: null,
            actor: 'human',
            review_state: 'confirmed',
            revision: 0,
            removed_at: null,
            created_at: '2026-10-01T00:00:00Z',
            updated_at: '2026-10-01T00:00:00Z',
          },
          {
            id: 'e2',
            case_id: 'case-1',
            track: 'fund',
            occurred_on: '2026-10-03',
            title: 'Agent 识别转账',
            summary: null,
            amount_cents: 100000,
            currency: 'CNY',
            material_id: null,
            source_ref: null,
            actor: 'agent',
            review_state: 'pending',
            revision: 0,
            removed_at: null,
            created_at: '2026-10-03T00:00:00Z',
            updated_at: '2026-10-03T00:00:00Z',
          },
        ],
        date_candidates: [
          {
            segment_id: 'seg-1',
            material_id: 'mat-1',
            material_title: '催款函.pdf',
            raw_text: '2026年10月15日',
            normalized_date: '2026-10-15',
            source_ref: 'seg:seg-1',
          },
        ],
      } as never)
      .mockResolvedValue({ events: [], date_candidates: [] } as never);
    vi.mocked(factEventsApi.create).mockResolvedValue({} as never);

    render(<FactTimelineWorkspace caseId="case-1" readOnly={false} />);

    expect(await screen.findByText('签署供货合同')).toBeTruthy();
    expect(screen.getByText('Agent 识别转账')).toBeTruthy();
    expect(screen.getByRole('article', { name: '合同流' })).toBeTruthy();
    expect(screen.getByRole('article', { name: '资金流' })).toBeTruthy();
    expect(screen.getByRole('article', { name: '沟通催告' })).toBeTruthy();
    expect(screen.getByRole('article', { name: '程序节点' })).toBeTruthy();

    fireEvent.click(screen.getByRole('checkbox', { name: /仅显示已确认/ }));
    expect(screen.queryByText('Agent 识别转账')).toBeNull();
    expect(screen.getByText('签署供货合同')).toBeTruthy();

    const candSection = screen.getByRole('region', { name: '日期候选一键入轨' });
    fireEvent.click(within(candSection).getByRole('button', { name: '一键入轨' }));
    await waitFor(() => expect(factEventsApi.create).toHaveBeenCalledWith(
      'case-1',
      expect.objectContaining({
        occurred_on: '2026-10-15',
        material_id: 'mat-1',
        source_ref: 'seg:seg-1',
      }),
    ));
  });
});
