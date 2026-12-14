import { describe, expect, it } from 'vitest';
import { buildGraphFixture } from './fixtures';
import { buildCanvasModel } from './model';
import { buildFundFlowSvg, buildGraphSvg, exportFileName, projectCanvasModel, textWidth } from './exportSvg';
import type { FundFlowSvgMark } from './exportSvg';
import type { CanvasModel } from './types';
import { defaultRules } from './rules';

function modelOfFixture() {
  const exec = buildGraphFixture();
  const ws = exec.getSnapshot();
  const graph = ws.graphs.find((item) => item.title === '股权与实控关系')!;
  return { model: buildCanvasModel(ws, graph.id), graph };
}

describe('带图例的 SVG 导出', () => {
  it('包含标题、主体、四档图例与线型；证据编号进入边标签', () => {
    const { model, graph } = modelOfFixture();
    const { svg, width, height } = buildGraphSvg({
      title: graph.title,
      caseTitle: 'TEST-ONLY 甲公司诉乙公司股权与担保纠纷案',
      model,
      rules: defaultRules,
      generatedAt: '2026-11-21 10:00',
      showWorkingLabels: true,
    });
    expect(width).toBeGreaterThan(700);
    expect(height).toBeGreaterThan(400);
    expect(svg).toContain('股权与实控关系');
    expect(svg).toContain('TEST-ONLY 甲公司');
    expect(svg).toContain('TEST-ONLY 张三');
    expect(svg).toContain('证据1-1 第2页');
    // 四档图例齐全，线型与规则一致。
    for (const rule of defaultRules.credibility) {
      expect(svg).toContain(rule.label);
      expect(svg).toContain(`stroke="${rule.stroke}"`);
      if (rule.dash) expect(svg).toContain(`stroke-dasharray="${rule.dash}"`);
    }
    // 有向边带箭头 marker。
    expect(svg).toContain('marker-end="url(#arrow-evidenced)"');
    expect(svg).toContain('已排除');
    expect(svg).toContain('内部工作图');
    expect(svg).toContain('<metadata>');
    expect(svg).toContain('<dc:creator>PlainFolio (素章)</dc:creator>');
    expect(svg).toContain(`<dc:title>${graph.title}</dc:title>`);
    expect(svg.startsWith('<svg')).toBe(true);
    expect(svg.endsWith('</svg>')).toBe(true);
  });

  it.each(['client', 'court'] as const)('对外态 %s 仅使用投影中的编号和对象', (profile) => {
    const { model } = modelOfFixture();
    const edge = model.edges.find((item) => item.credibility === 'evidenced' && item.source_labels.length)!;
    const keptIds = new Set([edge.id, edge.source, edge.target]);
    const { svg } = buildGraphSvg({
      title: 'TEST-ONLY 可导出图',
      caseTitle: 'TEST-ONLY',
      model,
      rules: defaultRules,
      projection: {
        profile,
        includedIds: keptIds,
        references: [
          { targetId: edge.id, index: 1, label: '证据4-2 第2页 <摘录>' },
          { targetId: 'excluded-id', index: 2, label: 'TEST-ONLY 排除项' },
        ],
        version: '快照 v2',
        notice: '含待查项',
      },
    });
    expect(svg).toContain('[1]');
    expect(svg).toContain('[1] 证据4-2 第2页 &lt;摘录&gt;');
    expect(svg).toContain('快照 v2');
    expect(svg).toContain('含待查项');
    expect(svg).not.toContain('证据1-1 第2页');
    expect(svg).not.toContain('TEST-ONLY 排除项');
    expect(svg).not.toContain('待确认');
    expect(svg).not.toContain('arrow-ruled_out');
  });

  it('特殊字符被转义，文件名可读且去掉非法字符', () => {
    const { model } = modelOfFixture();
    const { svg } = buildGraphSvg({
      title: 'A&B <关系> "图"',
      caseTitle: "O'Neil 案",
      model,
      rules: defaultRules,
    });
    expect(svg).toContain('A&amp;B &lt;关系&gt; &quot;图&quot;');
    expect(svg).toContain('<dc:title>A&amp;B &lt;关系&gt; &quot;图&quot;</dc:title>');
    expect(svg).toContain('<dc:creator>PlainFolio (素章)</dc:creator>');
    expect(svg).toContain('O&apos;Neil 案');
    expect(exportFileName('股权与实控关系', 'svg', new Date('2026-11-21T02:00:00Z')))
      .toBe('股权与实控关系-2026-11-21.svg');
    expect(exportFileName('a/b:c d', 'png', new Date('2026-11-21T02:00:00Z')))
      .toBe('a-b-c-d-2026-11-21.png');
  });

  it('过滤已排除关系/待确认徽标/工作别名并截断超 12 条脚注', () => {
    const { model } = modelOfFixture();
    const firstEvidenced = model.edges.find((e) => e.credibility === 'evidenced')!;
    const mutatedModel = {
      ...model,
      nodes: model.nodes.map((n, idx) => (idx === 0
        ? { ...n, pending: true, aliases: ['内部密称不应外泄'] }
        : n)),
      edges: [
        firstEvidenced,
        {
          ...firstEvidenced,
          id: 'edge-ruled-out',
          credibility: 'ruled_out' as const,
          label: '内部已排除边不应导出',
          source_labels: [],
        },
        {
          ...firstEvidenced,
          id: 'edge-suspected',
          credibility: 'suspected' as const,
          label: '待证关联（待举证主张）',
          source_labels: [],
        },
      ],
    };
    const refs = Array.from({ length: 14 }, (_, idx) => ({
      targetId: idx % 2 === 0 ? firstEvidenced.id : 'edge-suspected',
      index: idx + 1,
      label: `证据1-${idx + 1}`,
    }));
    const { svg } = buildGraphSvg({
      title: '外发合规图',
      caseTitle: 'TEST-ONLY 案',
      model: mutatedModel,
      rules: defaultRules,
      projection: {
        profile: 'court',
        includedIds: new Set([
          firstEvidenced.source,
          firstEvidenced.target,
          firstEvidenced.id,
          'edge-suspected',
        ]),
        references: refs,
      },
    });
    expect(svg).not.toContain('内部已排除边不应导出');
    expect(svg).not.toContain('内部密称不应外泄');
    expect(svg).not.toContain('>待确认<');
    expect(svg).toContain('待举证主张');
    expect(svg).toContain('证据1-12');
    expect(svg).not.toContain('证据1-13');
    expect(svg).toContain('完整编号见引用索引附表');
  });
});

