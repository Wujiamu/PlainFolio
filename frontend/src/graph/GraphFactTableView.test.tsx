import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { buildGraphFixture } from './fixtures';
import { GraphFactTableView } from './GraphFactTableView';
import { defaultRules } from './rules';
import type { CaseRelation } from './types';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('GraphFactTableView', () => {
  it('支持在主体表和关系表中通过 CAS revision 编辑事实，并拦截中文输入法组词回车', async () => {
    const exec = buildGraphFixture();
    const ws = exec.getSnapshot();
    const firstEntity = ws.entities[0];
    const firstRelation = ws.relations[0];
    const run = vi.fn().mockResolvedValue({ ok: true });

    render(
      <GraphFactTableView
        ws={ws}
        rules={defaultRules}
        readOnly={false}
        run={run}
      />,
    );

    const nameInput = screen.getByLabelText(`主体名称-${firstEntity.name}`) as HTMLInputElement;
    fireEvent.compositionStart(nameInput);
    fireEvent.change(nameInput, { target: { value: 'TEST-ONLY 新名称' } });
    fireEvent.keyDown(nameInput, { key: 'Enter' });
    expect(run).not.toHaveBeenCalled();

    fireEvent.compositionEnd(nameInput);
    fireEvent.keyDown(nameInput, { key: 'Enter' });

    await waitFor(() => {
      expect(run).toHaveBeenCalledWith({
        type: 'update_entity',
        entity_id: firstEntity.id,
        expected_revision: firstEntity.revision,
        changes: {
          name: 'TEST-ONLY 新名称',
          kind: firstEntity.kind,
          note: firstEntity.note,
        },
      });
    });

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /关系表/ }));
    const labelInput = screen.getByLabelText(`关系说明-${firstRelation.id}`) as HTMLInputElement;
    await user.clear(labelInput);
    await user.type(labelInput, '更新后的说明');
    await user.click(screen.getAllByRole('button', { name: '保存关系' })[0]);

    await waitFor(() => {
      expect(run).toHaveBeenCalledWith(expect.objectContaining({
        type: 'update_relation',
        relation_id: firstRelation.id,
        expected_revision: firstRelation.revision,
      }));
    });
  });

  it('已归档案件禁用表格中的全部编辑与保存控件', () => {
    const exec = buildGraphFixture();
    const ws = exec.getSnapshot();
    const firstEntity = ws.entities[0];

    render(
      <GraphFactTableView
        ws={{ ...ws, archived: true }}
        rules={defaultRules}
        readOnly
        run={vi.fn()}
      />,
    );

    expect(screen.getByText('案件已归档，表格仅可查阅')).toBeTruthy();
    expect((screen.getByLabelText(`主体名称-${firstEntity.name}`) as HTMLInputElement).disabled).toBe(true);
    for (const btn of screen.getAllByRole('button', { name: '保存主体' })) {
      expect((btn as HTMLButtonElement).disabled).toBe(true);
    }
  });

  it('仅修改关系说明时原样保留 attrs（未定币种与无金额币种都不改写）', async () => {
    const exec = buildGraphFixture();
    const ws = exec.getSnapshot();
    const base = ws.relations[0];
    const undefinedCurrency: CaseRelation = {
      ...base,
      attrs: { amount_cents: 25_500, currency: null, share_pct: 12 },
    };
    const noAmount: CaseRelation = {
      ...base,
      id: `${base.id}-no-amount`,
      attrs: { currency: 'USD' },
    };
    const run = vi.fn().mockResolvedValue({ ok: true });

    render(
      <GraphFactTableView
        ws={{ ...ws, relations: [undefinedCurrency, noAmount, ...ws.relations.slice(1)] }}
        rules={defaultRules}
        readOnly={false}
        run={run}
      />,
    );

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /关系表/ }));

    const labelInput = screen.getByLabelText(`关系说明-${undefinedCurrency.id}`) as HTMLInputElement;
    await user.clear(labelInput);
    await user.type(labelInput, '仅改说明');
    await user.click(screen.getAllByRole('button', { name: '保存关系' })[0]);

    await waitFor(() => {
      expect(run).toHaveBeenLastCalledWith(expect.objectContaining({
        type: 'update_relation',
        relation_id: undefinedCurrency.id,
        changes: expect.objectContaining({
          attrs: { amount_cents: 25_500, currency: null, share_pct: 12 },
        }),
      }));
    });

    const labelInput2 = screen.getByLabelText(`关系说明-${noAmount.id}`) as HTMLInputElement;
    await user.clear(labelInput2);
    await user.type(labelInput2, '再改说明');
    await user.click(screen.getAllByRole('button', { name: '保存关系' })[1]);

    await waitFor(() => {
      expect(run).toHaveBeenLastCalledWith(expect.objectContaining({
        type: 'update_relation',
        relation_id: noAmount.id,
        changes: expect.objectContaining({
          attrs: { currency: 'USD' },
        }),
      }));
    });
  });

  it('仅在用户显式编辑币种时才改写币种，金额未动保持原值', async () => {
    const exec = buildGraphFixture();
    const ws = exec.getSnapshot();
    const base = ws.relations[0];
    const target: CaseRelation = { ...base, attrs: { amount_cents: 25_500, currency: null } };
    const run = vi.fn().mockResolvedValue({ ok: true });

    render(
      <GraphFactTableView
        ws={{ ...ws, relations: [target, ...ws.relations.slice(1)] }}
        rules={defaultRules}
        readOnly={false}
        run={run}
      />,
    );

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /关系表/ }));

    const currencyInput = screen.getByLabelText(`币种-${target.id}`) as HTMLInputElement;
    expect(currencyInput.value).toBe('');
    await user.type(currencyInput, 'USD');
    await user.click(screen.getAllByRole('button', { name: '保存关系' })[0]);

    await waitFor(() => {
      expect(run).toHaveBeenLastCalledWith(expect.objectContaining({
        relation_id: target.id,
        changes: expect.objectContaining({
          attrs: { amount_cents: 25_500, currency: 'USD' },
        }),
      }));
    });
  });

  it('仅编辑金额时不把未定币种擅自改成 CNY', async () => {
    const exec = buildGraphFixture();
    const ws = exec.getSnapshot();
    const base = ws.relations[0];
    const target: CaseRelation = { ...base, attrs: { amount_cents: 25_500, currency: null } };
    const run = vi.fn().mockResolvedValue({ ok: true });

    render(
      <GraphFactTableView
        ws={{ ...ws, relations: [target, ...ws.relations.slice(1)] }}
        rules={defaultRules}
        readOnly={false}
        run={run}
      />,
    );

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /关系表/ }));

    const amountInput = screen.getByLabelText(`金额元-${target.id}`) as HTMLInputElement;
    await user.clear(amountInput);
    await user.type(amountInput, '300');
    await user.click(screen.getAllByRole('button', { name: '保存关系' })[0]);

    await waitFor(() => {
      expect(run).toHaveBeenLastCalledWith(expect.objectContaining({
        relation_id: target.id,
        changes: expect.objectContaining({
          attrs: { amount_cents: 30_000, currency: null },
        }),
      }));
    });
  });
});
