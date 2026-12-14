import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AnalysisPanel, SearchPage } from './components/SearchPanel';
import { UploadPanel } from './components/UploadPanel';
import { CaseWorkspacePage } from './pages/CaseWorkspacePage';
import { analysisApi, casesApi, materialsApi, searchApi } from './api/endpoints';

vi.mock('./api/endpoints', async (getActual) => {
  const actual = await getActual() as typeof import('./api/endpoints');
  return {
    ...actual,
    casesApi: { ...actual.casesApi, overview: vi.fn() },
    materialsApi: { ...actual.materialsApi, list: vi.fn(), coverageMatrix: vi.fn(), original: vi.fn(), classify: vi.fn(), rename: vi.fn(), createWorkingCopy: vi.fn(), registerVersion: vi.fn(), upload: vi.fn(), job: vi.fn(), intakeItems: vi.fn(), retry: vi.fn() },
    analysisApi: { ...actual.analysisApi, list: vi.fn(), version: vi.fn(), review: vi.fn() },
    searchApi: { ...actual.searchApi, search: vi.fn(), extractedText: vi.fn(), readSource: vi.fn(), indexStatus: vi.fn() },
  };
});
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}
const coverage = { complete: 0, partial: 0, failed: 0, pending: 0, unsupported: 0 };
function material(id: string, category = '合同') {
  return { material_id: id, display_name: id + '.txt', category, coverage, status: 'ready',
    revision: 0, source_label: '测试', relative_source: id + '.txt', created_at: '2026-01-01' };
}
function materialsPage(ids: string[], category = '合同') {
  return { items: ids.map(id => material(id, category)), total: ids.length, case_total: 52, categories: ['合同', '证据'] };
}
function analysisListEntry(id: string, revision = 0) {
  return { analysis_id: id, current_version_id: 'version-' + id, title: '标题' + id, revision, review_status: 'pending', created_at: '2026-01-01' };
}
function analysisVersion(id: string) {
  return { ...analysisListEntry(id, id === '51' ? 7 : 0), version_id: 'version-' + id, content: '正文' + id, source_refs: [] };
}
function Workspace() {
  const go = useNavigate();
  return <>
    <button onClick={() => go('/cases/c?ref=historical-ref')}>同一路径的历史引文导航</button>
    <Routes><Route path="/cases/:caseId" element={<CaseWorkspacePage />} /></Routes>
  </>;
}
function renderWorkspace() {
  render(<MemoryRouter initialEntries={['/cases/c?view=material']}><Workspace /></MemoryRouter>);
}
function job(status: string, id: string, completed = 0) {
  return { status, job_id: id, completed_units: completed, total_units: 1 };
}

