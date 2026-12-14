import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { buildGraphSvg } from './exportSvg';
import { buildGraphFixture } from './fixtures';
import { GraphLayerControl, allGraphLayers, edgeLayerMatches } from './GraphLayerControl';
import type { GraphLayerKey } from './GraphLayerControl';
import { buildCanvasModel } from './model';
import { defaultRules } from './rules';

afterEach(cleanup);

describe('GIS 同坐标多图层叠放（P2-G1 / TP-2.10）', () => {
  it('按关系种类和争议状态准确匹配 5 个图层并支持勾选与全选回调', async () => {
    expect(edgeLayerMatches({ kind: 'equity_control', credibility: 'evidenced' }, new Set<GraphLayerKey>(['equity_control']))).toBe(true);
    expect(edgeLayerMatches({ kind: 'fund_flow', credibility: 'evidenced' }, new Set<GraphLayerKey>(['equity_control']))).toBe(false);
    expect(edgeLayerMatches({ kind: 'fund_flow', credibility: 'suspected' }, new Set<GraphLayerKey>(['disputed']))).toBe(true);

    const onToggleLayer = vi.fn();
    const onSelectAll = vi.fn();
    const onChangeMode = vi.fn();
    render(
      <GraphLayerControl
        activeLayers={allGraphLayers()}
        onToggleLayer={onToggleLayer}
        onSelectAll={onSelectAll}
        inactiveMode="dim"
        onChangeMode={onChangeMode}
      />,
    );

    const user = userEvent.setup();
    await user.click(screen.getByLabelText('资金流向层'));
    expect(onToggleLayer).toHaveBeenCalledWith('fund_flow');

    await user.click(screen.getByRole('button', { name: '全选图层' }));
    expect(onSelectAll).toHaveBeenCalledTimes(1);

    await user.selectOptions(screen.getByLabelText('非激活图层显示方式'), 'hide');
    expect(onChangeMode).toHaveBeenCalledWith('hide');
  });

  it('导出 SVG 锁死节点坐标不变，非激活图层支持 15% 透明叠放与隐藏模式', () => {
    const exec = buildGraphFixture();
    const ws = exec.getSnapshot();
    const graph = ws.graphs.find((item) => item.title === '股权与实控关系')!;
    const model = buildCanvasModel(ws, graph.id);
    const firstNode = model.nodes[0];

    const onlyEquity = new Set<GraphLayerKey>(['equity_control']);
    const dimmed = buildGraphSvg({
      title: graph.title,
      caseTitle: ws.case_title,
      model,
      rules: defaultRules,
      activeLayers: onlyEquity,
      inactiveLayerMode: 'dim',
    });
    const hidden = buildGraphSvg({
      title: graph.title,
      caseTitle: ws.case_title,
      model,
      rules: defaultRules,
      activeLayers: onlyEquity,
      inactiveLayerMode: 'hide',
    });

    expect(dimmed.svg).toContain('opacity="0.15"');
    expect(dimmed.svg).toContain(firstNode.name);
    expect(hidden.svg).not.toContain('opacity="0.15"');
    expect(hidden.svg).toContain(firstNode.name);
  });

  it('全选图层时所有现行关系类型都保持可见，未来新类型默认不被误隐藏', () => {
    const all = allGraphLayers();
    for (const kind of defaultRules.relation_kinds) {
      expect(edgeLayerMatches({ kind: kind.value, credibility: 'evidenced' }, all)).toBe(true);
    }
    // 未来新增的关系类型不在映射表内，也不应默认变暗/隐藏。
    expect(edgeLayerMatches({ kind: 'future_relation_kind', credibility: 'evidenced' }, all)).toBe(true);
    expect(edgeLayerMatches({ kind: 'future_relation_kind', credibility: 'evidenced' }, new Set<GraphLayerKey>())).toBe(true);
  });

  it('office_rep 与 kinship 归入强指纹暗线层，现有明确分组保持不变', () => {
    const affiliate = new Set<GraphLayerKey>(['affiliate_bridge']);
    const equity = new Set<GraphLayerKey>(['equity_control']);
    const contract = new Set<GraphLayerKey>(['contract']);
    const fund = new Set<GraphLayerKey>(['fund_flow']);

    expect(edgeLayerMatches({ kind: 'office_rep', credibility: 'evidenced' }, affiliate)).toBe(true);
    expect(edgeLayerMatches({ kind: 'kinship', credibility: 'evidenced' }, affiliate)).toBe(true);
    expect(edgeLayerMatches({ kind: 'office_rep', credibility: 'evidenced' }, equity)).toBe(false);
    expect(edgeLayerMatches({ kind: 'kinship', credibility: 'evidenced' }, equity)).toBe(false);

    expect(edgeLayerMatches({ kind: 'equity_control', credibility: 'evidenced' }, equity)).toBe(true);
    for (const kind of ['contract', 'debt', 'guarantee']) {
      expect(edgeLayerMatches({ kind, credibility: 'evidenced' }, contract)).toBe(true);
    }
    expect(edgeLayerMatches({ kind: 'fund_flow', credibility: 'evidenced' }, fund)).toBe(true);
    for (const kind of ['affiliate', 'agency', 'other']) {
      expect(edgeLayerMatches({ kind, credibility: 'evidenced' }, affiliate)).toBe(true);
    }
  });
});