type FundBucket = Parameters<typeof buildFundFlowSvg>[0]['bucket'];

function fundBucket(flows: FundBucket['flows']): FundBucket {
  const ids = new Set<string>();
  for (const flow of flows) {
    ids.add(flow.from_id);
    ids.add(flow.to_id);
  }
  return {
    flows,
    entity_balances: [...ids].map((id) => ({
      entity_id: id, inflow_cents: 0, outflow_cents: 0, net_cents: 0,
    })),
    cycles: [],
    unpriced_edge_ids: [],
  };
}

function flowCurves(svg: string) {
  return [...svg.matchAll(
    /<path d="M ([-\d.]+) ([-\d.]+) Q ([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+)"/g,
  )].map((m) => ({
    sx: Number(m[1]), sy: Number(m[2]),
    cx: Number(m[3]), cy: Number(m[4]),
    tx: Number(m[5]), ty: Number(m[6]),
  }));
}

function amountLabels(svg: string) {
  return [...svg.matchAll(
    /<text x="([-\d.]+)" y="([-\d.]+)" text-anchor="middle" font-size="11" font-weight="600"[^>]*>([^<]*)<\/text>/g,
  )].map((m) => ({ x: Number(m[1]), y: Number(m[2]), text: m[3] }));
}

function nodeRects(svg: string) {
  return [...svg.matchAll(
    /<rect x="([-\d.]+)" y="([-\d.]+)" width="148" height="48"/g,
  )].map((m) => ({ x: Number(m[1]), y: Number(m[2]) }));
}

function onNodeBoundary(px: number, py: number, rect: { x: number; y: number }): boolean {
  const cx = rect.x + 74;
  const cy = rect.y + 24;
  const onVertical = Math.abs(Math.abs(px - cx) - 74) < 0.2 && Math.abs(py - cy) <= 24.2;
  const onHorizontal = Math.abs(Math.abs(py - cy) - 24) < 0.2 && Math.abs(px - cx) <= 74.2;
  return onVertical || onHorizontal;
}

