import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError, describeError } from '../api/client';
import { claimsApi } from '../api/endpoints';
import type { ClaimExposureOutput, ClaimScenarioOut, ScenarioKind } from '../api/endpoints';
import { formatCents, parseAmountToCents } from './money';

const SCENARIO_LABELS: Record<ScenarioKind, string> = {
  conservative: '保守',
  baseline: '基准',
  optimistic: '乐观',
};

const ORDERED_KINDS: ScenarioKind[] = ['conservative', 'baseline', 'optimistic'];

function formatCurrencyAmount(cents: number, currency: string): string {
  return `${currency} ${formatCents(cents)}`;
}

/**
 * 把「百分之一单位」的整数（基点、分）渲染成纯十进制字符串，供 number 输入框
 * 使用：整数除余，不经浮点，也不加千分位。6500 → "65"，123400 → "1234"，
 * 123456 → "1234.56"。往返 parseAmountToCents 精确无损。
 */
function formatHundredths(value: number): string {
  const negative = value < 0;
  const absolute = Math.abs(value);
  const whole = Math.floor(absolute / 100);
  const frac = absolute % 100;
  if (frac === 0) return `${negative ? '-' : ''}${whole}`;
  const fracText = String(frac).padStart(2, '0').replace(/0+$/, '');
  return `${negative ? '-' : ''}${whole}.${fracText}`;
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
  // 记录已回填的对象（id:revision）：只在切换到另一对象/新修订时回填，慢响应
  // 返回同一对象时不会覆盖用户正在输入的值。
  const filledKey = useRef<string>('');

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

  // 切换档位/币种时，用当前快照里同一对象的已保存值回填表单：提交时携带的
  // revision 与表单数值始终属于同一对象，不会拿 A 档旧值套 B 档的新 revision。
  useEffect(() => {
    if (!exposure) return;
    const normalized = currency.trim().toUpperCase() || 'CNY';
    const match = exposure.scenarios.find(
      (scenario: ClaimScenarioOut) =>
        scenario.currency === normalized && scenario.scenario_kind === kind,
    );
    const key = match ? `${match.id}:${match.revision}` : `new:${normalized}:${kind}`;
    if (key === filledKey.current) return;
    filledKey.current = key;
    // 仅命中已保存对象时回填：新对象保留用户正在输入的值（首建不会覆盖他人，
    // 服务端重复首建会 409），避免逐字输入币种时把已填比例/成本清回默认值。
    if (match) {
      setRatePercent(formatHundredths(match.recovery_rate_bps));
      setCostYuan(formatHundredths(match.litigation_cost_cents));
    }
  }, [exposure, kind, currency]);

  async function submitScenario(event: React.FormEvent) {
    event.preventDefault();
    if (readOnly || busy) return;
    // 全程整数：百分比两位小数 ×100 即基点，元 ×100 即分，均用字符串解析，
    // 不经过 Number 浮点，避免接近上界时少一分。
    const rateParsed = parseAmountToCents(ratePercent);
    const costParsed = parseAmountToCents(costYuan);
    if (!rateParsed.ok || !costParsed.ok) {
      setError('胜诉/回款比例需在 0~100%，诉讼成本须为非负数字，最多两位小数。');
      return;
    }
    const recoveryRateBps = rateParsed.cents;
    const litigationCostCents = costParsed.cents;
    if (recoveryRateBps > 10000) {
      setError('胜诉/回款比例需在 0~100%。');
      return;
    }
    const normalized = currency.trim().toUpperCase() || 'CNY';
    // 同一对象才有 revision：命中已保存情景才按 id+revision 更新，否则首建。
    const existing = exposure?.scenarios.find(
      (scenario: ClaimScenarioOut) =>
        scenario.currency === normalized && scenario.scenario_kind === kind,
    );
    // 省略 note：更新时服务端保留原备注，首建默认无备注，避免静默清空。
    const body = {
      scenario_kind: kind,
      currency: normalized,
      recovery_rate_bps: recoveryRateBps,
      litigation_cost_cents: litigationCostCents,
      ...(existing
        ? { scenario_id: existing.id, expected_revision: existing.revision }
        : {}),
    };
    setBusy(true);
    setError('');
    try {
      const updated = await claimsApi.saveScenario(caseId, body);
      setExposure(updated);
    } catch (cause) {
      setError(describeError(cause));
      if (cause instanceof ApiError && cause.status === 409) {
        // 冲突后只刷新服务端状态供核对，绝不自动用新 revision 重放旧值。
        try {
          setExposure(await claimsApi.exposure(caseId));
        } catch {
          // 保留上面的冲突提示。
        }
      }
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
