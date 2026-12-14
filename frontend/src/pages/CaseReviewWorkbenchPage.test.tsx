import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api/endpoints', async () => {
  const actual = await vi.importActual<typeof import('../api/endpoints')>('../api/endpoints');
  return {
    ...actual,
    casesApi: { ...actual.casesApi, overview: vi.fn() },
    analysisApi: {
      ...actual.analysisApi,
      list: vi.fn(),
      version: vi.fn(),
      coverage: vi.fn(),
    },
    reviewWorkbenchApi: {
      links: vi.fn(),
      scan: vi.fn(),
      create: vi.fn(),
      update: vi.fn(),
      remove: vi.fn(),
    },
    searchApi: {
      ...actual.searchApi,
      readSource: vi.fn(),
    },
  };
});

vi.mock('react-router', async () => {
  const actual = await vi.importActual<typeof import('react-router')>('react-router');
  return { ...actual, useParams: () => ({ caseId: 'case-1' }) };
});

import {
  analysisApi,
  casesApi,
  reviewWorkbenchApi,
  searchApi,
} from '../api/endpoints';
import type {
  AnalysisSummary,
  DocReviewLinkOut,
  ReadSourceOutput,
  ReviewWorkbenchOutput,
} from '../api/endpoints';
import CaseReviewWorkbenchPage from './CaseReviewWorkbenchPage';

/** A promise plus its resolver, so a test can hold a response open. */
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (cause: unknown) => void;
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail; });
  return { promise, resolve, reject };
}

function analysis(id: string, title: string, versionId: string): AnalysisSummary {
  return {
    analysis_id: id,
    title,
    revision: 0,
    current_version_id: versionId,
    review_status: 'pending',
    created_at: '2026-12-01T00:00:00Z',
  } as AnalysisSummary;
}

function link(overrides: Partial<DocReviewLinkOut> & Pick<DocReviewLinkOut, 'id'>): DocReviewLinkOut {
  const { id, ...rest } = overrides;
  return {
    id,
    case_id: 'case-1',
    analysis_id: 'a1',
    anchor_text: '100,000.00',
    anchor_kind: 'number',
    char_start: 9,
    char_end: 19,
    source_ref: 'seg1',
    target_material_id: 'm1',
    target_file_version_id: 'fv1',
    target_material_title: '供货合同.pdf',
    page_no: 2,
    bbox: null,
    origin: 'program',
    status: 'pending',
    note: null,
    revision: 0,
    ...rest,
  } as DocReviewLinkOut;
}

function workbench(links: DocReviewLinkOut[]): ReviewWorkbenchOutput {
  return {
    links,
    pending_count: links.filter((l) => l.status === 'pending').length,
    confirmed_count: links.filter((l) => l.status === 'confirmed').length,
    rejected_count: links.filter((l) => l.status === 'rejected').length,
  } as ReviewWorkbenchOutput;
}

function sourceHit(overrides: Partial<ReadSourceOutput> = {}): ReadSourceOutput {
  return {
    source_ref: 'seg1',
    text: '【供货合同第2页】价款共计 100,000.00 元',
    context_before: '',
    context_after: '',
    file_version_id: 'fv1',
    display_name: '供货合同.pdf',
    locator: { page: 2 },
    ...overrides,
  } as ReadSourceOutput;
}

const A_TEXT = '被告应当支付货款 100,000.00 元。';
const B_TEXT = '被告应当支付乙笔货款 200.00 元。';

const A_LINKS = workbench([
  link({ id: 'lk-a1' }),
  link({ id: 'lk-a2', anchor_text: '货款', char_start: 6, char_end: 8, anchor_kind: 'entity',
         source_ref: 'seg1', target_file_version_id: 'fv1', page_no: 2 }),
]);
const B_LINKS = workbench([
  link({
    id: 'lk-b1', analysis_id: 'a2', anchor_text: '200.00', char_start: 11, char_end: 17,
    source_ref: 'seg2', target_file_version_id: 'fv2', target_material_title: '乙合同.pdf',
  }),
]);

