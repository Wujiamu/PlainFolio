import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { buildGraphFixture } from './fixtures';
import { FundFlowView } from './FundFlowView';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('FundFlowView', () => {
  it('按币种切换独立渲染资金流向、回流环提示与定位出处回调', async () => {
    const exec = buildGraphFixture();
    const ws = exec.getSnapshot();
    const onSelectRelation = vi.fn();
    const onOpenExportDialog = vi.fn();

    render(
      <FundFlowView
        graphId={ws.graphs[0].id}
        graphTitle="资金往来专项图"
        ws={ws}
        onSelectRelation={onSelectRelation}
        onOpenExportDialog={onOpenExportDialog}
        initialAnalysis={{
          total_included_edges: 4,
          entity_names: {
            e1: '甲公司',
            e2: '乙公司',
            e3: '丙公司',
          },
          currencies: {
            CNY: {
              flows: [
                { from_id: 'e1', to_id: 'e2', total_cents: 100000, edge_ids: ['rel-cny-1'], count: 1 },
                { from_id: 'e2', to_id: 'e3', total_cents: 80000, edge_ids: ['rel-cny-2'], count: 1 },
                { from_id: 'e3', to_id: 'e1', total_cents: 50000, edge_ids: ['rel-cny-3'], count: 1 },
              ],
              entity_balances: [
                { entity_id: 'e1', inflow_cents: 50000, outflow_cents: 100000, net_cents: -50000 },
                { entity_id: 'e2', inflow_cents: 100000, outflow_cents: 80000, net_cents: 20000 },
                { entity_id: 'e3', inflow_cents: 80000, outflow_cents: 50000, net_cents: 30000 },
              ],
              cycles: [{ path: ['e1', 'e2', 'e3', 'e1'], min_edge_cents: 50000 }],
              unpriced_edge_ids: [],
            },
            USD: {
              flows: [
                { from_id: 'e1', to_id: 'e2', total_cents: 20000, edge_ids: ['rel-usd-1'], count: 1 },
              ],
              entity_balances: [
                { entity_id: 'e1', inflow_cents: 0, outflow_cents: 20000, net_cents: -20000 },
                { entity_id: 'e2', inflow_cents: 20000, outflow_cents: 0, net_cents: 20000 },
              ],
              cycles: [],
              unpriced_edge_ids: ['rel-usd-unpriced'],
            },
          },
        }}
      />,
    );

    expect(screen.getByText(/检测到 1 条资金回流环/)).toBeTruthy();
    expect(screen.getByLabelText('资金流向有向图').innerHTML).toContain('<svg');

    const user = userEvent.setup();
    await user.click(screen.getAllByRole('button', { name: '定位出处' })[0]);
    expect(onSelectRelation).toHaveBeenCalledWith('rel-cny-1');

    await user.click(screen.getByRole('button', { name: '合规审阅导出（D1）' }));
    expect(onOpenExportDialog).toHaveBeenCalledWith('svg');

    await user.click(screen.getByRole('button', { name: 'USD' }));
    expect(screen.queryByText(/检测到 1 条资金回流环/)).toBeNull();
    expect(screen.getByText(/1 条资金流向边未填写金额/)).toBeTruthy();
  });
});
