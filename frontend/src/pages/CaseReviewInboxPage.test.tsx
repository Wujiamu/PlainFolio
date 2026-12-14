import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api/endpoints', async () => {
  const actual = await vi.importActual<typeof import('../api/endpoints')>('../api/endpoints');
  return {
    ...actual,
    casesApi: {
      ...actual.casesApi,
      overview: vi.fn(),
      reviewInbox: vi.fn(),
    },
    annotationsApi: { ...actual.annotationsApi, review: vi.fn() },
    analysisApi: { ...actual.analysisApi, review: vi.fn() },
    progressApi: {
      ...actual.progressApi,
      acceptChange: vi.fn(),
      revertChange: vi.fn(),
    },
    graphApi: {
      ...actual.graphApi,
      acceptChange: vi.fn(),
      revertChange: vi.fn(),
    },
    evidenceApi: {
      ...actual.evidenceApi,
      acceptChange: vi.fn(),
      revertChange: vi.fn(),
    },
    claimsApi: {
      ...actual.claimsApi,
      acceptChange: vi.fn(),
      revertChange: vi.fn(),
    },
  };
});

import { ApiError } from '../api/client';
import { analysisApi, casesApi, progressApi } from '../api/endpoints';
import type { ReviewInboxItem, ReviewInboxOutput } from '../api/endpoints';
import CaseReviewInboxPage from './CaseReviewInboxPage';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function makeOverview(caseId = 'case-inbox-1', archivedAt: string | null = null) {
  return {
    case_id: caseId,
    title: `TEST-ONLY ${caseId}`,
    description: null,
    case_number: null,
    plaintiff: null,
    defendant: null,
    work_status: 'normal' as const,
    stage: null,
    active_stage: null,
    next_action: null,
    deadlines: [],
    revision: 1,
    archived_at: archivedAt,
    created_at: '2026-12-01T00:00:00Z',
  };
}

function emptyCounts(): Record<string, number> {
  return {
    annotations: 0,
    analyses: 0,
    progress: 0,
    graph: 0,
    evidence: 0,
    claims: 0,
  };
}

function makeItem(overrides: Partial<ReviewInboxItem> = {}): ReviewInboxItem {
  return {
    domain: 'progress',
    item_id: 'chg-prog-1',
    parent_id: null,
    title: '新增节点：立案受理',
    summary: 'Agent 新增节点：立案受理',
    excerpt: '法院已立案受理并送达传票',
    file_version_id: null,
    file_name: null,
    page: null,
    raster: false,
    source_ref: null,
    expected_revision: null,
    created_at: '2026-12-02T08:00:00Z',
    actor: 'agent',
    target_url: '/cases/case-inbox-1/progress',
    ...overrides,
  };
}

