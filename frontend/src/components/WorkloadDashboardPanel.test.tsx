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
      dashboardWorkload: vi.fn(),
    },
  };
});

import { casesApi } from '../api/endpoints';
import { WorkloadDashboardPanel } from './WorkloadDashboardPanel';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('WorkloadDashboardPanel', () => {
  it('默认折叠不发请求，展开后请求工时与期限月历并标出同日扎堆警告', async () => {
    vi.mocked(casesApi.dashboardWorkload).mockResolvedValue({
      by_case: [
        { case_id: 'case-1', case_title: '民间借贷案', total_hours: '5.50', entry_count: 3 },
      ],
      by_month: [
        { month: '2026-12', total_hours: '5.50', entry_count: 3 },
      ],
      calendar_days: [
        {
          date: '2026-12-15',
          count: 2,
          crowded: true,
          items: [
            { case_id: 'case-1', case_title: '民间借贷案', label: '开庭' },
            { case_id: 'case-2', case_title: '买卖合同案', label: '举证截止' },
          ],
        },
      ],
    });

    render(<MemoryRouter><WorkloadDashboardPanel /></MemoryRouter>);
    expect(casesApi.dashboardWorkload).not.toHaveBeenCalled();

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: '展开负荷月历' }));

    await waitFor(() => {
      expect(casesApi.dashboardWorkload).toHaveBeenCalledTimes(1);
    });
    expect((await screen.findAllByText('5.50h（3 笔）')).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('扎堆 2 项')).toBeTruthy();
    expect(screen.getByText('民间借贷案：开庭')).toBeTruthy();
  });
});