describe('资金流向专项 SVG 有向边', () => {
  it('A↔B 双向边分开路径与标签，箭头落在可见节点边界', () => {
    const bucket = fundBucket([
      { from_id: 'a', to_id: 'b', total_cents: 1_234_500, edge_ids: ['e-ab'], count: 1 },
      { from_id: 'b', to_id: 'a', total_cents: 500_000, edge_ids: ['e-ba'], count: 1 },
    ]);
    const { svg, width: canvasWidth, height: canvasHeight } = buildFundFlowSvg({
      title: 'TEST-ONLY 资金流向',
      caseTitle: 'TEST-ONLY 案',
      currency: 'CNY',
      bucket,
      entityNames: { a: 'TEST-ONLY A', b: 'TEST-ONLY B' },
    });

    const curves = flowCurves(svg);
    expect(curves).toHaveLength(2);
    const [forward, reverse] = curves;

    // 两条反向边不再共用控制点/弧线。
    expect(Math.hypot(forward.cx - reverse.cx, forward.cy - reverse.cy)).toBeGreaterThan(20);
    // 方向相反：A 在上、B 在下。
    expect(forward.sy).toBeLessThan(forward.ty);
    expect(reverse.sy).toBeGreaterThan(reverse.ty);

    // 金额标签各自落在不同弧线上，不再同坐标。
    const labels = amountLabels(svg);
    expect(labels).toHaveLength(2);
    expect(labels.map((item) => item.text)).toEqual(
      expect.arrayContaining(['12,345.00', '5,000.00']),
    );

    // 按实际文本所需宽高比较最小间距：要么水平投影不重叠，要么垂直投影不重叠。
    const fontSize = 11;
    const lineHeight = fontSize + 1;
    const gap = 6;
    const [labelA, labelB] = labels;
    const widthA = textWidth(labelA.text, fontSize);
    const widthB = textWidth(labelB.text, fontSize);
    expect(widthA).toBeGreaterThan(40);
    expect(widthB).toBeGreaterThan(40);
    const dx = Math.abs(labelA.x - labelB.x);
    const dy = Math.abs(labelA.y - labelB.y);
    const clearHorizontally = dx >= (widthA + widthB) / 2 + gap;
    const clearVertically = dy >= lineHeight + gap;
    expect(clearHorizontally || clearVertically).toBe(true);

    // 标签不超出 SVG 画布（text-anchor=middle，按半宽与行高留边）。
    for (const [label, labelWidth] of [[labelA, widthA], [labelB, widthB]] as const) {
      expect(label.x - labelWidth / 2).toBeGreaterThanOrEqual(0);
      expect(label.x + labelWidth / 2).toBeLessThanOrEqual(canvasWidth);
      expect(label.y - lineHeight).toBeGreaterThanOrEqual(0);
      expect(label.y).toBeLessThanOrEqual(canvasHeight);
    }

    // 方向明确：A→B 的标签落在靠近 A（上方起点）一侧，B→A 的落在靠近 B 一侧。
    const forwardLabel = labelA.text === '12,345.00' ? labelA : labelB;
    const reverseLabel = forwardLabel === labelA ? labelB : labelA;
    expect(forwardLabel.y).toBeLessThan(forward.sy + (forward.ty - forward.sy) * 0.5);
    expect(reverseLabel.y).toBeGreaterThan(reverse.sy + (reverse.ty - reverse.sy) * 0.5);

    // 箭头端点位于可见节点边界，而不是节点中心/内部。
    const rects = nodeRects(svg);
    expect(rects).toHaveLength(2);
    expect(onNodeBoundary(forward.sx, forward.sy, rects[0])).toBe(true);
    expect(onNodeBoundary(forward.tx, forward.ty, rects[1])).toBe(true);
    expect(onNodeBoundary(reverse.sx, reverse.sy, rects[1])).toBe(true);
    expect(onNodeBoundary(reverse.tx, reverse.ty, rects[0])).toBe(true);
  });

  it('单向资金边保持单条路径、箭头与金额标签', () => {
    const bucket = fundBucket([
      { from_id: 'a', to_id: 'b', total_cents: 100_000, edge_ids: ['e-ab'], count: 1 },
    ]);
    const { svg } = buildFundFlowSvg({
      title: 'TEST-ONLY 单向资金',
      caseTitle: 'TEST-ONLY 案',
      currency: 'CNY',
      bucket,
      entityNames: { a: 'TEST-ONLY A', b: 'TEST-ONLY B' },
    });

    expect(flowCurves(svg)).toHaveLength(1);
    expect(svg).toContain('marker-end="url(#ff-arrow)"');
    expect(amountLabels(svg).map((item) => item.text)).toEqual(['1,000.00']);
  });
});

