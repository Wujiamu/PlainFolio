/**
 * 案件概览「期限与计划」：由进度节点同步的期限在网页上只读展示（由进度节点
 * 驱动改名/改期/删除），手工期限仍可编辑；保存时原样回传自动条目的 node_id，
 * 服务端据此保留关联（TEST-ONLY 合成响应，无后端）。
 */
import { render, screen, cleanup } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api/endpoints', async () => {
  const actual = await vi.importActual<typeof import('../api/endpoints')>('../api/endpoints');
  return {
    ...actual,
    casesApi: {
      ...actual.casesApi,
      updateMetadata: vi.fn(),
      schedule: vi.fn(),
    },
  };
});

import { casesApi } from '../api/endpoints';
import type { CaseOverview } from '../api/endpoints';
import { CaseOverviewPanel } from './CaseOverview';

const schedule = vi.mocked(casesApi.schedule);

function overview(overrides: Partial<CaseOverview>): CaseOverview {
  return {
    case_id: 'case-1',
    title: 'TEST-ONLY 甲案',
    description: null,
    case_number: null,
    plaintiff: null,
    defendant: null,
    work_status: 'normal',
    revision: 3,
    created_at: '2026-11-01T02:00:00Z',
    archived_at: null,
    stage: null,
    next_action: null,
    deadlines: [],
    active_stage: null,
    active_stages: [],
    pending_work: [],
    ...overrides,
  };
}

const AUTO = { title: 'TEST-ONLY 开庭', due: '2026-12-22', kind: 'internal' as const,
  completed: false, node_id: 'node-1', hidden: false };
const MANUAL = { title: 'TEST-ONLY 手工期限', due: '2026-12-01', kind: 'external' as const,
  completed: false, node_id: null, hidden: false };

function renderPanel(item: CaseOverview = overview({ deadlines: [AUTO, MANUAL] })) {
  return render(<MemoryRouter>
    <CaseOverviewPanel item={item} onSaved={() => {}} onReload={() => {}} />
  </MemoryRouter>);
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('CaseOverviewPanel 期限来源区分', () => {
  it('自动期限标注「由进度节点同步」且不可就地编辑或移除，手工期限仍可编辑', () => {
    renderPanel();
    expect(screen.getByText('由进度节点同步')).toBeTruthy();
    expect(screen.getByText('TEST-ONLY 开庭')).toBeTruthy();
    // 只有手工条目有可编辑输入与「移除」按钮
    expect(screen.getAllByLabelText('事项')).toHaveLength(1);
    expect(screen.getAllByRole('button', { name: '移除' })).toHaveLength(1);
    expect((screen.getByLabelText('事项') as HTMLInputElement).value).toBe('TEST-ONLY 手工期限');
  });

  it('保存时自动条目原样保留 node_id，手工条目无关联', async () => {
    schedule.mockResolvedValue(overview({ deadlines: [AUTO, MANUAL] }));
    renderPanel();
    const title = screen.getByLabelText('事项');
    await userEvent.type(title, '（改）');
    await userEvent.click(screen.getByRole('button', { name: '保存办理信息' }));
    expect(schedule).toHaveBeenCalledTimes(1);
    const sent = schedule.mock.calls[0][1] as { deadlines: typeof AUTO[] };
    expect(sent.deadlines).toEqual([
      expect.objectContaining({ node_id: 'node-1', title: 'TEST-ONLY 开庭' }),
      expect.objectContaining({ node_id: null, title: 'TEST-ONLY 手工期限（改）' }),
    ]);
  });
});