beforeEach(() => {
  vi.mocked(casesApi.overview).mockResolvedValue({
    case_id: 'case-1',
    title: 'TEST-ONLY 核对案',
    archived_at: null,
    revision: 0,
  } as never);
  vi.mocked(analysisApi.list).mockResolvedValue({
    items: [analysis('a1', '一审代理意见', 'av1'), analysis('a2', '二审代理意见', 'av2')],
    offset: 0,
    limit: 50,
    total: 2,
  } as never);
  vi.mocked(analysisApi.version).mockImplementation(((_case: string, analysisId: string) => {
    if (analysisId === 'a1') return Promise.resolve({ version_id: 'av1', content: A_TEXT });
    return Promise.resolve({ version_id: 'av2', content: B_TEXT });
  }) as never);
  vi.mocked(analysisApi.coverage).mockResolvedValue({
    ledger_id: 'l1',
    case_id: 'case-1',
    analysis_version_id: 'av1',
    actor: 'agent',
    created_at: '2026-12-01T00:00:00Z',
    full_count: 1,
    partial_count: 0,
    unread_count: 1,
    parse_error_count: 0,
    items: [
      {
        id: 'ci1',
        material_id: 'm1',
        material_title: '供货合同.pdf',
        file_version_id: 'fv1',
        read_scope: 'full',
        pages_read: [1, 2],
        total_pages: 2,
      },
    ],
  } as never);
  vi.mocked(searchApi.readSource).mockImplementation(((_case: string, ref: string) => {
    if (ref === 'seg2') return Promise.resolve(sourceHit({ source_ref: 'seg2', text: '【乙合同第3页】价款 200.00 元', file_version_id: 'fv2', locator: { page: 3 } }));
    return Promise.resolve(sourceHit());
  }) as never);
  vi.mocked(reviewWorkbenchApi.links).mockImplementation(((_case: string, analysisId?: string) => {
    if (analysisId === 'a2') return Promise.resolve(B_LINKS);
    return Promise.resolve(A_LINKS);
  }) as never);
  vi.mocked(reviewWorkbenchApi.update).mockResolvedValue(
    workbench([link({ id: 'lk-a1', status: 'confirmed' })]),
  );
  vi.mocked(reviewWorkbenchApi.scan).mockResolvedValue(A_LINKS);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function renderPage() {
  render(
    <MemoryRouter>
      <CaseReviewWorkbenchPage />
    </MemoryRouter>,
  );
}

function selectAnalysis(analysisId: string) {
  fireEvent.change(screen.getByLabelText('分析文书'), { target: { value: analysisId } });
}

async function openA() {
  renderPage();
  await screen.findByRole('button', { name: '100,000.00' });
  await waitFor(() => {
    expect((screen.getByLabelText('待核对文书正文') as HTMLTextAreaElement).value).toBe(A_TEXT);
  });
}

describe('CaseReviewWorkbenchPage · 左右分屏核对台', () => {
  it('左侧点击高亮锚点联动右侧原文片段，支持确认并切换阅卷覆盖度底稿', async () => {
    await openA();

    const anchorBtn = screen.getByRole('button', { name: '100,000.00' });
    fireEvent.click(anchorBtn);

    expect(await screen.findByText(/【供货合同第2页】价款共计 100,000\.00 元/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '确认一致' }));
    await waitFor(() => expect(reviewWorkbenchApi.update).toHaveBeenCalledWith(
      'case-1',
      'lk-a1',
      { expected_revision: 0, status: 'confirmed' },
    ));

    fireEvent.click(screen.getByRole('button', { name: '阅卷覆盖度底稿' }));
    const region = await screen.findByRole('region', { name: '阅卷覆盖度底稿' });
    expect(within(region).getByText('供货合同.pdf')).toBeTruthy();
    expect(within(region).getByText('全文已读')).toBeTruthy();
  });

  it('同页切换到另一分析：甲的正文与锚点立即撤出，乙未加载时不能拿甲的文字扫描', async () => {
    const slowBVersion = deferred<{ version_id: string; content: string }>();
    vi.mocked(analysisApi.version).mockImplementation(((_case: string, analysisId: string) => {
      if (analysisId === 'a2') return slowBVersion.promise;
      return Promise.resolve({ version_id: 'av1', content: A_TEXT });
    }) as never);

    await openA();

    // 初始加载只按当前分析取链接，不得先发无过滤请求争写公共 workbench state。
    const linkCalls = vi.mocked(reviewWorkbenchApi.links).mock.calls as unknown as
      Array<[string, string | undefined]>;
    expect(linkCalls.every(([, id]) => id === 'a1')).toBe(true);

    selectAnalysis('a2');

    const editor = screen.getByLabelText('待核对文书正文') as HTMLTextAreaElement;
    // 甲的文字和锚点必须同步撤出，而不是等乙返回。
    expect(editor.value).toBe('');
    expect(screen.queryByRole('button', { name: '100,000.00' })).toBeNull();
    expect(screen.queryByText('【供货合同第2页】价款共计 100,000.00 元')).toBeNull();
    const scan = screen.getByRole('button', { name: '确定性扫描锚点' }) as HTMLButtonElement;
    expect(scan.disabled).toBe(true);

    await act(async () => {
      slowBVersion.resolve({ version_id: 'av2', content: B_TEXT });
    });
    await screen.findByRole('button', { name: '200.00' });
    expect((screen.getByLabelText('待核对文书正文') as HTMLTextAreaElement).value).toBe(B_TEXT);
  });

  it('甲迟到的链接响应不能覆盖乙的锚点、计数与错误', async () => {
    const slowA = deferred<ReviewWorkbenchOutput>();
    vi.mocked(reviewWorkbenchApi.links).mockImplementation(((_case: string, analysisId?: string) => {
      if (analysisId === 'a1') return slowA.promise;
      return Promise.resolve(B_LINKS);
    }) as never);

    renderPage();
    // 甲尚未返回链接，正文已就绪。
    await waitFor(() => {
      expect((screen.getByLabelText('待核对文书正文') as HTMLTextAreaElement).value).toBe(A_TEXT);
    });

    selectAnalysis('a2');
    await screen.findByRole('button', { name: '200.00' });

    // 甲的旧请求这时才返回，带着甲自己的锚点。
    await act(async () => { slowA.resolve(A_LINKS); });

    expect(screen.queryByRole('button', { name: '100,000.00' })).toBeNull();
    expect(screen.getByRole('button', { name: '200.00' })).toBeTruthy();
    expect(screen.getByText(/待核对 1 ·/)).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('甲迟到的扫描回包不能改乙的正文、按钮状态、错误或待核对计数', async () => {
    const slowScanA = deferred<ReviewWorkbenchOutput>();
    vi.mocked(reviewWorkbenchApi.scan).mockImplementation((() => slowScanA.promise) as never);

    await openA();
    fireEvent.click(screen.getByRole('button', { name: '确定性扫描锚点' }));
    expect((screen.getByRole('button', { name: '确定性扫描锚点' }) as HTMLButtonElement).disabled).toBe(true);

    selectAnalysis('a2');
    await screen.findByRole('button', { name: '200.00' });

    // 甲的回包在乙已就绪后才到，且夹带甲的正文与锚点。
    await act(async () => { slowScanA.resolve(A_LINKS); });

    expect((screen.getByLabelText('待核对文书正文') as HTMLTextAreaElement).value).toBe(B_TEXT);
    expect(screen.getByRole('button', { name: '200.00' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: '100,000.00' })).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByText(/待核对 1 ·/)).toBeTruthy();
    expect((screen.getByRole('button', { name: '确定性扫描锚点' }) as HTMLButtonElement).disabled).toBe(false);
  });

  it('甲迟到的状态更新不能改写乙的锚点状态与计数', async () => {
    const slowUpdateA = deferred<ReviewWorkbenchOutput>();
    vi.mocked(reviewWorkbenchApi.update).mockImplementation((() => slowUpdateA.promise) as never);

    await openA();
    const confirm = await screen.findByRole('button', { name: '确认一致' }) as HTMLButtonElement;
    await waitFor(() => expect(confirm.disabled).toBe(false));
    fireEvent.click(confirm);

    selectAnalysis('a2');
    await screen.findByRole('button', { name: '200.00' });

    await act(async () => {
      slowUpdateA.resolve(workbench([link({ id: 'lk-a1', status: 'confirmed' })]));
    });

    expect(screen.queryByText(/已确认 1/)).toBeNull();
    expect(screen.getByText(/待核对 1 ·/)).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
    expect((screen.getByRole('button', { name: '确定性扫描锚点' }) as HTMLButtonElement).disabled).toBe(false);
  });

  it('切换锚点后甲的原文立即撤出，乙原文未返回前不能确认', async () => {
    const slowSeg2 = deferred<ReadSourceOutput>();
    vi.mocked(searchApi.readSource).mockImplementation(((_case: string, ref: string) => {
      if (ref === 'seg2') return slowSeg2.promise;
      return Promise.resolve(sourceHit());
    }) as never);
    vi.mocked(reviewWorkbenchApi.links).mockResolvedValue(workbench([
      link({ id: 'lk-a1' }),
      link({
        id: 'lk-b1', anchor_text: '元。', char_start: 20, char_end: 22, source_ref: 'seg2',
        target_file_version_id: 'fv1', page_no: 2,
      }),
    ]));

    await openA();
    // 甲的出处已显示。
    expect(await screen.findByText(/【供货合同第2页】价款共计/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '元。' }));

    // 乙锚点被选中后，甲的原文必须立即撤出。
    expect(screen.queryByText(/【供货合同第2页】价款共计/)).toBeNull();
    const confirm = screen.getByRole('button', { name: '确认一致' }) as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);
    expect(screen.getByRole('status').textContent).toContain('正在读取原文');

    await act(async () => {
      slowSeg2.resolve(sourceHit({
        source_ref: 'seg2', text: '【乙合同第3页】价款 200.00 元', file_version_id: 'fv2',
        display_name: '乙合同.pdf', locator: { page: 3 },
      }));
    });

    // 原文与页码必须来自同一个定位（乙的 seg2），不能混用甲的 fv1/第2页。
    await screen.findByText(/【乙合同第3页】价款 200\.00 元/);
    expect((screen.getByRole('button', { name: '确认一致' }) as HTMLButtonElement).disabled).toBe(false);
    const previewButton = screen.getByRole('button', { name: '打开原件第 3 页' });
    fireEvent.click(previewButton);
    const dialog = await screen.findByRole('dialog', { name: '原件预览' });
    const image = within(dialog).getByRole('img') as HTMLImageElement;
    expect(image.getAttribute('src')).toBe('/api/v1/cases/case-1/file-versions/fv2/page-preview?page=3');
  });

  it('补充平面字符后的锚点按码点渲染，错位锚点禁止核对', async () => {
    const text = '𠮷支付100元。';
    vi.mocked(analysisApi.version).mockResolvedValue({ version_id: 'av1', content: text } as never);
    vi.mocked(reviewWorkbenchApi.links).mockResolvedValue(workbench([
      // 码点 3..7 = “100元”；按 UTF-16 直接切片会错成“付100”。
      link({
        id: 'lk-ok', anchor_text: '100元', char_start: 3, char_end: 7, source_ref: null,
        target_file_version_id: null, target_material_title: null, page_no: null,
      }),
      // 偏移错位：切片结果是“付100”，与 anchor_text 不同，必须禁止核对。
      link({
        id: 'lk-bad', anchor_text: '100元', char_start: 2, char_end: 6, source_ref: null,
        target_file_version_id: null, target_material_title: null, page_no: null,
      }),
    ]));

    renderPage();
    const anchor = await screen.findByRole('button', { name: '100元' });
    expect(anchor.textContent).toBe('100元');
    // 只读 textarea 的 value 也是“𠮷支付…”，断言必须限定到实际高亮容器。
    const leftPane = screen.getByRole('region', { name: '左屏待核对文书' });
    const body = leftPane.querySelector('.review-document-body') as HTMLElement;
    expect(body).not.toBeNull();
    expect(body.textContent).toBe(text);
    expect(within(body).getByText('𠮷支付')).toBeTruthy();
    // 错位锚点不得渲染成可点击的高亮（“付100”是 UTF-16 切片的错误结果）。
    expect(within(body).queryByRole('button', { name: '付100' })).toBeNull();
    expect(within(leftPane).getByText(/锚点与正文不一致，已禁止核对（1 处）/)).toBeTruthy();

    fireEvent.click(anchor);
    expect((screen.getByRole('button', { name: '确认一致' }) as HTMLButtonElement).disabled).toBe(false);
  });

  it('自由粘贴时只显示 analysis_id=null 的锚点，扫描按 null 提交', async () => {
    const pasted = '应收 500.00 元。';
    vi.mocked(reviewWorkbenchApi.scan).mockResolvedValue(workbench([
      link({ id: 'lk-case', analysis_id: null, anchor_text: '500.00', char_start: 3, char_end: 9, source_ref: null, target_file_version_id: null, page_no: null }),
      link({ id: 'lk-a1', analysis_id: 'a1', anchor_text: '500.00', char_start: 3, char_end: 9 }),
    ]));

    renderPage();
    await screen.findByRole('button', { name: '100,000.00' });
    selectAnalysis('');

    const editor = screen.getByLabelText('待核对文书正文') as HTMLTextAreaElement;
    expect(editor.readOnly).toBe(false);
    fireEvent.change(editor, { target: { value: pasted } });
    fireEvent.click(screen.getByRole('button', { name: '确定性扫描锚点' }));

    await waitFor(() => expect(reviewWorkbenchApi.scan).toHaveBeenCalledWith('case-1', {
      analysis_id: null,
      document_text: pasted,
    }));
    await waitFor(() => expect(screen.getByText(/待核对 1 ·/)).toBeTruthy());
    expect(screen.getByRole('button', { name: '500.00' })).toBeTruthy();
  });

  it('选择已保存分析时正文只读，改动后的文字不能以同一 analysis_id 扫描', async () => {
    await openA();

    const editor = screen.getByLabelText('待核对文书正文') as HTMLTextAreaElement;
    expect(editor.readOnly).toBe(true);
    expect((screen.getByRole('button', { name: '确定性扫描锚点' }) as HTMLButtonElement).disabled).toBe(false);

    // 即使正文被改成别的文字，也不得拿它去扫已保存的分析。
    fireEvent.change(editor, { target: { value: '被改过的正文 999.00 元' } });
    expect((screen.getByRole('button', { name: '确定性扫描锚点' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: '确定性扫描锚点' }));
    expect(reviewWorkbenchApi.scan).not.toHaveBeenCalled();
  });

  it('界面已显示版本1、服务端最新版变为2时，正文与链接两个请求仍明确钉住版本1', async () => {
    const V1 = '一审版本正文 100,000.00 元。';
    const V2 = '二审最新版正文 200,000.00 元。';
    const V1_LINKS = workbench([
      link({ id: 'lk-v1', analysis_id: 'a1', anchor_text: '100,000.00', char_start: 7, char_end: 17,
             source_ref: null, target_file_version_id: null, target_material_title: null, page_no: null }),
    ]);
    const V2_LINKS = workbench([
      link({ id: 'lk-v2', analysis_id: 'a1', anchor_text: '200,000.00', char_start: 7, char_end: 17,
             source_ref: null, target_file_version_id: null, target_material_title: null, page_no: null }),
    ]);
    // 服务端“最新版”已是 av2：任何省略 analysis_version_id 的请求都会把最新版当默认返回。
    vi.mocked(analysisApi.version).mockImplementation(((_c: string, _a: string, versionId: string) =>
      Promise.resolve(versionId === 'av1'
        ? { version_id: 'av1', content: V1 }
        : { version_id: 'av2', content: V2 })) as never);
    vi.mocked(reviewWorkbenchApi.links).mockImplementation(
      ((_c: string, analysisId?: string, _s?: AbortSignal, analysisVersionId?: string) =>
        Promise.resolve(analysisId === 'a1' && analysisVersionId === 'av1' ? V1_LINKS : V2_LINKS)) as never);

    renderPage();
    const anchor = await screen.findByRole('button', { name: '100,000.00' });
    expect(anchor).toBeTruthy();
    await waitFor(() => {
      expect((screen.getByLabelText('待核对文书正文') as HTMLTextAreaElement).value).toBe(V1);
    });
    expect(screen.queryByRole('button', { name: '200,000.00' })).toBeNull();
    expect(analysisApi.version).toHaveBeenCalledWith('case-1', 'a1', 'av1', expect.anything());
    expect(reviewWorkbenchApi.links).toHaveBeenCalledWith('case-1', 'a1', expect.anything(), 'av1');
  });

  it('已保存分析的扫描按 analysis_id + analysis_version_id 提交，不传正文', async () => {
    await openA();
    fireEvent.click(screen.getByRole('button', { name: '确定性扫描锚点' }));

    await waitFor(() => expect(reviewWorkbenchApi.scan).toHaveBeenCalledWith('case-1', {
      analysis_id: 'a1',
      analysis_version_id: 'av1',
    }));
  });

  it('同案无分析或切到自由粘贴都不请求无作用域链接，只收本次扫描结果', async () => {
    // 1) 本案没有任何分析文书：粘贴模式不得发起案件级 GET。
    vi.mocked(analysisApi.list).mockResolvedValueOnce({
      items: [], offset: 0, limit: 50, total: 0,
    } as never);
    const pasted = '应收 500.00 元。';
    vi.mocked(reviewWorkbenchApi.scan).mockResolvedValue(workbench([
      link({ id: 'lk-case', analysis_id: null, anchor_text: '500.00', char_start: 3, char_end: 9,
             source_ref: null, target_file_version_id: null, target_material_title: null, page_no: null }),
      link({ id: 'lk-other', analysis_id: 'a9', anchor_text: '500.00', char_start: 3, char_end: 9 }),
    ]));

    renderPage();
    await waitFor(() => expect(screen.getByLabelText('分析文书')).toBeTruthy());
    expect(reviewWorkbenchApi.links).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: '500.00' })).toBeNull();

    fireEvent.change(screen.getByLabelText('待核对文书正文'), { target: { value: pasted } });
    fireEvent.click(screen.getByRole('button', { name: '确定性扫描锚点' }));
    await waitFor(() => expect(reviewWorkbenchApi.scan).toHaveBeenCalledWith('case-1', {
      analysis_id: null,
      document_text: pasted,
    }));
    await waitFor(() => expect(screen.getByText(/待核对 1 ·/)).toBeTruthy());
    // 扫描结果只在本次正文范围内成立，别的草稿锚点不混入。
    expect(screen.getByRole('button', { name: '500.00' })).toBeTruthy();
    expect(reviewWorkbenchApi.links).not.toHaveBeenCalled();

    // 2) 从已保存分析切到自由粘贴：撤出旧锚点，同样不发无作用域 GET。
    cleanup();
    await openA();
    expect(reviewWorkbenchApi.links).toHaveBeenCalledWith('case-1', 'a1', expect.anything(), 'av1');
    const callsBefore = vi.mocked(reviewWorkbenchApi.links).mock.calls.length;

    selectAnalysis('');
    expect(screen.queryByRole('button', { name: '100,000.00' })).toBeNull();
    expect(vi.mocked(reviewWorkbenchApi.links).mock.calls.length).toBe(callsBefore);
    const linkCalls = vi.mocked(reviewWorkbenchApi.links).mock.calls as unknown as
      Array<[string, string | undefined]>;
    expect(linkCalls.every(([caseId, analysisId]) => caseId === 'case-1' && analysisId === 'a1')).toBe(true);
  });
});