describe('资金流向 SVG 的对外标注', () => {
  it('标注档案/快照版本与引用索引；金额未填与无向不写箭头', () => {
    const marks = new Map<string, FundFlowSvgMark>([
      ['e-cny', { indexes: [3], unpriced: false, undirected: false, heldForProof: false }],
      ['e-unpriced', { indexes: [4], unpriced: true, undirected: false, heldForProof: true }],
      ['e-undirected', { indexes: [5], unpriced: false, undirected: true, heldForProof: false }],
      ['e-mixed', { indexes: [6], unpriced: false, undirected: false, heldForProof: false }],
      ['e-mixed-gap', { indexes: [7], unpriced: true, undirected: false, heldForProof: false }],
    ]);
    const { svg, height } = buildFundFlowSvg({
      title: 'TEST-ONLY 资金图',
      caseTitle: 'TEST-ONLY 案',
      currency: 'CNY',
      bucket: {
        flows: [
          { from_id: 'A', to_id: 'B', total_cents: 12_000, edge_ids: ['e-cny'], count: 1 },
          { from_id: 'B', to_id: 'A', total_cents: 0, edge_ids: ['e-unpriced'], count: 1 },
          { from_id: 'A', to_id: 'C', total_cents: 0, edge_ids: ['e-undirected'], count: 1 },
          { from_id: 'D', to_id: 'A', total_cents: 5_000, edge_ids: ['e-mixed', 'e-mixed-gap'], count: 2 },
        ],
        entity_balances: [
          { entity_id: 'A', inflow_cents: 5_000, outflow_cents: 12_000, net_cents: -7_000 },
          { entity_id: 'B', inflow_cents: 12_000, outflow_cents: 0, net_cents: 12_000 },
          { entity_id: 'C', inflow_cents: 0, outflow_cents: 0, net_cents: 0 },
          { entity_id: 'D', inflow_cents: 0, outflow_cents: 5_000, net_cents: -5_000 },
        ],
        cycles: [],
        unpriced_edge_ids: ['e-unpriced', 'e-mixed-gap'],
      },
      entityNames: { A: 'TEST-ONLY 甲', B: 'TEST-ONLY 乙', C: 'TEST-ONLY 丙', D: 'TEST-ONLY 丁' },
      metadata: {
        profile: 'court',
        version: '快照 v2',
        digest: 'a'.repeat(64),
        marks,
      },
    });
    // 对外标识：档案、冻结版本、摘要与已豁免待举证条数。
    expect(svg).toContain('当庭呈递版');
    expect(svg).toContain('快照 v2');
    expect(svg).toContain(`摘要 ${'a'.repeat(12)}`);
    expect(svg).toContain('已豁免待举证 1 条');
    // 有价边照旧；单纯未定价写「金额未填」；有价有缺保留已知额并标缺口。
    expect(svg).toContain('120.00');
    expect(svg).toContain('金额未填');
    expect(svg).toContain('50.00（含未标价）');
    expect(svg).not.toContain('0.00（未标价）');
    // 无向：虚线、无方向箭头、端点用破折号，且不写金额数字。
    expect(svg).toContain('方向未定');
    expect(svg.match(/marker-end="url\(#ff-arrow\)"/g) ?? []).toHaveLength(3);
    expect(svg).toContain('stroke-dasharray="6 4"');
    expect(svg).toContain('[5] TEST-ONLY 甲 — TEST-ONLY 丙：方向未定');
    expect(svg).toContain('[4] TEST-ONLY 乙 → TEST-ONLY 甲：金额未填、待举证主张');
    expect(svg).toContain('[6] [7] TEST-ONLY 丁 → TEST-ONLY 甲：含未标价');
    expect(svg).not.toContain('0.00（方向未定）');
    expect(height).toBeGreaterThan(460);
  });

  it('普通有价边与主体索引都进脚注；无向且未填金额同时提示两项', () => {
    const marks = new Map<string, FundFlowSvgMark>([
      ['e-normal', { indexes: [1], unpriced: false, undirected: false, heldForProof: false }],
      ['e-undirected-unpriced', { indexes: [2], unpriced: true, undirected: true, heldForProof: false }],
    ]);
    const entityIndexes = new Map<string, number[]>([
      ['A', [3]],
      ['B', []],
    ]);
    const { svg } = buildFundFlowSvg({
      title: 'TEST-ONLY 索引', caseTitle: 'TEST-ONLY 案', currency: 'CNY',
      bucket: {
        flows: [
          { from_id: 'A', to_id: 'B', total_cents: 12_000, edge_ids: ['e-normal'], count: 1 },
          { from_id: 'B', to_id: 'A', total_cents: 0, edge_ids: ['e-undirected-unpriced'], count: 1 },
        ],
        entity_balances: [
          { entity_id: 'A', inflow_cents: 0, outflow_cents: 12_000, net_cents: -12_000 },
          { entity_id: 'B', inflow_cents: 12_000, outflow_cents: 0, net_cents: 12_000 },
        ],
        cycles: [],
        unpriced_edge_ids: ['e-undirected-unpriced'],
      },
      entityNames: { A: 'TEST-ONLY 甲', B: 'TEST-ONLY 乙' },
      metadata: { profile: 'client', marks, entityIndexes },
    });
    // 普通有价边也带索引进脚注，而不只是异常边。
    expect(svg).toContain('[1] TEST-ONLY 甲 → TEST-ONLY 乙');
    // 无向且未填金额：金额标签与脚注同时提示两项。
    expect(svg).toContain('金额未填（方向未定）');
    expect(svg).toContain('[2] TEST-ONLY 乙 — TEST-ONLY 甲：金额未填、方向未定');
    // 实际绘制的主体带引用索引；无索引的主体不编号。
    expect(svg).toContain('[3] TEST-ONLY 甲（主体）');
    expect(svg).not.toContain('TEST-ONLY 乙（主体）');
  });
});

