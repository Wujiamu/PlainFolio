import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api/endpoints', async () => {
  const actual = await vi.importActual<typeof import('../api/endpoints')>('../api/endpoints');
  return {
    ...actual,
    claimsApi: {
      ...actual.claimsApi,
      exposure: vi.fn(),
      saveScenario: vi.fn(),
      removeScenario: vi.fn(),
    },
  };
});

import { ApiError } from '../api/client';
import { claimsApi } from '../api/endpoints';
import { ExposureRangeChart } from './ExposureRangeChart';

describe('ExposureRangeChart · 风险敞口区间', () => {
  beforeEach(() => {
    vi.mocked(claimsApi.exposure).mockReset();
    vi.mocked(claimsApi.saveScenario).mockReset();
    vi.mocked(claimsApi.removeScenario).mockReset();
  });

  it('分币种独立展示三档净敞口区间与诉讼成本扣除，首建不带 id/revision/note', async () => {
    const out = {
      currencies: {
        CNY: {
          currency: 'CNY',
          gross_cents: 1_000_000,
          tiers: {
            conservative: {
              scenario_kind: 'conservative',
              gross_cents: 1_000_000,
              recovery_rate_bps: 5000,
              expected_gross_cents: 500_000,
              litigation_cost_cents: 100_000,
              net_cents: 400_000,
              cost_ratio_bps: 1000,
              note: null,
            },
            optimistic: {
              scenario_kind: 'optimistic',
              gross_cents: 1_000_000,
              recovery_rate_bps: 9000,
              expected_gross_cents: 900_000,
              litigation_cost_cents: 100_000,
              net_cents: 800_000,
              cost_ratio_bps: 1000,
              note: null,
            },
          },
          min_net_cents: 400_000,
          max_net_cents: 800_000,
        },
      },
      scenarios: [],
    };
    vi.mocked(claimsApi.exposure).mockResolvedValue(out as never);
    vi.mocked(claimsApi.saveScenario).mockResolvedValue(out as never);

    render(<ExposureRangeChart caseId="case-1" readOnly={false} />);

    expect(await screen.findByText(/CNY 4,000\.00 ~ CNY 8,000\.00/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '保存情景参数' }));
    await waitFor(() => expect(claimsApi.saveScenario).toHaveBeenCalledWith(
      'case-1',
      expect.objectContaining({
        scenario_kind: 'baseline',
        currency: 'CNY',
        recovery_rate_bps: 7000,
        litigation_cost_cents: 500000,
      }),
    ));
    const body = vi.mocked(claimsApi.saveScenario).mock.calls[0][1] as Record<string, unknown>;
    expect(body).not.toHaveProperty('scenario_id');
    expect(body).not.toHaveProperty('expected_revision');
    // 省略 note：更新保留原备注，首建默认无备注，绝不显式清空。
    expect(body).not.toHaveProperty('note');
  });

  it('已保存情景按同一对象的 id+revision 更新，并回填该对象的值', async () => {
    const out = {
      currencies: {},
      scenarios: [
        {
          id: 'sc-1',
          case_id: 'case-1',
          scenario_kind: 'baseline',
          currency: 'CNY',
          recovery_rate_bps: 6500,
          litigation_cost_cents: 123_400,
          note: '保留的备注',
          revision: 4,
        },
      ],
    };
    vi.mocked(claimsApi.exposure).mockResolvedValue(out as never);
    vi.mocked(claimsApi.saveScenario).mockResolvedValue(out as never);

    render(<ExposureRangeChart caseId="case-1" readOnly={false} />);

    // 表单回填当前选中对象的已保存值，而不是默认 70/5000。
    await screen.findByDisplayValue('65');
    expect(screen.getByDisplayValue('1234')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '保存情景参数' }));
    await waitFor(() => expect(claimsApi.saveScenario).toHaveBeenCalledWith(
      'case-1',
      expect.objectContaining({
        scenario_id: 'sc-1',
        expected_revision: 4,
        recovery_rate_bps: 6500,
        litigation_cost_cents: 123_400,
      }),
    ));
  });

  it('接近 JS 安全整数上界的成本不因浮点乘法少一分', async () => {
    vi.mocked(claimsApi.exposure).mockResolvedValue({ currencies: {}, scenarios: [] } as never);
    vi.mocked(claimsApi.saveScenario).mockResolvedValue({ currencies: {}, scenarios: [] } as never);

    render(<ExposureRangeChart caseId="case-1" readOnly={false} />);
    await screen.findByRole('button', { name: '保存情景参数' });

    const cost = screen.getByLabelText(/扣除诉讼成本/) as HTMLInputElement;
    // 90071992547409.82 元 = 9007199254740982 分（小于 2^53-1）。
    fireEvent.change(cost, { target: { value: '90071992547409.82' } });
    fireEvent.click(screen.getByRole('button', { name: '保存情景参数' }));

    await waitFor(() => expect(claimsApi.saveScenario).toHaveBeenCalled());
    const body = vi.mocked(claimsApi.saveScenario).mock.calls[0][1] as Record<string, unknown>;
    expect(body.litigation_cost_cents).toBe(9007199254740982);
  });

  it('冲突后只刷新快照供核对，不自动用新 revision 重放旧值', async () => {
    const out = { currencies: {}, scenarios: [] };
    vi.mocked(claimsApi.exposure).mockResolvedValue(out as never);
    vi.mocked(claimsApi.saveScenario).mockRejectedValue(
      new ApiError(409, {
        code: 'conflict',
        message: '冲突',
        details: {},
        request_id: 'req-1',
      }),
    );

    render(<ExposureRangeChart caseId="case-1" readOnly={false} />);

    await screen.findByRole('button', { name: '保存情景参数' });
    fireEvent.click(screen.getByRole('button', { name: '保存情景参数' }));

    await waitFor(() => expect(screen.getByRole('alert')).toBeTruthy());
    // 挂载一次 + 冲突后刷新一次；绝不自动二次提交。
    await waitFor(() => expect(claimsApi.exposure).toHaveBeenCalledTimes(2));
    expect(claimsApi.saveScenario).toHaveBeenCalledTimes(1);
  });
});
