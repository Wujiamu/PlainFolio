import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api/endpoints', async () => {
  const actual = await vi.importActual<typeof import('../api/endpoints')>('../api/endpoints');
  return {
    ...actual,
    disputesApi: {
      tree: vi.fn(),
      addNode: vi.fn(),
      updateNode: vi.fn(),
      removeNode: vi.fn(),
      reviewNode: vi.fn(),
    },
  };
});

import { disputesApi } from '../api/endpoints';
import { DisputeTreeView } from './DisputeTreeView';

describe('DisputeTreeView · 争点攻防树', () => {
  beforeEach(() => {
    vi.mocked(disputesApi.tree).mockReset();
    vi.mocked(disputesApi.reviewNode).mockReset();
  });

  it('展示薄弱要件告警与待确认 Agent 攻防节点，并支持确认', async () => {
    const initial = {
      nodes: [
        {
          id: 'n1',
          case_id: 'case-1',
          parent_id: null,
          kind: 'element',
          side: 'ours',
          title: '交付标的物要件',
          summary: null,
          strength: 'medium',
          claim_item_id: null,
          source_ref: null,
          actor: 'human',
          review_state: 'confirmed',
          position: 0,
          revision: 0,
          is_weak: true,
        },
        {
          id: 'n2',
          case_id: 'case-1',
          parent_id: 'n1',
          kind: 'offense',
          side: 'ours',
          title: '物流签收单原件佐证',
          summary: null,
          strength: 'strong',
          claim_item_id: null,
          source_ref: null,
          actor: 'agent',
          review_state: 'pending',
          position: 1,
          revision: 0,
          is_weak: false,
        },
      ],
      weak_node_ids: ['n1'],
      pending_count: 1,
    };
    vi.mocked(disputesApi.tree).mockResolvedValue(initial as never);
    vi.mocked(disputesApi.reviewNode).mockResolvedValue({
      ...initial,
      weak_node_ids: [],
      pending_count: 0,
      nodes: [
        { ...initial.nodes[0], is_weak: false },
        { ...initial.nodes[1], review_state: 'confirmed', revision: 1 },
      ],
    } as never);

    render(<DisputeTreeView caseId="case-1" readOnly={false} />);

    expect(await screen.findByRole('tree', { name: '争点攻防树' })).toBeTruthy();
    expect(screen.getByText('薄弱要件')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '确认' }));
    await waitFor(() => expect(disputesApi.reviewNode).toHaveBeenCalledWith(
      'case-1', 'n2', 0, 'confirmed',
    ));
  });
});
