import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api/endpoints', async () => {
  const actual = await vi.importActual<typeof import('../api/endpoints')>('../api/endpoints');
  return {
    ...actual,
    graphApi: { ...actual.graphApi, fundFlows: vi.fn() },
  };
});

import { graphApi } from '../api/endpoints';
import type { FundFlowAnalysisOut } from '../api/endpoints';
import { buildGraphFixture } from './fixtures';
import { FundFlowView } from './FundFlowView';

const fundFlowsMock = vi.mocked(graphApi.fundFlows);

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (cause: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

function flowOut(amountCents: number, edgeId: string): FundFlowAnalysisOut {
  return {
    total_included_edges: 1,
    entity_names: { e1: '甲公司', e2: '乙公司' },
    currencies: {
      CNY: {
        flows: [{ from_id: 'e1', to_id: 'e2', total_cents: amountCents, edge_ids: [edgeId], count: 1 }],
        entity_balances: [
          { entity_id: 'e1', inflow_cents: 0, outflow_cents: amountCents, net_cents: -amountCents },
          { entity_id: 'e2', inflow_cents: amountCents, outflow_cents: 0, net_cents: amountCents },
        ],
        cycles: [],
        unpriced_edge_ids: [],
      },
    },
  };
}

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
    expect(onOpenExportDialog).toHaveBeenCalledWith('CNY');

    await user.click(screen.getByRole('button', { name: 'USD' }));
    expect(screen.queryByText(/检测到 1 条资金回流环/)).toBeNull();
    expect(screen.getByText(/1 条资金流向边未填写金额/)).toBeTruthy();
  });

  it('A→B 未完成时 B 不显示 A 的金额与导出入口，旧响应不覆盖 B', async () => {
    const exec = buildGraphFixture();
    const ws = exec.getSnapshot();
    const graphA = ws.graphs[0];
    const graphB = ws.graphs[1];
    const slowA = deferred<FundFlowAnalysisOut>();
    const slowB = deferred<FundFlowAnalysisOut>();
    fundFlowsMock.mockImplementation((_caseId, graphId) => (
      graphId === graphA.id ? slowA.promise : slowB.promise
    ));

    const { rerender } = render(
      <FundFlowView
        caseId="case-flow-1"
        graphId={graphA.id}
        graphTitle="图 A"
        ws={ws}
        onSelectRelation={vi.fn()}
        onOpenExportDialog={vi.fn()}
      />,
    );

    await act(async () => { slowA.resolve(flowOut(100_000, 'rel-a')); });
    expect(screen.getAllByText('1,000.00').length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: '导出流向 SVG' })).toBeTruthy();

    // A→B：B 未返回前，A 的金额、明细与导出按钮必须立即消失。
    rerender(
      <FundFlowView
        caseId="case-flow-1"
        graphId={graphB.id}
        graphTitle="图 B"
        ws={ws}
        onSelectRelation={vi.fn()}
        onOpenExportDialog={vi.fn()}
      />,
    );
    expect(screen.queryAllByText('1,000.00')).toHaveLength(0);
    expect(screen.queryByRole('button', { name: '导出流向 SVG' })).toBeNull();
    expect(screen.getByText('正在聚合各币种资金流向…')).toBeTruthy();

    await act(async () => { slowB.resolve(flowOut(200_000, 'rel-b')); });
    expect((await screen.findAllByText('2,000.00')).length).toBeGreaterThan(0);
    expect(screen.queryAllByText('1,000.00')).toHaveLength(0);
  });

  it('B 失败后重试再次发起请求并显示 B 结果', async () => {
    const exec = buildGraphFixture();
    const ws = exec.getSnapshot();
    const graphA = ws.graphs[0];
    const graphB = ws.graphs[1];
    const slowA = deferred<FundFlowAnalysisOut>();
    fundFlowsMock.mockImplementationOnce(() => slowA.promise);
    fundFlowsMock.mockRejectedValueOnce(new Error('网络中断'));
    fundFlowsMock.mockResolvedValueOnce(flowOut(300_000, 'rel-b'));

    const user = userEvent.setup();
    const { rerender } = render(
      <FundFlowView
        caseId="case-flow-1"
        graphId={graphA.id}
        graphTitle="图 A"
        ws={ws}
        onSelectRelation={vi.fn()}
      />,
    );
    rerender(
      <FundFlowView
        caseId="case-flow-1"
        graphId={graphB.id}
        graphTitle="图 B"
        ws={ws}
        onSelectRelation={vi.fn()}
      />,
    );

    await user.click(await screen.findByRole('button', { name: '重试' }));
    await waitFor(() => {
      expect(screen.getAllByText('3,000.00').length).toBeGreaterThan(0);
    });
    expect(fundFlowsMock).toHaveBeenLastCalledWith('case-flow-1', graphB.id, expect.any(AbortSignal));
    expect(screen.queryByText(/资金流向加载失败/)).toBeNull();
  });

  it('A 的迟到响应不写入 B', async () => {
    const exec = buildGraphFixture();
    const ws = exec.getSnapshot();
    const graphA = ws.graphs[0];
    const graphB = ws.graphs[1];
    const slowA = deferred<FundFlowAnalysisOut>();
    fundFlowsMock.mockImplementationOnce(() => slowA.promise);
    fundFlowsMock.mockResolvedValueOnce({
      total_included_edges: 0, entity_names: {}, currencies: {},
    });

    const { rerender } = render(
      <FundFlowView
        caseId="case-flow-1"
        graphId={graphA.id}
        graphTitle="图 A"
        ws={ws}
        onSelectRelation={vi.fn()}
      />,
    );
    rerender(
      <FundFlowView
        caseId="case-flow-1"
        graphId={graphB.id}
        graphTitle="图 B"
        ws={ws}
        onSelectRelation={vi.fn()}
      />,
    );
    // B 没有流量数据，直接显示空态；A 的响应随后到达也必须被丢弃。
    expect(await screen.findByText(/本图暂无非排除的资金流向/)).toBeTruthy();
    await act(async () => { slowA.resolve(flowOut(100_000, 'rel-a')); });
    expect(screen.queryAllByText('1,000.00')).toHaveLength(0);
    expect(screen.getByText(/本图暂无非排除的资金流向/)).toBeTruthy();
  });
});
