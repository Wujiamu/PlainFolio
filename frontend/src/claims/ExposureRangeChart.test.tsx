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

import { claimsApi } from '../api/endpoints';
import { ExposureRangeChart } from './ExposureRangeChart';

describe('ExposureRangeChart · 风险敞口区间', () => {
  beforeEach(() => {
    vi.mocked(claimsApi.exposure).mockReset();
    vi.mocked(claimsApi.saveScenario).mockReset();
  });

  it('分币种独立展示三档净敞口区间与诉讼成本扣除，并支持保存整数分/bps情景', async () => {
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
  });
});
