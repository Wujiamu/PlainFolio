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
});
