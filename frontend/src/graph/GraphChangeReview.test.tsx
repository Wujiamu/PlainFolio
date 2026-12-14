/**
 * 关系图变更历史（TEST-ONLY 合成数据）：程序来源徽章必须在已落账历史中可见，
 * 且不影响上方 Agent 待确认复核列表。
 */
import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { GraphChangeReview } from './GraphChangeReview';
import { defaultRules } from './rules';
import type { GraphChange, GraphSnapshot } from './types';

const CASE_ID = 'case-review-1';
const GRAPH_ID = 'graph-review-1';
const ENTITY_ID = 'ent-tpl-1';

function change(overrides: Partial<GraphChange> & Pick<GraphChange, 'id' | 'command'>): GraphChange {
  return {
    case_id: CASE_ID, domain: 'graph', seq: 1, actor: 'human', entry: 'program:template',
    diff: [], review_state: 'none', reviewed_at: null, reverted_by: null,
    created_at: '2026-12-03T02:00:00Z', ...overrides,
  };
}

function buildSnapshot(changes: GraphChange[]): GraphSnapshot {
  return {
    case_id: CASE_ID,
    case_title: 'TEST-ONLY 骨架案',
    archived: false,
    seq: 3,
    seqs: { graph: 3, evidence: 0 },
    entities: [{
      id: ENTITY_ID, case_id: CASE_ID, kind: 'person', name: '出借人', roles: ['creditor'],
      note: '骨架占位：民间借贷及担保', created_by: 'human', updated_by: 'human',
      request_key: 'tpl-a:e:lender', removed_at: null, revision: 0,
      created_at: '2026-12-03T02:00:00Z', updated_at: '2026-12-03T02:00:00Z',
    }],
    aliases: [],
    relations: [],
    sources: [],
    graphs: [{
      id: GRAPH_ID, case_id: CASE_ID, title: '主图', description: null, position: 0,
      created_by: 'human', updated_by: 'human', request_key: null, removed_at: null,
      revision: 0, created_at: '2026-12-03T02:00:00Z', updated_at: '2026-12-03T02:00:00Z',
    }],
    nodes: [],
    edges: [],
    groups: [],
    snapshots: [],
    consents: [],
    evidence: { groups: [], items: [], bindings: [] },
    materials: [],
    segments: [],
    annotations: [],
    progress_nodes: [],
    labels: {},
    evidence_numbers: {},
    pending_changes: changes.filter((item) => item.review_state === 'pending'),
    changes,
    last_change_id: null,
  };
}

const programApply = change({
  id: 'chg-program',
  command: 'apply_template',
  source_kind: 'program',
  seq: 1,
  diff: [{
    target: 'entity', id: ENTITY_ID, before: null,
    after: {
      id: ENTITY_ID, case_id: CASE_ID, kind: 'person', name: '出借人', roles: ['creditor'],
    },
    before_rev: null, after_rev: 0,
  }],
});

const pendingAgent = change({
  id: 'chg-agent',
  command: 'add_relation',
  actor: 'agent',
  entry: 'mcp',
  source_kind: 'agent',
  seq: 2,
  review_state: 'pending',
  diff: [],
});

const revertRecord = change({
  id: 'chg-revert',
  command: 'revert_change',
  seq: 3,
  review_state: 'none',
  diff: [],
});

afterEach(cleanup);

describe('GraphChangeReview · 变更历史来源标识', () => {
  it('程序套用骨架出现在历史并带「程序」徽章，待确认 Agent 列表保持原样', async () => {
    const user = userEvent.setup();
    const onCommand = vi.fn().mockResolvedValue({ ok: true, snapshot: buildSnapshot([]) });
    const ws = buildSnapshot([programApply, pendingAgent, revertRecord]);

    render(<GraphChangeReview ws={ws} rules={defaultRules} readOnly={false}
      onCommand={onCommand} />);

    // 待确认区仍只列 Agent 提案，没有把程序来源混进来。
    expect(screen.getByRole('heading', { name: /Agent 待确认/ })).toBeTruthy();
    expect(screen.getByText('Agent 新建关系')).toBeTruthy();
    expect(screen.getByRole('button', { name: '确认' })).toBeTruthy();

    const history = screen.getByRole('list', { name: '变更历史' });
    expect(within(history).getByText('套用案由骨架')).toBeTruthy();
    const programBadge = within(history).getByText('程序');
    expect(programBadge.getAttribute('data-source-kind')).toBe('program');
    expect(within(history).getByText('新增主体：出借人')).toBeTruthy();
    // 复核动作本身不进历史。
    expect(within(history).queryByText('撤回变更')).toBeNull();

    // 复用既有回退入口：对已落账的程序写入走 revert_change。
    await user.click(within(history).getByRole('button', { name: '撤回' }));
    expect(onCommand).toHaveBeenCalledWith({ type: 'revert_change', change_id: 'chg-program' });
  });

  it('人工来源显示「人工」徽章，已撤回的记录不再提供撤回按钮', () => {
    const humanLayout = change({
      id: 'chg-human', command: 'save_layout', source_kind: 'human', seq: 4,
      review_state: 'none',
    });
    const revertedProgram = { ...programApply, id: 'chg-reverted', review_state: 'reverted' as const };
    const ws = buildSnapshot([humanLayout, revertedProgram]);

    render(<GraphChangeReview ws={ws} rules={defaultRules} readOnly={false}
      onCommand={vi.fn()} />);

    const history = screen.getByRole('list', { name: '变更历史' });
    expect(within(history).getByText('调整布局')).toBeTruthy();
    expect(within(history).getAllByText('人工')[0].getAttribute('data-source-kind')).toBe('human');
    expect(within(history).getByText('已撤回')).toBeTruthy();
    expect(within(history).getAllByRole('button', { name: '撤回' })).toHaveLength(1);
  });
});