function makeInboxResponse(overrides: Partial<ReviewInboxOutput> = {}): ReviewInboxOutput {
  return {
    case_id: 'case-inbox-1',
    total: 2,
    filtered_total: 2,
    offset: 0,
    limit: 100,
    counts_by_domain: { ...emptyCounts(), analyses: 1, progress: 1 },
    items: [
      makeItem(),
      makeItem({
        domain: 'analyses',
        item_id: 'ver-ana-1',
        parent_id: 'note-1',
        title: '争议焦点初稿 v1',
        summary: '待人工审核',
        excerpt: '本案核心争议在于借款合意与交付凭证是否闭环',
        expected_revision: 3,
        created_at: '2026-12-02T07:00:00Z',
        target_url: '/cases/case-inbox-1?view=analysis',
      }),
    ],
    ...overrides,
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

/** 让在途 promise 的后续微任务/定时器跑完，避免断言早于旧响应落盘。 */
async function flush() {
  await new Promise((resolve) => setTimeout(resolve, 0));
}

function InboxRoutes() {
  return (
    <Routes>
      <Route path="/cases/:caseId/inbox" element={<CaseReviewInboxPage />} />
    </Routes>
  );
}

function renderInbox(caseId = 'case-inbox-1') {
  return render(
    <MemoryRouter initialEntries={[`/cases/${caseId}/inbox`]}>
      <InboxRoutes />
    </MemoryRouter>,
  );
}

function SwitchCase({ to }: { to: string }) {
  const navigate = useNavigate();
  return (
    <button type="button" onClick={() => navigate(to)}>
      切换案件
    </button>
  );
}

function renderSwitchable(from: string, to: string) {
  return render(
    <MemoryRouter initialEntries={[from]}>
      <SwitchCase to={to} />
      <InboxRoutes />
    </MemoryRouter>,
  );
}

/**
 * 标题同时出现在左侧列表与右侧详情（列表选中项会自动预览），
 * 因此断言必须限定区域，否则 findByText 会因多处匹配而失败。
 * 用语义角色取容器：section[aria-label]→region，aside[aria-label]→complementary。
 */
function listRegion() {
  return within(screen.getByRole('region', { name: '待复核紧凑列表' }));
}

function detailRegion() {
  return within(screen.getByRole('complementary', { name: '原文对照预览' }));
}

describe('CaseReviewInboxPage', () => {
  it('渲染跨 6 域计数，支持按域筛选并在列表内直接确认/退回', async () => {
    vi.mocked(casesApi.overview).mockResolvedValue(makeOverview());
    vi.mocked(casesApi.reviewInbox).mockResolvedValue(makeInboxResponse());
    vi.mocked(progressApi.acceptChange).mockResolvedValue({} as never);
    vi.mocked(analysisApi.review).mockResolvedValue({} as never);

    renderInbox();

    await screen.findByRole('button', { name: '全部（2）' });
    expect(screen.getByRole('button', { name: '办案进度（1）' })).toBeTruthy();
    expect(screen.getByRole('button', { name: '分析版本（1）' })).toBeTruthy();
    expect(screen.getByRole('button', { name: '关系图（0）' })).toBeTruthy();

    const user = userEvent.setup();
    const confirmButtons = screen.getAllByRole('button', { name: '确认' });
    await user.click(confirmButtons[0]);

    await waitFor(() => {
      expect(progressApi.acceptChange).toHaveBeenCalledWith('case-inbox-1', 'chg-prog-1');
    });

    const rejectButton = screen.getByRole('button', { name: '退回' });
    await user.click(rejectButton);

    await waitFor(() => {
      expect(analysisApi.review).toHaveBeenCalledWith('case-inbox-1', 'note-1', 'ver-ana-1', 3, 'rejected');
    });

    await user.click(screen.getByRole('button', { name: '办案进度（1）' }));
    await waitFor(() => {
      expect(casesApi.reviewInbox).toHaveBeenCalledWith(
        'case-inbox-1',
        { domain: 'progress', offset: 0, limit: 100 },
        expect.any(AbortSignal),
      );
    });
  });

  it('已归档案件禁用确认、退回与撤回按钮', async () => {
    vi.mocked(casesApi.overview).mockResolvedValue(makeOverview('case-inbox-1', '2026-12-01T12:00:00Z'));
    vi.mocked(casesApi.reviewInbox).mockResolvedValue(makeInboxResponse());

    renderInbox();

    await screen.findByRole('status');
    expect(screen.getByRole('status').textContent).toContain('案件已归档');
    for (const btn of screen.getAllByRole('button', { name: '确认' })) {
      expect((btn as HTMLButtonElement).disabled).toBe(true);
    }
    expect((screen.getByRole('button', { name: '撤回' }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole('button', { name: '退回' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('同路由切换案件时以 caseId 重挂载，旧案迟到响应不落入新案', async () => {
    const lateCaseA = deferred<ReviewInboxOutput>();
    vi.mocked(casesApi.overview).mockImplementation(async (id) => makeOverview(id));
    vi.mocked(casesApi.reviewInbox).mockImplementation(async (id) => {
      if (id === 'case-a') return lateCaseA.promise;
      return makeInboxResponse({
        case_id: 'case-b',
        total: 1,
        filtered_total: 1,
        items: [makeItem({
          item_id: 'b-1',
          title: '案件二待复核',
          target_url: '/cases/case-b/progress',
        })],
        counts_by_domain: { ...emptyCounts(), progress: 1 },
      });
    });

    renderSwitchable('/cases/case-a/inbox', '/cases/case-b/inbox');
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: '切换案件' }));
    await listRegion().findByText('案件二待复核');
    expect(detailRegion().getByText('案件二待复核')).toBeTruthy();

    lateCaseA.resolve(makeInboxResponse({
      case_id: 'case-a',
      total: 1,
      filtered_total: 1,
      items: [makeItem({ item_id: 'a-1', title: '案件一旧列表' })],
    }));

    await flush();
    await waitFor(() => {
      expect(screen.queryByText('案件一旧列表')).toBeNull();
    });
    // 旧案标题不得出现在任何区域（列表或详情）。
    expect(screen.queryByText(/案件一/)).toBeNull();
    expect(listRegion().getByText('案件二待复核')).toBeTruthy();
  });

  it('受控延迟的旧域响应不会覆盖切换后的新域列表', async () => {
    const lateAll = deferred<ReviewInboxOutput>();
    vi.mocked(casesApi.overview).mockResolvedValue(makeOverview());
    vi.mocked(casesApi.reviewInbox).mockImplementation(async (_id, params) => {
      if (params?.domain === 'progress') {
        return makeInboxResponse({
          total: 2,
          filtered_total: 1,
          items: [makeItem({ item_id: 'p-1', title: '进度待复核' })],
          counts_by_domain: { ...emptyCounts(), progress: 1, analyses: 1 },
        });
      }
      return lateAll.promise;
    });

    renderInbox();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /办案进度/ }));
    await listRegion().findByText('进度待复核');

    lateAll.resolve(makeInboxResponse({
      total: 2,
      filtered_total: 2,
      items: [makeItem({ domain: 'annotations', item_id: 'a-1', title: '旧域标注' })],
      counts_by_domain: { ...emptyCounts(), annotations: 1, progress: 1 },
    }));

    await flush();
    await waitFor(() => {
      expect(screen.queryByText('旧域标注')).toBeNull();
    });
    // 旧域条目不得出现在列表或详情任何位置。
    expect(screen.queryByText('旧域标注')).toBeNull();
    expect(detailRegion().queryByText('旧域标注')).toBeNull();
    expect(listRegion().getByText('进度待复核')).toBeTruthy();
    // 切域后仍应保持域筛选，请求参数不得退回全量。
    expect(vi.mocked(casesApi.reviewInbox).mock.calls.at(-1)?.[1])
      .toEqual({ domain: 'progress', offset: 0, limit: 100 });
  });

  it('切域后旧域错误提示不残留', async () => {
    vi.mocked(casesApi.overview).mockResolvedValue(makeOverview());
    vi.mocked(casesApi.reviewInbox).mockImplementation(async (_id, params) => {
      if (params?.domain === 'progress') {
        return makeInboxResponse({
          total: 1,
          filtered_total: 1,
          items: [makeItem({ item_id: 'p-1', title: '进度待复核' })],
          counts_by_domain: { ...emptyCounts(), progress: 1 },
        });
      }
      throw new ApiError(404, {
        code: 'not_found',
        message: '旧域失败',
        details: {},
        request_id: '',
      });
    });

    renderInbox();
    await screen.findByText(/找不到对应记录/);
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /办案进度/ }));
    await listRegion().findByText('进度待复核');

    await waitFor(() => {
      expect(screen.queryByText(/找不到对应记录/)).toBeNull();
    });
    // 旧域错误不得出现在任何区域。
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('旧写入成功后已切域，不刷新覆盖当前活动页', async () => {
    const accept = deferred<unknown>();
    vi.mocked(casesApi.overview).mockResolvedValue(makeOverview());
    vi.mocked(progressApi.acceptChange).mockReturnValue(accept.promise as never);
    vi.mocked(casesApi.reviewInbox).mockImplementation(async (_id, params) => {
      if (params?.domain === 'analyses') {
        return makeInboxResponse({
          total: 2,
          filtered_total: 1,
          items: [makeItem({
            domain: 'analyses',
            item_id: 'v-1',
            parent_id: 'note-1',
            title: '分析待复核',
            expected_revision: 3,
            target_url: '/cases/case-inbox-1?view=analysis',
          })],
          counts_by_domain: { ...emptyCounts(), analyses: 1, progress: 1 },
        });
      }
      return makeInboxResponse({
        total: 2,
        filtered_total: 2,
        items: [
          makeItem({ item_id: 'p-1', title: '进度待复核' }),
          makeItem({
            domain: 'analyses',
            item_id: 'v-1',
            parent_id: 'note-1',
            title: '分析待复核',
            expected_revision: 3,
            target_url: '/cases/case-inbox-1?view=analysis',
          }),
        ],
        counts_by_domain: { ...emptyCounts(), progress: 1, analyses: 1 },
      });
    });

    renderInbox();
    const user = userEvent.setup();
    await listRegion().findByText('进度待复核');
    await user.click(screen.getAllByRole('button', { name: '确认' })[0]);
    expect(progressApi.acceptChange).toHaveBeenCalledWith('case-inbox-1', 'p-1');

    await user.click(screen.getByRole('button', { name: /分析版本/ }));
    await listRegion().findByText('分析待复核');

    accept.resolve({});
    await waitFor(() => expect(progressApi.acceptChange).toHaveBeenCalled());

    const allDomainCalls = vi.mocked(casesApi.reviewInbox).mock.calls
      .filter(([, params]) => params?.domain === undefined);
    expect(allDomainCalls).toHaveLength(1);
    expect(listRegion().getByText('分析待复核')).toBeTruthy();
    // 旧写入成功后不得把旧 caseId+旧 item 再提交给任何写接口。
    expect(progressApi.acceptChange).toHaveBeenCalledTimes(1);
  });

  it('按 filtered_total/offset 真分页，可到达第 101 项并返回上一页', async () => {
    const total = 150;
    vi.mocked(casesApi.overview).mockResolvedValue(makeOverview());
    vi.mocked(casesApi.reviewInbox).mockImplementation(async (_id, params) => {
      const offset = params?.offset ?? 0;
      return makeInboxResponse({
        total,
        filtered_total: total,
        offset,
        limit: params?.limit ?? 100,
        items: offset === 0
          ? [makeItem({ item_id: 'item-1', title: '第1项' })]
          : [makeItem({ item_id: 'item-101', title: '第101项' })],
      });
    });

    renderInbox();
    await listRegion().findByText('第1项');
    expect(screen.getByText(/共 150 条/)).toBeTruthy();

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: '下一页' }));
    await listRegion().findByText('第101项');

    expect(casesApi.reviewInbox).toHaveBeenCalledWith(
      'case-inbox-1',
      { domain: undefined, offset: 100, limit: 100 },
      expect.any(AbortSignal),
    );
    // 第 101 项可达；上一页内容不得残留。
    expect(screen.queryByText('第1项')).toBeNull();
    expect(detailRegion().queryByText('第1项')).toBeNull();
    expect(listRegion().getByText(/第 101–101 条 \/ 共 150 条/)).toBeTruthy();

    await user.click(screen.getByRole('button', { name: '上一页' }));
    await listRegion().findByText('第1项');
    expect(listRegion().queryByText('第101项')).toBeNull();
  });

  it('关系图提案不在收件箱一键确认，提供查看变更与出处入口', async () => {
    vi.mocked(casesApi.overview).mockResolvedValue(makeOverview());
    const progressItem = makeItem({ item_id: 'p-1', title: '新增节点：立案受理' });
    const graphItem = makeItem({
      domain: 'graph',
      item_id: 'g-1',
      title: '关系图变更 · add_entity（#7）',
      summary: '来源 agent / command · 涉及 3 处变更',
      excerpt: null,
      target_url: '/cases/case-inbox-1/graph',
    });
    vi.mocked(casesApi.reviewInbox).mockResolvedValue(makeInboxResponse({
      total: 2,
      filtered_total: 2,
      items: [progressItem, graphItem],
      counts_by_domain: { ...emptyCounts(), progress: 1, graph: 1 },
    }));

    renderInbox();
    await listRegion().findByText('关系图变更 · add_entity（#7）');

    // 只有普通域渲染确认按钮；关系图条目改为「查看变更与出处」。
    expect(screen.getAllByRole('button', { name: '确认' })).toHaveLength(1);
    const link = listRegion().getByRole('link', { name: '查看变更与出处 →' });
    expect(link.getAttribute('href')).toBe('/cases/case-inbox-1/graph');
    // 详情区（当前选中是普通域条目）不应出现关系图链接或说明。
    expect(detailRegion().queryByRole('link', { name: '查看变更与出处 →' })).toBeNull();

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /关系图变更/ }));
    expect(detailRegion().getByText(/仅展示变更计数摘要/)).toBeTruthy();
    expect(detailRegion().getByRole('link', { name: '查看变更与出处 →' }).getAttribute('href'))
      .toBe('/cases/case-inbox-1/graph');
    // 关系图条目在任何位置都不提供一键确认。
    expect(detailRegion().queryByRole('button', { name: '确认' })).toBeNull();
    expect(screen.getAllByRole('button', { name: '确认' })).toHaveLength(1);
  });
});
