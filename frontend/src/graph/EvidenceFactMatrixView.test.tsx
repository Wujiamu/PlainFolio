import { fireEvent, render, screen, waitFor } from '@testing-library/react';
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
    },
  };
});

import { evidenceMatrixApi } from '../api/endpoints';
import { EvidenceFactMatrixView } from './EvidenceFactMatrixView';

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
});
