import { useEffect, useRef, useState } from 'react';
import { describeError } from '../api/client';
import { timeApi } from '../api/endpoints';
import type { RateCategoryOut } from '../api/endpoints';

export function RateSettingsDialog({
  open,
  title = '费率类别设置',
  requireDefaultNotice = false,
  rates,
  onClose,
  onSaved,
}: {
  open: boolean;
  title?: string;
  requireDefaultNotice?: boolean;
  rates: RateCategoryOut[];
  onClose: () => void;
  onSaved: (updated: RateCategoryOut[], continueExport: boolean) => void;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const composing = useRef(false);
  const [code, setCode] = useState('partner');
  const [label, setLabel] = useState('主办律师');
  const [currency, setCurrency] = useState('CNY');
  const [rateYuan, setRateYuan] = useState('2000');
  const [isDefault, setIsDefault] = useState(true);
  const [editingCode, setEditingCode] = useState<string | null>(null);
  const [position, setPosition] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const el = dialogRef.current;
    if (!el) return;
    if (open && !el.open) {
      el.showModal();
    } else if (!open && el.open) {
      el.close();
    }
  }, [open]);

  if (!open) return null;

  function loadForEdit(rate: RateCategoryOut) {
    setEditingCode(rate.code);
    setCode(rate.code);
    setLabel(rate.label);
    setCurrency(rate.currency);
    setRateYuan((rate.hourly_rate_cents / 100).toFixed(2));
    setIsDefault(rate.is_default);
    setPosition(rate.position);
    setError('');
  }

  function startNew() {
    setEditingCode(null);
    setCode('');
    setLabel('');
    setCurrency('CNY');
    setRateYuan('');
    setIsDefault(rates.length === 0);
    setPosition(rates.length);
    setError('');
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (composing.current || busy) return;
    const trimmedCode = code.trim();
    const trimmedLabel = label.trim();
    const normalizedCurrency = currency.trim().toUpperCase();
    const parsedYuan = Number(rateYuan);
    if (!trimmedCode || !trimmedLabel || !normalizedCurrency
        || !Number.isFinite(parsedYuan) || parsedYuan < 0) {
      setError('请填写有效的费率编码、名称、币种与小时费率（非负数字）。');
      return;
    }
    // 新建表单不允许用已存在编码静默覆盖；改名走上方“编辑”加载真实值。
    if (editingCode === null && rates.some((rate) => rate.code === trimmedCode)) {
      setError('该费率编码已存在，请在上方选择“编辑”后保存，避免覆盖现有费率。');
      return;
    }
    if (editingCode !== null && trimmedCode !== editingCode) {
      setError('编辑已有费率时不能修改类别编码。');
      return;
    }
    const hourlyRateCents = Math.round(parsedYuan * 100);
    setBusy(true);
    setError('');
    try {
      const result = await timeApi.saveRate({
        code: trimmedCode,
        label: trimmedLabel,
        currency: normalizedCurrency,
        hourly_rate_cents: hourlyRateCents,
        position: editingCode === null ? rates.length : position,
        is_default: isDefault || (editingCode === null && rates.length === 0),
      });
      onSaved(result.items, requireDefaultNotice && result.has_default);
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  return (
    <dialog
      ref={dialogRef}
      className="work-dialog"
      aria-label={title}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
    >
      <form onSubmit={(event) => void submit(event)}>
        <h2>{title}</h2>
        {requireDefaultNotice ? (
          <p className="muted">首次导出工时表前须先配置默认费率类别，保存后将自动继续导出。</p>
        ) : null}
        {rates.length > 0 ? (
          <ul className="rate-existing-list" aria-label="已有费率类别">
            {rates.map((r) => (
              <li key={r.id}>
                <strong>{r.label}</strong>（{r.code}）· {(r.hourly_rate_cents / 100).toFixed(2)} {r.currency}/h
                {r.is_default ? ' · 默认' : ''}
                {' '}
                <button
                  type="button"
                  disabled={busy}
                  aria-pressed={editingCode === r.code}
                  aria-label={`编辑 ${r.label}（${r.code}）`}
                  onClick={() => loadForEdit(r)}
                >
                  编辑
                </button>
              </li>
            ))}
          </ul>
        ) : null}
        {editingCode !== null ? (
          <p className="muted">
            正在编辑已有费率 {editingCode}：改名不会改动币种、金额、默认状态与排序。
          </p>
        ) : null}
        {error ? <p role="alert" className="progress-error">错误：{error}</p> : null}
        <label htmlFor="rate-code">类别编码
          <input
            id="rate-code"
            value={code}
            disabled={busy || editingCode !== null}
            onCompositionStart={() => { composing.current = true; }}
            onCompositionEnd={() => { composing.current = false; }}
            onChange={(event) => setCode(event.target.value)}
            required
          />
        </label>
        <label htmlFor="rate-label">类别名称
          <input
            id="rate-label"
            value={label}
            disabled={busy}
            onCompositionStart={() => { composing.current = true; }}
            onCompositionEnd={() => { composing.current = false; }}
            onChange={(event) => setLabel(event.target.value)}
            required
          />
        </label>
        <label htmlFor="rate-currency">币种
          <input
            id="rate-currency"
            value={currency}
            disabled={busy}
            onChange={(event) => setCurrency(event.target.value)}
            required
          />
        </label>
        <label htmlFor="rate-yuan">小时费率（元/小时）
          <input
            id="rate-yuan"
            type="number"
            min="0"
            step="0.01"
            value={rateYuan}
            disabled={busy}
            onChange={(event) => setRateYuan(event.target.value)}
            required
          />
        </label>
        <label className="rate-default-check">
          <input
            type="checkbox"
            checked={isDefault}
            disabled={busy}
            onChange={(event) => setIsDefault(event.target.checked)}
          />
          设为默认费率
        </label>
        <div className="work-actions">
          {editingCode !== null ? (
            <button type="button" disabled={busy} onClick={startNew}>新建费率</button>
          ) : null}
          <button type="button" disabled={busy} onClick={onClose}>取消</button>
          <button type="submit" disabled={busy}>
            {requireDefaultNotice ? '保存并导出' : '保存费率'}
          </button>
        </div>
      </form>
    </dialog>
  );
}