describe('导出模型以服务端断言为准', () => {
  it('节点标题、边标签/方向/来源取新断言，旧 ws 只提供缺失布局', () => {
    const base: CanvasModel = {
      nodes: [{
        id: 'n1', node_id: 'n1', entity_id: 'n1', name: 'TEST-ONLY 旧称呼', kind: 'person',
        roles: ['股东'], aliases: ['TEST-ONLY 旧别名'], x: 10, y: 20, group_id: null,
        source_labels: ['TEST-ONLY 旧证据1-1'], source_count: 1, pending: false, accepted: false,
      }],
      edges: [{
        id: 'e1', relation_id: 'e1', source: 'n1', target: 'n2', from_entity_id: 'n1',
        to_entity_id: 'n2', kind: 'contract', label: 'TEST-ONLY 旧标签',
        credibility: 'evidenced', directed: true, source_labels: ['TEST-ONLY 旧证据1-2'],
        pending: false, accepted: false,
      }],
      groups: [],
    };
    const model = projectCanvasModel(base, [
      {
        target_id: 'n1', display: 'TEST-ONLY 新甲', object_type: 'entity', kind: 'org',
        roles: [], sources: [{ evidence_labels: ['证据2-1 第3页'] }],
      },
      { target_id: 'n2', display: 'TEST-ONLY 新乙', object_type: 'entity', kind: 'org' },
      {
        target_id: 'e1', display: 'TEST-ONLY 新甲 — TEST-ONLY 新乙 · 股权 · 采购合同',
        object_type: 'relation', kind: 'equity_control', credibility: 'suspected',
        from_entity_id: 'n1', to_entity_id: 'n2', directed: false, held_for_proof: true,
        sources: [{ evidence_labels: ['证据2-2'] }],
      },
    ], (kind) => (kind === 'equity_control' ? '股权' : kind));
    expect(model.nodes).toHaveLength(2);
    expect(model.nodes[0]).toMatchObject({
      id: 'n1', name: 'TEST-ONLY 新甲', kind: 'org', x: 10, y: 20,
      source_labels: ['证据2-1 第3页'], aliases: [],
    });
    // 断言缺失布局时回退为 0，旧 ws 只提供 x/y。
    expect(model.nodes[1]).toMatchObject({ id: 'n2', name: 'TEST-ONLY 新乙', x: 0, y: 0 });
    // 标签从同一响应拆回「标签」部分，端点与类型不重复；无向按服务端口径。
    expect(model.edges[0]).toMatchObject({
      id: 'e1', label: '采购合同（待举证主张）', kind: 'equity_control',
      directed: false, credibility: 'suspected', source_labels: ['证据2-2'],
      from_entity_id: 'n1', to_entity_id: 'n2',
    });
    // 旧 ws 的标题/别名/标签/来源不泄入导出模型。
    const dumped = JSON.stringify(model);
    for (const stale of ['旧称呼', '旧别名', '旧标签', '旧证据1-1', '旧证据1-2']) {
      expect(dumped).not.toContain(stale);
    }
  });

  it('服务端显式空 roles 永远覆盖旧画布角色', () => {
    const base: CanvasModel = {
      nodes: [{
        id: 'n1', node_id: 'n1', entity_id: 'n1', name: 'TEST-ONLY 旧称呼', kind: 'person',
        roles: ['股东', '法定代表人'], aliases: [], x: 0, y: 0, group_id: null,
        source_labels: [], source_count: 0, pending: false, accepted: false,
      }],
      edges: [],
      groups: [],
    };
    const model = projectCanvasModel(base, [
      { target_id: 'n1', display: 'TEST-ONLY 新甲', object_type: 'entity', kind: 'org', roles: [] },
    ]);
    // 空数组是有效内容，不能被旧画布角色顶替。
    expect(model.nodes[0].roles).toEqual([]);
  });
});