beforeEach(() => {
  vi.clearAllMocks();
  window.sessionStorage.clear();
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {});
  vi.stubGlobal('fetch', vi.fn(async () => { throw new Error('Unexpected network call'); }));
  vi.mocked(casesApi.overview).mockResolvedValue({ title: '测试案件' } as never);
  vi.mocked(materialsApi.list).mockResolvedValue(materialsPage(['甲']) as never);
  vi.mocked(materialsApi.coverageMatrix).mockResolvedValue({ cells: [], materials: [], categories: [], totals: {} } as never);
  vi.mocked(materialsApi.original).mockResolvedValue({ file_version_id: 'v-甲', integrity_status: 'ok' } as never);
  vi.mocked(searchApi.indexStatus).mockResolvedValue(coverage);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('材料、导入、检索与分析入口回归', () => {
  it('翻页沿用已提交的检索词', async () => {
    vi.mocked(searchApi.search).mockResolvedValue({ total: 41, limit: 20, offset: 0,
      mode_used: 'literal', coverage, hits: [] } as never);
    render(<MemoryRouter><SearchPage caseId="c" onOpenAnalysis={vi.fn()} /></MemoryRouter>);
    const query = screen.getByRole('textbox', { name: '检索词' });
    fireEvent.change(query, { target: { value: '原查询' } });
    fireEvent.click(screen.getByRole('button', { name: '检索' }));
    await screen.findByText(/共 41 条/);
    fireEvent.change(query, { target: { value: '新草稿' } });
    fireEvent.click(screen.getByRole('button', { name: '下一页' }));
    await waitFor(() => expect(searchApi.search).toHaveBeenLastCalledWith('c',
      expect.objectContaining({ query: '原查询', offset: 20 }), expect.any(AbortSignal)));
  });

  it('分类切换后隐藏旧分类文件', async () => {
    const filtered = deferred<never>();
    vi.mocked(materialsApi.list).mockImplementation((_caseId, parameters) =>
      parameters.category === '证据' ? filtered.promise : Promise.resolve(materialsPage(['甲']) as never));
    renderWorkspace();
    const oldRow = await screen.findByRole('button', { name: /甲\.txt/ });
    const targetCategory = screen.getByRole('button', { name: '证据' });
    fireEvent.click(targetCategory);
    expect(targetCategory.getAttribute('aria-current')).toBe('true');
    expect(oldRow.isConnected).toBe(false);
    expect(screen.queryByRole('heading', { name: '甲.txt' })).toBeNull();
    await act(async () => filtered.resolve(materialsPage(['乙'], '证据') as never));
    expect(screen.queryByRole('heading', { name: '甲.txt' })).toBeNull();
  });

  it('同案链接跳到对应历史引文', async () => {
    vi.mocked(searchApi.readSource).mockResolvedValue({ display_name: '原历史件', text: '历史正文',
      file_version_id: '史v', locator: { type: 'text' }, method: 'native' } as never);
    renderWorkspace();
    await screen.findByText('甲.txt');
    fireEvent.click(screen.getByRole('button', { name: '同一路径的历史引文导航' }));
    await screen.findByRole('heading', { name: '原历史件' });
    expect(searchApi.readSource).toHaveBeenCalled();
  });

  it('原件暂时读取失败可重试', async () => {
    vi.mocked(materialsApi.original).mockRejectedValue(new Error('原件服务暂不可用'));
    renderWorkspace();
    fireEvent.click(await screen.findByRole('button', { name: /甲\.txt/ }));
    await screen.findByText(/无法连接本地服务/);
    expect(screen.queryByText('尚无原件版本')).toBeNull();
    vi.mocked(materialsApi.original).mockResolvedValue({ file_version_id: 'v-甲', integrity_status: 'ok' } as never);
    fireEvent.click(screen.getByRole('button', { name: '重试' }));
    await screen.findByRole('link', { name: '下载原件' });
  });

  it('导入状态遇临时故障后继续读取并清除错误', async () => {
    vi.useFakeTimers();
    window.sessionStorage.setItem('lwb.intake.c', JSON.stringify({ intakeId: 'i', jobId: 'j' }));
    vi.mocked(materialsApi.job).mockReset().mockResolvedValueOnce(job('running', 'j') as never)
      .mockRejectedValueOnce(new Error('暂时读取出错')).mockResolvedValue(job('succeeded', 'j', 1) as never);
    vi.mocked(materialsApi.intakeItems).mockResolvedValue({ items: [], total: 0 } as never);
    const onUploaded = vi.fn();
    render(<UploadPanel caseId="c" onUploaded={onUploaded} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    await act(async () => { await vi.advanceTimersByTimeAsync(1500); });
    expect(screen.getByText(/无法连接本地服务/)).toBeTruthy();
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(materialsApi.job).toHaveBeenCalledTimes(3);
    expect(onUploaded).toHaveBeenCalledTimes(1);
    expect(screen.getByText(/任务 已完成/)).toBeTruthy();
    expect(screen.queryByText(/无法连接本地服务/)).toBeNull();
  });

  it('旧批次晚到的失败状态不覆盖当前批次', async () => {
    vi.useFakeTimers();
    window.sessionStorage.setItem('lwb.intake.c', JSON.stringify({ intakeId: 'i-A', jobId: 'j-A' }));
    const slow = deferred<never>();
    vi.mocked(materialsApi.job).mockReset().mockImplementation((_case, id) =>
      id === 'j-A' ? slow.promise : Promise.resolve(job('succeeded', 'j-B', 1) as never));
    vi.mocked(materialsApi.intakeItems).mockImplementation(async (_case, intakeId) =>
      ({ items: [{ relative_source: intakeId + '.txt', intake_item_id: intakeId,
        status: intakeId === 'i-A' ? 'failed' : 'ready' }], total: 1 }) as never);
    vi.mocked(materialsApi.upload).mockResolvedValue({ intake_id: 'i-B', job_id: 'j-B' } as never);
    const onUploaded = vi.fn();
    render(<UploadPanel caseId="c" onUploaded={onUploaded} />);
    fireEvent.change(document.querySelector('input[type=file]')!, {
      target: { files: [new File(['synthetic'], 'i-B.txt')] },
    });
    fireEvent.click(screen.getByRole('button', { name: '上传 1 个文件' }));
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(screen.getByText('i-B.txt')).toBeTruthy();
    await act(async () => slow.resolve(job('failed', 'j-A', 1) as never));
    expect(screen.getByText('i-B.txt')).toBeTruthy();
    expect(screen.queryByText('i-A.txt')).toBeNull();
    expect(screen.queryByRole('button', { name: '重试失败项' })).toBeNull();
    expect(onUploaded.mock.calls.map(([outcome]) => outcome.jobId)).toEqual(['j-B', 'j-A']);
  });

  it('改类移走末页唯一材料后回到有效页', async () => {
    let moved = false;
    vi.mocked(materialsApi.classify).mockImplementation(async () => {
      moved = true;
      return { revision: 1 };
    });
    vi.mocked(materialsApi.list).mockImplementation(async (_c, parameters) => {
      if (parameters.category !== '合同') return materialsPage(['甲', '合同最后一项']) as never;
      return {
        ...materialsPage(parameters.offset === 0 ? ['甲'] : moved ? [] : ['合同最后一项']),
        total: moved ? 50 : 51,
      } as never;
    });
    renderWorkspace();
    await screen.findByText('甲.txt');
    fireEvent.click(screen.getByRole('button', { name: '合同' }));
    await screen.findByText('第 1 / 2 页');
    fireEvent.click(screen.getByRole('button', { name: '下一页' }));
    fireEvent.click(await screen.findByRole('button', { name: /合同最后一项/ }));
    fireEvent.change(screen.getByRole('textbox', { name: '分类' }), { target: { value: '证据' } });
    fireEvent.click(screen.getAllByRole('button', { name: '保存' })[0]);
    await screen.findByText('第 1 / 1 页');
    await screen.findByRole('button', { name: /甲\.txt/ });
    expect(screen.queryByText('合同最后一项.txt')).toBeNull();
  });

  it('第 51 条分析可翻页且直接审核使用详情的修订号', async () => {
    vi.mocked(analysisApi.list).mockImplementation(async (_caseId, offset) =>
      ({ items: Array.from({ length: offset === 0 ? 50 : 1 },
        (_, index) => analysisListEntry(String(index + offset + 1))), total: 51, offset, limit: 50 }) as never);
    vi.mocked(analysisApi.version).mockResolvedValue(analysisVersion('51') as never);
    vi.mocked(analysisApi.review).mockResolvedValue({ revision: 8, review_status: 'approved' });
    render(<AnalysisPanel caseId="c" focus={{ analysisId: '51', versionId: 'version-51' }}
      onFocusConsumed={vi.fn()} />);
    await screen.findByText('标题50');
    const nextPage = screen.getByRole('button', { name: '下一页' });
    await screen.findByText('正文51');
    fireEvent.click(screen.getByRole('button', { name: '标记通过' }));
    expect(analysisApi.review).toHaveBeenCalledWith('c', '51', 'version-51', 7, 'approved');
    expect(analysisApi.list).toHaveBeenCalledWith('c', 0, 50, expect.any(AbortSignal));
    fireEvent.click(nextPage);
    await screen.findByRole('button', { name: /标题51/ });
  });

  it('收起面板后导入完成仍刷新材料清单', async () => {
    vi.useFakeTimers();
    let done = false;
    vi.mocked(materialsApi.job).mockReset().mockImplementation(async () => job(done ? 'succeeded' : 'running', 'j', done ? 1 : 0) as never);
    vi.mocked(materialsApi.upload).mockResolvedValue({ intake_id: 'i', job_id: 'j' } as never);
    vi.mocked(materialsApi.intakeItems).mockResolvedValue({ items: [], total: 0 } as never);
    vi.mocked(materialsApi.list).mockImplementation(async () => materialsPage(done ? ['甲', '新导入'] : ['甲']) as never);
    renderWorkspace();
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    fireEvent.click(screen.getByRole('button', { name: '导入材料' }));
    fireEvent.change(document.querySelector('input[type=file]')!, {
      target: { files: [new File(['synthetic'], '新导入.txt')] },
    });
    fireEvent.click(screen.getByRole('button', { name: '上传 1 个文件' }));
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(screen.getByText(/任务 进行中/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '收起导入' }));
    done = true;
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(materialsApi.list).toHaveBeenCalledTimes(2);
    expect(screen.getByRole('button', { name: /新导入.txt/ })).toBeTruthy();
  });

  it('同一材料改名后仍可登记原有工作副本', async () => {
    let renamed = false;
    vi.mocked(materialsApi.list).mockImplementation(async () => ({
      ...materialsPage(['甲']),
      items: [{ ...material('甲'), revision: renamed ? 1 : 0, display_name: renamed ? '甲-新名.txt' : '甲.txt' }],
    }) as never);
    vi.mocked(materialsApi.rename).mockImplementation(async () => {
      renamed = true;
      return { revision: 1 };
    });
    vi.mocked(materialsApi.createWorkingCopy).mockResolvedValue({
      working_copy_id: 'w-甲', relative_path: 'work/w-甲/甲.txt',
    } as never);
    renderWorkspace();
    fireEvent.click(await screen.findByRole('button', { name: /甲\.txt/ }));
    await screen.findByRole('link', { name: '下载原件' });
    fireEvent.click(screen.getByRole('button', { name: '创建工作副本' }));
    await screen.findByText('work/w-甲/甲.txt');
    expect((screen.getByRole('button', { name: '登记为新版本' }) as HTMLButtonElement).disabled).toBe(false);
    fireEvent.change(screen.getByRole('textbox', { name: '显示名' }), { target: { value: '甲-新名.txt' } });
    fireEvent.click(screen.getAllByRole('button', { name: '保存' })[1]);
    await screen.findByRole('heading', { name: '甲-新名.txt' });
    expect(screen.getByText('work/w-甲/甲.txt')).toBeTruthy();
    vi.mocked(materialsApi.registerVersion).mockResolvedValue({ job_id: 'parse-test' } as never);
    fireEvent.click(screen.getByRole('button', { name: '登记为新版本' }));
    expect(materialsApi.registerVersion).toHaveBeenCalledWith('c', 'w-甲', 0);
  });

  it('分析 A 的晚回包不覆盖随后打开的 B', async () => {
    const slowA = deferred<never>();
    vi.mocked(analysisApi.list).mockResolvedValue({ items: ['A', 'B'].map(id => analysisListEntry(id)), total: 2 } as never);
    vi.mocked(analysisApi.version).mockImplementation((_c, id) =>
      id === 'A' ? slowA.promise : Promise.resolve(analysisVersion('B') as never));
    render(<AnalysisPanel caseId="c" focus={null} onFocusConsumed={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: /标题A/ }));
    fireEvent.click(screen.getByRole('button', { name: /标题B/ }));
    await screen.findByText('正文B');
    await act(async () => slowA.resolve(analysisVersion('A') as never));
    expect(screen.queryByText('正文A')).toBeNull();
    expect(screen.getByText('正文B')).toBeTruthy();
  });

  it('分析 A 的审核回包不覆盖正在查看的 B', async () => {
    const slowReview = deferred<never>();
    vi.mocked(analysisApi.list).mockResolvedValue({ items: ['A', 'B'].map(id => analysisListEntry(id)), total: 2 } as never);
    vi.mocked(analysisApi.version).mockImplementation((_c, id) => Promise.resolve(analysisVersion(id) as never));
    vi.mocked(analysisApi.review).mockReturnValue(slowReview.promise);
    render(<AnalysisPanel caseId="c" focus={null} onFocusConsumed={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: /标题A/ }));
    await screen.findByText('正文A');
    fireEvent.click(screen.getByRole('button', { name: '标记通过' }));
    fireEvent.click(screen.getByRole('button', { name: /标题B/ }));
    await screen.findByText('正文B');
    await act(async () => slowReview.resolve({ revision: 1, review_status: 'approved' } as never));
    expect(screen.queryByText('正文A')).toBeNull();
    expect(screen.getByText('正文B')).toBeTruthy();
  });

  it('连续切换分析后再次打开同一版本，会读取刚确认的修订号', async () => {
    const pending = deferred<never>();
    let revision = 0;
    vi.mocked(analysisApi.list).mockResolvedValue({ items: ['A', 'B'].map(id => analysisListEntry(id)), total: 2 } as never);
    vi.mocked(analysisApi.version).mockImplementation(async (_caseId, id) =>
      ({ ...analysisVersion(id), revision: id === 'A' ? revision : 0,
        review_status: id === 'A' && revision ? 'approved' : 'pending' }) as never);
    vi.mocked(analysisApi.review).mockImplementationOnce(() => pending.promise)
      .mockResolvedValue({ revision: 2, review_status: 'rejected' });
    render(<AnalysisPanel caseId="c" focus={null} onFocusConsumed={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: /标题A/ }));
    await screen.findByText('正文A');
    fireEvent.click(screen.getByRole('button', { name: '标记通过' }));
    fireEvent.click(screen.getByRole('button', { name: /标题B/ }));
    await screen.findByText('正文B');
    fireEvent.click(screen.getByRole('button', { name: /标题A/ }));
    await screen.findByText('正文A');
    revision = 1;
    await act(async () => pending.resolve({ revision: 1, review_status: 'approved' } as never));
    await screen.findByText(/审核 approved/);
    fireEvent.click(screen.getByRole('button', { name: '标记驳回' }));
    expect(analysisApi.review).toHaveBeenLastCalledWith('c', 'A', 'version-A', 1, 'rejected');
  });

  it('重新挂载后继续追踪两批导入，即使先提交的批次后完成', async () => {
    vi.useFakeTimers();
    window.sessionStorage.setItem('lwb.intake.c', JSON.stringify([
      { intakeId: 'i-A', jobId: 'j-A' }, { intakeId: 'i-B', jobId: 'j-B' },
    ]));
    let firstDone = false;
    vi.mocked(materialsApi.job).mockImplementation(async (_caseId, id) =>
      job(id === 'j-B' || firstDone ? 'succeeded' : 'running', id) as never);
    vi.mocked(materialsApi.intakeItems).mockResolvedValue({ items: [], total: 0 } as never);
    const onUploaded = vi.fn();
    render(<UploadPanel caseId="c" onUploaded={onUploaded} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(onUploaded.mock.calls.map(([value]) => value.jobId)).toEqual(['j-B']);
    firstDone = true;
    await act(async () => { await vi.advanceTimersByTimeAsync(1500); });
    expect(onUploaded.mock.calls.map(([value]) => value.jobId)).toEqual(['j-B', 'j-A']);
    expect(window.sessionStorage.getItem('lwb.intake.c')).not.toContain('j-A');
  });
});
