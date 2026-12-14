/**
 * GIS 风格同坐标多图层控制（P2-G1 / TP-2.10）：
 * 锁死主体节点 (x, y) 坐标，仅按关系维度控制透明叠放或显隐。
 */
export type GraphLayerKey =
  | 'equity_control'
  | 'contract'
  | 'fund_flow'
  | 'affiliate_bridge'
  | 'disputed';

export type InactiveLayerMode = 'dim' | 'hide';

export interface GraphLayerOption {
  key: GraphLayerKey;
  label: string;
}

export const GRAPH_LAYER_OPTIONS: readonly GraphLayerOption[] = [
  { key: 'equity_control', label: '股权控制层' },
  { key: 'contract', label: '合同契约层' },
  { key: 'fund_flow', label: '资金流向层' },
  { key: 'affiliate_bridge', label: '强指纹暗线层' },
  { key: 'disputed', label: '争议待核层' },
];

export function allGraphLayers(): Set<GraphLayerKey> {
  return new Set(GRAPH_LAYER_OPTIONS.map((item) => item.key));
}

/** 关系类型到图层的显式分组；新增类型未登记时默认保持可见，避免被误隐藏。 */
const RELATION_KIND_LAYER: Record<string, GraphLayerKey | undefined> = {
  equity_control: 'equity_control',
  contract: 'contract',
  debt: 'contract',
  guarantee: 'contract',
  fund_flow: 'fund_flow',
  affiliate: 'affiliate_bridge',
  agency: 'affiliate_bridge',
  other: 'affiliate_bridge',
  office_rep: 'affiliate_bridge',
  kinship: 'affiliate_bridge',
};

export function edgeLayerMatches(
  edge: { kind: string; credibility: string },
  activeLayers: ReadonlySet<GraphLayerKey>,
): boolean {
  if (activeLayers.has('disputed') && (edge.credibility === 'suspected' || edge.credibility === 'disputed')) {
    return true;
  }
  const layer = RELATION_KIND_LAYER[edge.kind];
  // 未知/未来新增的关系类型不参与图层过滤，始终可见。
  if (layer === undefined) return true;
  return activeLayers.has(layer);
}

export function GraphLayerControl({
  activeLayers,
  onToggleLayer,
  onSelectAll,
  inactiveMode,
  onChangeMode,
}: {
  activeLayers: ReadonlySet<GraphLayerKey>;
  onToggleLayer: (key: GraphLayerKey) => void;
  onSelectAll: () => void;
  inactiveMode: InactiveLayerMode;
  onChangeMode: (mode: InactiveLayerMode) => void;
}) {
  return (
    <div
      className="graph-layer-control"
      role="group"
      aria-label="同坐标多图层叠放"
      style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center', fontSize: 12 }}
    >
      <span className="muted">图层：</span>
      {GRAPH_LAYER_OPTIONS.map((opt) => (
        <label key={opt.key} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, cursor: 'pointer' }}>
          <input
            type="checkbox"
            checked={activeLayers.has(opt.key)}
            onChange={() => onToggleLayer(opt.key)}
          />
          {opt.label}
        </label>
      ))}
      <button type="button" onClick={onSelectAll}>全选图层</button>
      <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
        <span className="muted">非激活层：</span>
        <select
          aria-label="非激活图层显示方式"
          value={inactiveMode}
          onChange={(e) => onChangeMode(e.target.value as InactiveLayerMode)}
        >
          <option value="dim">15% 透明叠放</option>
          <option value="hide">隐藏未选图层</option>
        </select>
      </label>
    </div>
  );
}
