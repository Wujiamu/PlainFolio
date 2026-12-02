import { useCallback, useEffect, useState } from 'react';
import { describeError } from '../api/client';
import { claimsApi } from '../api/endpoints';
import type { ClaimExposureOutput, ScenarioKind } from '../api/endpoints';
import { formatCents } from './money';

const SCENARIO_LABELS: Record<ScenarioKind, string> = {
  conservative: '保守',
  baseline: '基准',
  optimistic: '乐观',
};

const ORDERED_KINDS: ScenarioKind[] = ['conservative', 'baseline', 'optimistic'];

function formatCurrencyAmount(cents: number, currency: string): string {
  return `${currency} ${formatCents(cents)}`;
}

export function ExposureRangeChart({
  caseId,
  readOnly,
}: {
  caseId: string;
  readOnly: boolean;
}) {
  const [exposure, setExposure] = useState<ClaimExposureOutput | null>(null);
  const [currency, setCurrency] = useState('CNY');
  const [kind, setKind] = useState<ScenarioKind>('baseline');
  const [ratePercent, setRatePercent] = useState('70');
  const [costYuan, setCostYuan] = useState('5000');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async (signal?: AbortSignal) => {
    setError('');
    try {
      const data = await claimsApi.exposure(caseId, signal);
      if (!signal?.aborted) setExposure(data);
    } catch (cause) {
      if (!signal?.aborted) setError(describeError(cause));
    }
  }, [caseId]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  async function submitScenario(event: React.FormEvent) {
    event.preventDefault();
    if (readOnly || busy) return;
    const pct = Number(ratePercent);
    const cost = Number(costYuan);
    if (!Number.isFinite(pct) || pct < 0 || pct > 100 || !Number.isFinite(cost) || cost < 0) {
      setError('胜诉/回款比例需在 0~100%，诉讼成本须为非负数字。');
      return;
    }
    const recoveryRateBps = Math.round(pct * 100);
    const litigationCostCents = Math.round(cost * 100);
    setBusy(true);
    setError('');
    try {
      const updated = await claimsApi.saveScenario(caseId, {
        scenario_kind: kind,
        currency: currency.trim().toUpperCase() || 'CNY',
        recovery_rate_bps: recoveryRateBps,
        litigation_cost_cents: litigationCostCents,
        note: null,
      });
      setExposure(updated);
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  async function removeScenario(scenarioId: string, expectedRevision: number) {
    if (readOnly || busy) return;
    setBusy(true);
    setError('');
    try {
      setExposure(await claimsApi.removeScenario(caseId, scenarioId, expectedRevision));
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  if (!exposure) {
    return error
      ? <p role="alert" className="claims-error">错误：{error}</p>
      : <p className="progress-loading">风险敞口测算加载中…</p>;
  }

  const buckets = Object.values(exposure.currencies);

  return (
    <section className="exposure-range-chart" aria-label="多情景风险敞口区间">
      <header className="progress-review-head">
        <h2>多情景净敞口区间（保守 / 基准 / 乐观）</h2>
        <p className="muted">全程整数分计算，不同币种独立展示，不混币种加总。</p>
      </header>
      {error ? <p role="alert" className="claims-error">错误：{error}</p> : null}

      <form className="scenario-form" onSubmit={(event) => void submitScenario(event)}>
        <label htmlFor="sc-currency">币种
          <input
            id="sc-currency"
            value={currency}
            disabled={readOnly || busy}
            onChange={(event) => setCurrency(event.target.value)}
            required
          />
        </label>
        <label htmlFor="sc-kind">情景档位
          <select
            id="sc-kind"
            value={kind}
            disabled={readOnly || busy}
            onChange={(event) => setKind(event.target.value as ScenarioKind)}
          >
            {ORDERED_KINDS.map((k) => (
              <option key={k} value={k}>{SCENARIO_LABELS[k]}</option>
            ))}
          </select>
        </label>
        <label htmlFor="sc-rate">预计回款/支持比例（%）
          <input
            id="sc-rate"
            type="number"
            min="0"
            max="100"
            step="0.01"
            value={ratePercent}
            disabled={readOnly || busy}
            onChange={(event) => setRatePercent(event.target.value)}
            required
          />
        </label>
        <label htmlFor="sc-cost">扣除诉讼成本（元）
          <input
            id="sc-cost"
            type="number"
            min="0"
            step="0.01"
            value={costYuan}
            disabled={readOnly || busy}
            onChange={(event) => setCostYuan(event.target.value)}
            required
          />
        </label>
        <button type="submit" disabled={readOnly || busy}>
          保存情景参数
        </button>
      </form>

      {buckets.length === 0 ? (
        <p className="muted">当前暂无可测算的诉请币种或情景配置。</p>
      ) : (
        <div className="exposure-currency-list">
          {buckets.map((bucket) => (
            <article key={bucket.currency} className="exposure-currency-card">
              <h3>
                {bucket.currency} · 计入总计口径金额 {formatCurrencyAmount(bucket.gross_cents, bucket.currency)}
              </h3>
              <p>
                净敞口区间：
                <strong>
                  {formatCurrencyAmount(bucket.min_net_cents, bucket.currency)} ~ {formatCurrencyAmount(bucket.max_net_cents, bucket.currency)}
                </strong>
              </p>
              <ul>
                {ORDERED_KINDS.map((k) => {
                  const tier = bucket.tiers[k];
                  if (!tier) return null;
                  const ratioPct = (tier.cost_ratio_bps / 100).toFixed(2);
                  const savedScenario = exposure.scenarios.find(
                    (s) => s.currency === bucket.currency && s.scenario_kind === k,
                  );
                  return (
                    <li key={k}>
                      <strong>{SCENARIO_LABELS[k]}</strong>：
                      预计支持 {formatCurrencyAmount(tier.expected_gross_cents, bucket.currency)}
                      （{(tier.recovery_rate_bps / 100).toFixed(2)}%）
                      － 成本 {formatCurrencyAmount(tier.litigation_cost_cents, bucket.currency)}
                      （占诉请 {ratioPct}%）
                      ＝ 净额 <strong>{formatCurrencyAmount(tier.net_cents, bucket.currency)}</strong>
                      {savedScenario ? (
                        <button
                          type="button"
                          disabled={readOnly || busy}
                          onClick={() => void removeScenario(savedScenario.id, savedScenario.revision)}
                        >
                          删除档位
                        </button>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
