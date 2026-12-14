import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api/endpoints', async () => {
  const actual = await vi.importActual<typeof import('../api/endpoints')>('../api/endpoints');
  return {
    ...actual,
    evidenceMatrixApi: {
      get: vi.fn(),
      exportUrl: (id: string) => `/api/v1/cases/${id}/evidence-matrix/export`,
      addProposition: vi.fn(),
      upsertCell: vi.fn(),
      removeCell: vi.fn(),
      acceptProposal: vi.fn(),
      rejectProposal: vi.fn(),
    },
    searchApi: { ...actual.searchApi, readSource: vi.fn() },
  };
});

import { evidenceMatrixApi } from '../api/endpoints';
import { EvidenceFactMatrixView, buildMatrixSvg } from './EvidenceFactMatrixView';

const SEG = '2f3a4b5c-6d7e-4f80-9a1b-2c3d4e5f6a7b';

describe('EvidenceFactMatrixView · 二维覆盖矩阵', () => {
  beforeEach(() => {
    vi.mocked(evidenceMatrixApi.get).mockReset();
    vi.mocked(evidenceMatrixApi.upsertCell).mockReset();
  });

  it('以二维表格高亮空白缺口与单格孤证列，并支持单元格证明力设置', async () => {
    const data = {
      propositions: [
        {
          id: 'p1',
          case_id: 'case-1',
          title: '合同成立生效',
          category: null,
          position: 0,
          revision: 0,
          is_blank: false,
          is_isolated: true,
          has_rebutted: false,
        },
        {
          id: 'p2',
          case_id: 'case-1',
          title: '违约损失金额',
          category: null,
          position: 1,
          revision: 0,
          is_blank: true,
          is_isolated: false,
          has_rebutted: false,
        },
      ],
      rows: [
        { target_kind: 'evidence_item', target_id: 'ev1', code: '证据1-1', title: '供货合同' },
      ],
      cells: [
        {
          id: 'c1',
          case_id: 'case-1',
          proposition_id: 'p1',
          evidence_item_id: 'ev1',
          material_id: null,
          strength: 'isolated',
          note: null,
          source_ref: null,
          revision: 0,
        },
      ],
      blank_proposition_ids: ['p2'],
      isolated_proposition_ids: ['p1'],
      rebutted_proposition_ids: [],
    };
    vi.mocked(evidenceMatrixApi.get).mockResolvedValue(data as never);
    vi.mocked(evidenceMatrixApi.upsertCell).mockResolvedValue(data as never);

    render(<EvidenceFactMatrixView caseId="case-1" readOnly={false} />);

    expect(await screen.findByRole('table')).toBeTruthy();
    expect(screen.getByText('单格孤证')).toBeTruthy();
    expect(screen.getByText('举证致命缺口')).toBeTruthy();

    fireEvent.change(screen.getByLabelText('供货合同 × 违约损失金额'), {
      target: { value: 'direct' },
    });
    await waitFor(() => expect(evidenceMatrixApi.upsertCell).toHaveBeenCalledWith(
      'case-1',
      expect.objectContaining({
        proposition_id: 'p2',
        evidence_item_id: 'ev1',
        strength: 'direct',
      }),
    ));
  });

  it('已带片段出处的单元格可跳到同案原文，CSV 入口保留', async () => {
    const data = {
      propositions: [{
        id: 'p1', case_id: 'case-1', title: '合同成立生效', category: null,
        position: 0, revision: 0, is_blank: false, is_isolated: true, has_rebutted: false,
      }],
      rows: [
        { target_kind: 'evidence_item', target_id: 'ev1', code: '证据1-1', title: '供货合同' },
      ],
      cells: [{
        id: 'c1', case_id: 'case-1', proposition_id: 'p1', evidence_item_id: 'ev1',
        material_id: null, strength: 'direct', note: null, source_ref: `seg:${SEG}`, revision: 0,
      }],
      blank_proposition_ids: [], isolated_proposition_ids: [], rebutted_proposition_ids: [],
    };
    vi.mocked(evidenceMatrixApi.get).mockResolvedValue(data as never);
    const onOpenSource = vi.fn();

    render(<EvidenceFactMatrixView caseId="case-1" readOnly caseTitle="甲公司诉乙公司"
      onOpenSource={onOpenSource} />);

    expect(await screen.findByRole('table')).toBeTruthy();
    const csv = screen.getByRole('link', { name: '导出矩阵 CSV' }) as HTMLAnchorElement;
    expect(csv.getAttribute('href')).toBe('/api/v1/cases/case-1/evidence-matrix/export');
    await fireEvent.click(within(screen.getByRole('table')).getByRole('button', { name: '查原文' }));
    expect(onOpenSource).toHaveBeenCalledWith(`seg:${SEG}`);
  });

  it('旧文字出处按原文显示；只改证明力时请求省略未修改字段（含旧失效出处）', async () => {
    const data = {
      propositions: [{
        id: 'p1', case_id: 'case-1', title: '合同成立生效', category: null,
        position: 0, revision: 0, is_blank: false, is_isolated: true, has_rebutted: false,
      }],
      rows: [
        { target_kind: 'evidence_item', target_id: 'ev1', code: '证据1-1', title: '供货合同' },
      ],
      cells: [{
        id: 'c1', case_id: 'case-1', proposition_id: 'p1', evidence_item_id: 'ev1',
        material_id: null, strength: 'isolated', note: '承办人备注',
        source_ref: '合同第 3 页第 2 段', revision: 2,
      }],
      blank_proposition_ids: [], isolated_proposition_ids: [], rebutted_proposition_ids: [],
    };
    vi.mocked(evidenceMatrixApi.get).mockResolvedValue(data as never);
    vi.mocked(evidenceMatrixApi.upsertCell).mockResolvedValue(data as never);
    const onOpenSource = vi.fn();

    render(<EvidenceFactMatrixView caseId="case-1" readOnly={false} onOpenSource={onOpenSource} />);

    expect(await screen.findByRole('table')).toBeTruthy();
    // 自由文字出处按原文可读，不包装成「查原文」按钮，点击入口不产生错误跳转。
    expect(screen.getByText('合同第 3 页第 2 段')).toBeTruthy();
    expect(screen.queryByRole('button', { name: '查原文' })).toBeNull();

    fireEvent.change(screen.getByLabelText('供货合同 × 合同成立生效'), {
      target: { value: 'direct' },
    });
    await waitFor(() => expect(evidenceMatrixApi.upsertCell).toHaveBeenCalledTimes(1));
    const call = vi.mocked(evidenceMatrixApi.upsertCell).mock.calls[0];
    expect(call[0]).toBe('case-1');
    expect(call[1]).toEqual({
      proposition_id: 'p1', evidence_item_id: 'ev1', material_id: null,
      strength: 'direct', expected_revision: 2,
    });
    // 未修改的备注与出处不回传：后端按省略字段保留原值（含数据库里的旧失效引用）。
    expect(call[1]).not.toHaveProperty('note');
    expect(call[1]).not.toHaveProperty('source_ref');
    expect(onOpenSource).not.toHaveBeenCalled();
  });

  it('SVG 工作表按同一投影渲染并转义特殊字符、带导出注释', () => {
    const data = {
      propositions: [{
        id: 'p1', case_id: 'case-1', title: '<合同&成立>', category: null,
        position: 0, revision: 0, is_blank: false, is_isolated: false, has_rebutted: false,
      }],
      rows: [
        { target_kind: 'evidence_item', target_id: 'ev1', code: '证据1-1', title: 'A<B & C' },
      ],
      cells: [{
        id: 'c1', case_id: 'case-1', proposition_id: 'p1', evidence_item_id: 'ev1',
        material_id: null, strength: 'direct', note: '含"引号"', source_ref: null, revision: 0,
      }],
      blank_proposition_ids: [], isolated_proposition_ids: [], rebutted_proposition_ids: [],
    };
    const { svg } = buildMatrixSvg(data as never, '甲<&>公司诉乙公司',
      new Date('2026-12-03T00:00:00Z'));

    expect(svg).toContain('<!-- 由法律工作台按当前生效的矩阵投影导出');
    expect(svg).toContain('&lt;合同&amp;成立&gt;');
    expect(svg).toContain('A&lt;B &amp; C');
    expect(svg).toContain('甲&lt;&amp;&gt;公司诉乙公司');
    expect(svg).toContain('直接证明（含&quot;引号&quot;）');
    // 原始未转义文本不得直接进入 XML。
    expect(svg).not.toContain('<合同&成立>');
    expect(svg).toContain('2026-12-03');
  });

  it('待确认 Agent 改动单独展示，确认后才进入正式矩阵', async () => {
    const data = {
      propositions: [
        {
          id: 'p1', case_id: 'case-1', title: '合同成立生效', category: null,
          position: 0, revision: 0, is_blank: true, is_isolated: false, has_rebutted: false,
        },
      ],
      rows: [
        { target_kind: 'evidence_item', target_id: 'ev1', code: '证据1-1', title: '供货合同' },
      ],
      cells: [],
      blank_proposition_ids: ['p1'],
      isolated_proposition_ids: [],
      rebutted_proposition_ids: [],
      pending_proposals: [
        {
          id: 'pr1', case_id: 'case-1', kind: 'cell', status: 'pending',
          payload: {
            proposition_id: 'p1', evidence_item_id: 'ev1', material_id: null,
            strength: 'direct', note: 'Agent 备注', source_ref: null,
          },
          target_proposition_id: 'p1', target_cell_id: null, expected_revision: null,
          target_snapshot: null, actor: 'agent', entry: 'mcp',
          reviewed_at: null, reviewed_by: null, created_at: '2026-12-03T00:00:00Z',
        },
      ],
      pending_count: 1,
    };
    vi.mocked(evidenceMatrixApi.get).mockResolvedValue(data as never);
    vi.mocked(evidenceMatrixApi.acceptProposal).mockResolvedValue(data as never);

    render(<EvidenceFactMatrixView caseId="case-1" readOnly={false} />);

    expect(await screen.findByText(/待确认的 Agent 改动（1）/)).toBeTruthy();
    expect(screen.getByText(/证据1-1 · 供货合同 × 合同成立生效/)).toBeTruthy();
    // 待确认提案不改变缺口统计。
    expect(screen.getByText(/空白列（致命缺口）：1/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '接受' }));
    await waitFor(() => expect(evidenceMatrixApi.acceptProposal).toHaveBeenCalledWith('case-1', 'pr1'));
  });

  it('显式清空备注/出处时提示清除并可列出旧短值，省略字段则不提示', async () => {
    const data = {
      propositions: [
        {
          id: 'p1', case_id: 'case-1', title: '合同成立生效', category: null,
          position: 0, revision: 0, is_blank: false, is_isolated: true, has_rebutted: false,
        },
      ],
      rows: [
        { target_kind: 'evidence_item', target_id: 'ev1', code: '证据1-1', title: '供货合同' },
      ],
      cells: [],
      blank_proposition_ids: [],
      isolated_proposition_ids: ['p1'],
      rebutted_proposition_ids: [],
      pending_proposals: [
        {
          id: 'clear', case_id: 'case-1', kind: 'cell', status: 'pending',
          payload: {
            proposition_id: 'p1', evidence_item_id: 'ev1', material_id: null,
            strength: 'direct', note: null, source_ref: null,
          },
          target_proposition_id: 'p1', target_cell_id: 'c1', expected_revision: 0,
          target_snapshot: {
            cell_id: 'c1', revision: 0, strength: 'indirect',
            note: '原备注内容', source_ref: 'seg-0000-0000-0000-000000000001',
          },
          actor: 'agent', entry: 'mcp',
          reviewed_at: null, reviewed_by: null, created_at: '2026-12-03T00:00:00Z',
        },
        {
          // 省略 note/source_ref：保留原值，摘要不得出现任何“清除”字样。
          id: 'keep', case_id: 'case-1', kind: 'cell', status: 'pending',
          payload: {
            proposition_id: 'p1', evidence_item_id: 'ev1', material_id: null, strength: 'rebutted',
          },
          target_proposition_id: 'p1', target_cell_id: 'c1', expected_revision: 0,
          target_snapshot: {
            cell_id: 'c1', revision: 0, strength: 'indirect',
            note: '原备注内容', source_ref: 'seg-0000-0000-0000-000000000001',
          },
          actor: 'agent', entry: 'mcp',
          reviewed_at: null, reviewed_by: null, created_at: '2026-12-03T00:00:00Z',
        },
      ],
      pending_count: 2,
    };
    vi.mocked(evidenceMatrixApi.get).mockResolvedValue(data as never);

    render(<EvidenceFactMatrixView caseId="case-1" readOnly={false} />);

    expect(await screen.findByText(/清除备注：原「原备注内容」/)).toBeTruthy();
    expect(screen.getByText(/清除出处：原「seg-/)).toBeTruthy();
    // 只有显式清空那一项提示“清除”，省略字段的提案保持沉默。
    expect(screen.getAllByText(/清除/)).toHaveLength(1);
  });
});
