import { useEffect, useState } from 'react';
import { describeError } from '../api/client';
import { analysisApi } from '../api/endpoints';
import type { CoverageLedgerOut, CoverageItemOut } from '../api/endpoints';

const SCOPE_LABELS: Record<CoverageItemOut['read_scope'], string> = {
  full: '全文已读',
  partial: '仅读片段',
  unread: '完全未读',
  parse_error: '解析异常',
};

const VERSION_KIND_LABELS: Record<NonNullable<CoverageItemOut['file_version_kind']>, string> = {
  original: '原件',
  working: '工作副本',
};

export function AnalysisCoveragePanel({
  caseId,
  analysisId,
  versionId,
}: {
  caseId: string;
  analysisId: string;
  versionId: string;
}) {
  const [ledger, setLedger] = useState<CoverageLedgerOut | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();
    // 切换版本时先撤下上一版底稿，旧回包不得写回当前版本。
    setLedger(null);
    setError('');
    analysisApi.coverage(caseId, analysisId, versionId, controller.signal)
      .then((data) => {
        if (cancelled) return;
        if (data.analysis_version_id !== versionId) {
          setLedger(null);
          setError('覆盖度底稿与当前版本不一致，请刷新后重试。');
          return;
        }
        setLedger(data);
      })
      .catch((cause) => {
        if (cancelled) return;
        setLedger(null);
        setError(describeError(cause));
      });
    return () => { cancelled = true; controller.abort(); };
  }, [caseId, analysisId, versionId]);

  if (error) {
    return <p role="alert" className="progress-error">覆盖度底稿加载失败：{error}</p>;
  }
  if (!ledger) {
    return <p className="progress-loading">正在加载阅卷覆盖度底稿…</p>;
  }

  return (
    <section className="coverage-ledger-panel" aria-label="阅卷覆盖度底稿">
      <header className="progress-review-head">
        <h3>阅卷覆盖度底稿（单向隔离仅律师可见）</h3>
        <p className="muted">
          全文已读 {ledger.full_count} ·
          仅读片段 {ledger.partial_count} ·
          完全未读 {ledger.unread_count} ·
          解析异常 {ledger.parse_error_count}
        </p>
      </header>
      {ledger.items.length === 0 ? (
        <p className="muted">该版本尚未绑定客观阅卷覆盖度底稿。</p>
      ) : (
        <table className="coverage-ledger-table">
          <thead>
            <tr>
              <th>材料名称</th>
              <th>覆盖结论</th>
              <th>已读页码</th>
              <th>总页/段数</th>
            </tr>
          </thead>
          <tbody>
            {ledger.items.map((item) => (
              <tr key={item.id} className={`scope-${item.read_scope}`}>
                <td>
                  <span>{item.material_title}</span>
                  {item.file_version_kind && (
                    <span className="coverage-version-kind muted">
                      （{VERSION_KIND_LABELS[item.file_version_kind]}）
                    </span>
                  )}
                </td>
                <td>{SCOPE_LABELS[item.read_scope]}</td>
                <td>{item.pages_read.length > 0 ? item.pages_read.join(', ') : '—'}</td>
                <td>{item.total_pages ?? '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
