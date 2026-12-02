/**
 * 资金流向专项视图（P2-H2 / TP-2.4B）：
 * - 分币种展示有向资金流，线宽按金额缩放，绝不跨币种混算；
 * - 高亮回流闭环与无金额边；
 * - 支持点选关系边跳转审阅及导出专项 SVG/PNG 与触发 D1 审阅导出。
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { describeError } from '../api/client';
import { graphApi } from '../api/endpoints';
import type { FundFlowAnalysisOut } from '../api/endpoints';
import { buildFundFlowSvg, downloadPngFile, downloadSvgFile, exportFileName } from './exportSvg';
import type { GraphSnapshot } from './types';

function formatYuan(cents: number): string {
  return (cents / 100).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export function FundFlowView({
  caseId,
  graphId,
  graphTitle,
  ws,
  initialAnalysis,
  onSelectRelation,
  onOpenExportDialog,
  onLocalError,
}: {
  caseId?: string;
  graphId: string;
  graphTitle: string;
  ws: GraphSnapshot;
  initialAnalysis?: FundFlowAnalysisOut;
  onSelectRelation: (relationId: string) => void;
  onOpenExportDialog?: (format: 'svg' | 'png') => void;
  onLocalError?: (msg: string) => void;
}) {
  const [data, setData] = useState<FundFlowAnalysisOut | null>(initialAnalysis ?? null);
  const [loading, setLoading] = useState(!initialAnalysis && Boolean(caseId));
  const [error, setError] = useState('');
  const [selectedCurrency, setSelectedCurrency] = useState('');

  const load = useCallback(async (signal?: AbortSignal) => {
    if (initialAnalysis) {
      setData(initialAnalysis);
      return;
    }
    if (!caseId) return;
    setLoading(true);
    setError('');
    try {
      const out = await graphApi.fundFlows(caseId, graphId, signal);
      if (signal?.aborted) return;
      setData(out);
    } catch (cause: unknown) {
      if (!signal?.aborted) setError(describeError(cause));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [caseId, graphId, initialAnalysis]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const currencyCodes = useMemo(() => Object.keys(data?.currencies ?? {}).sort(), [data]);
  const activeCurrency = useMemo(() => {
    if (selectedCurrency && currencyCodes.includes(selectedCurrency)) return selectedCurrency;
    return currencyCodes[0] ?? '';
  }, [currencyCodes, selectedCurrency]);

  const bucket = activeCurrency && data ? data.currencies[activeCurrency] : null;
  const entityNames = useMemo(() => {
    const map: Record<string, string> = { ...(data?.entity_names ?? {}) };
    for (const ent of ws.entities) {
      if (!map[ent.id]) map[ent.id] = ent.name;
    }
    return map;
  }, [data, ws.entities]);

  const cycleEdgeKeys = useMemo(() => {
    const keys = new Set<string>();
    for (const cycle of bucket?.cycles ?? []) {
      for (let i = 0; i < cycle.path.length - 1; i += 1) {
        keys.add(`${cycle.path[i]}->${cycle.path[i + 1]}`);
      }
    }
    return keys;
  }, [bucket]);

  const svgOutput = useMemo(() => {
    if (!bucket || !activeCurrency) return null;
    return buildFundFlowSvg({
      title: graphTitle,
      caseTitle: ws.case_title,
      currency: activeCurrency,
      bucket,
      entityNames,
      cycleEdgeKeys,
    });
  }, [bucket, activeCurrency, graphTitle, ws.case_title, entityNames, cycleEdgeKeys]);

  if (loading && !data) {
    return <p className="muted" style={{ padding: 16 }}>正在聚合各币种资金流向…</p>;
  }
  if (error) {
    return (
      <div className="graph-error-inline" role="alert" style={{ padding: 16 }}>
        资金流向加载失败：{error}{' '}
        <button type="button" onClick={() => void load()}>重试</button>
      </div>
    );
  }
  if (!data || currencyCodes.length === 0 || !bucket) {
    return (
      <section aria-label="资金流向专项视图" style={{ padding: 16 }}>
        <p className="muted">本图暂无非排除的资金流向（fund_flow）关系边。</p>
      </section>
    );
  }

  return (
    <section aria-label="资金流向专项视图" style={{ padding: 16, display: 'grid', gap: 14 }}>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center', justifyContent: 'space-between' }}>
        <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
          <span className="muted" style={{ fontSize: 12 }}>币种（分币种独立统计，不混算）：</span>
          {currencyCodes.map((code) => (
            <button
              key={code}
              type="button"
              aria-pressed={code === activeCurrency}
              onClick={() => setSelectedCurrency(code)}
              style={{
                fontWeight: code === activeCurrency ? 700 : 400,
              }}
            >
              {code === 'unknown_currency' ? '未标注币种' : code}
            </button>
          ))}
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          {svgOutput ? (
            <>
              <button
                type="button"
                onClick={() => downloadSvgFile(exportFileName(`${graphTitle}-资金流向-${activeCurrency}`, 'svg'), svgOutput.svg)}
              >
                导出流向 SVG
              </button>
              <button
                type="button"
                onClick={() => {
                  void downloadPngFile(
                    exportFileName(`${graphTitle}-资金流向-${activeCurrency}`, 'png'),
                    svgOutput.svg,
                    svgOutput.width,
                    svgOutput.height,
                  ).catch((err: unknown) => onLocalError?.(describeError(err)));
                }}
              >
                导出流向 PNG
              </button>
            </>
          ) : null}
          {onOpenExportDialog ? (
            <button type="button" onClick={() => onOpenExportDialog('svg')}>
              合规审阅导出（D1）
            </button>
          ) : null}
        </div>
      </div>

      {bucket.cycles.length > 0 ? (
        <div role="status" style={{ padding: '8px 12px', border: '1px solid #d98276', background: '#fdecea', borderRadius: 6, fontSize: 13 }}>
          <strong>检测到 {bucket.cycles.length} 条资金回流环：</strong>
          {bucket.cycles.map((c, idx) => (
            <span key={idx} style={{ marginRight: 12 }}>
              {c.path.map((id) => entityNames[id] ?? id).join(' → ')}（最小环路边 {formatYuan(c.min_edge_cents)}）
            </span>
          ))}
        </div>
      ) : null}

      {bucket.unpriced_edge_ids.length > 0 ? (
        <p className="muted" style={{ margin: 0, fontSize: 12 }}>
          提示：有 {bucket.unpriced_edge_ids.length} 条资金流向边未填写金额（amount_cents），不计入流入/流出总额。
        </p>
      ) : null}

      {svgOutput ? (
        <div
          aria-label="资金流向有向图"
          style={{ border: '1px solid var(--line)', borderRadius: 8, background: '#fff', overflow: 'auto', padding: 8 }}
          dangerouslySetInnerHTML={{ __html: svgOutput.svg }}
        />
      ) : null}

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))', gap: 12 }}>
        <div>
          <h3 style={{ margin: '0 0 8px', fontSize: 14 }}>净流向明细</h3>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
            <thead>
              <tr>
                <th align="left">付款方</th>
                <th align="left">收款方</th>
                <th align="right">累计金额</th>
                <th align="right">笔数</th>
                <th align="left">状态</th>
              </tr>
            </thead>
            <tbody>
              {bucket.flows.map((flow) => {
                const isCycle = cycleEdgeKeys.has(`${flow.from_id}->${flow.to_id}`);
                const primaryRelId = flow.edge_ids[0];
                return (
                  <tr key={`${flow.from_id}-${flow.to_id}`}>
                    <td>{entityNames[flow.from_id] ?? flow.from_id}</td>
                    <td>{entityNames[flow.to_id] ?? flow.to_id}</td>
                    <td align="right">{formatYuan(flow.total_cents)}</td>
                    <td align="right">{flow.count}</td>
                    <td>
                      {isCycle ? <span style={{ color: '#b3261e', marginRight: 6 }}>回流环</span> : null}
                      {primaryRelId ? (
                        <button type="button" onClick={() => onSelectRelation(primaryRelId)}>
                          定位出处
                        </button>
                      ) : null}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        <div>
          <h3 style={{ margin: '0 0 8px', fontSize: 14 }}>主体净额平衡</h3>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
            <thead>
              <tr>
                <th align="left">主体</th>
                <th align="right">流入</th>
                <th align="right">流出</th>
                <th align="right">净额</th>
              </tr>
            </thead>
            <tbody>
              {bucket.entity_balances.map((bal) => (
                <tr key={bal.entity_id}>
                  <td>{entityNames[bal.entity_id] ?? bal.entity_id}</td>
                  <td align="right">{formatYuan(bal.inflow_cents)}</td>
                  <td align="right">{formatYuan(bal.outflow_cents)}</td>
                  <td align="right" style={{ color: bal.net_cents >= 0 ? '#2f5d50' : '#b3261e', fontWeight: 600 }}>
                    {bal.net_cents >= 0 ? '+' : ''}{formatYuan(bal.net_cents)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}
