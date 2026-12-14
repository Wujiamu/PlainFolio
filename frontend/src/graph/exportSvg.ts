/**
 * 关系图 SVG 和 PNG 使用同一份导出投影。
 * 纯函数生成 SVG（可单测），PNG 在浏览器里把同一份 SVG 画到 canvas。
 * 图例的四档线型来自规则配置，导出与屏幕一致。
 */
import { credibilityRule, entityKindLabel, relationKindLabel, roleLabel } from './rules';
import { edgeLayerMatches } from './GraphLayerControl';
import type { GraphLayerKey, InactiveLayerMode } from './GraphLayerControl';
import type { CanvasEdge, CanvasGroup, CanvasModel, CanvasNode, GraphRules } from './types';
import type { FundFlowAnalysisOut } from '../api/endpoints';
import { NODE_HEIGHT, NODE_WIDTH } from './layout';
import { buildSvgMetadata, EXPORT_SVG_FONT_FAMILY } from '../ui/exportMeta';

const PAD = 36;
const HEADER = 78;
const LEGEND = 118;
const FONT = EXPORT_SVG_FONT_FAMILY;

export interface GraphExportReference {
  targetId: string;
  index: number;
  label: string;
}

export interface GraphExportProjection {
  profile: 'client' | 'court';
  /** 由服务端过滤后的图对象，不从现行画布推断。 */
  includedIds: ReadonlySet<string>;
  references: readonly GraphExportReference[];
  version?: string;
  notice?: string;
}

export interface ExportInput {
  title: string;
  caseTitle: string;
  model: CanvasModel;
  rules: GraphRules;
  note?: string;
  generatedAt?: string;
  projection?: GraphExportProjection;
  showWorkingLabels?: boolean;
  activeLayers?: ReadonlySet<GraphLayerKey>;
  inactiveLayerMode?: InactiveLayerMode;
}

function escapeXml(value: string): string {
  return value.replace(/[&<>"']/g, (char) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&apos;',
  })[char] ?? char);
}

/** 估算 SVG 文本宽度：CJK 按 1 em、其余按 0.56 em。导出与测试共用同一口径。 */
export function textWidth(text: string, size: number): number {
  let units = 0;
  for (const char of text) {
    units += /[\u2e80-\u9fff\uff00-\uffef]/.test(char) ? 1 : 0.56;
  }
  return units * size;
}

function truncate(text: string, maxWidth: number, size: number): string {
  if (textWidth(text, size) <= maxWidth) return text;
  let result = '';
  for (const char of text) {
    if (textWidth(`${result}${char}…`, size) > maxWidth) break;
    result += char;
  }
  return `${result}…`;
}

/**
 * 断言的最小形状：导出的节点标题、边标签/方向/来源都取自服务端同一响应，
 * 旧画布（工作区或选定快照）只提供断言缺失的布局。
 */
export interface ProjectableAssertion {
  target_id: string;
  display: string;
  object_type: 'entity' | 'relation' | 'claim';
  kind: string;
  credibility?: string | null;
  from_entity_id?: string | null;
  to_entity_id?: string | null;
  directed?: boolean;
  x?: number | null;
  y?: number | null;
  roles?: string[];
  held_for_proof?: boolean;
  sources?: { evidence_labels?: string[] }[];
}

function assertionSourceLabels(assertion: ProjectableAssertion): string[] {
  return (assertion.sources ?? []).flatMap((source) => source.evidence_labels ?? []);
}

/**
 * 用同一响应里的 assertions 组装导出模型：内容（标题/标签/方向/来源/范围）一律
 * 来自服务端，布局（x/y、分组）才回退到旧画布，旧 ws 的节点与边不再泄入。
 *
 * 关系断言的 ``display`` 是服务端caption（「甲 → 乙 · 类型 · 标签」）；这里按同一
 * 格式拆回「标签」部分，避免导出时把端点与类型重复打印两遍。
 */
export function projectCanvasModel(base: CanvasModel,
                                   assertions: readonly ProjectableAssertion[],
                                   kindLabelOf?: (kind: string) => string): CanvasModel {
  const nodeLayout = new Map(base.nodes.map((node) => [node.id, node]));
  const edgeLayout = new Map(base.edges.map((edge) => [edge.id, edge]));
  const entityNames = new Map(assertions
    .filter((assertion) => assertion.object_type === 'entity')
    .map((assertion) => [assertion.target_id, assertion.display]));
  const relationLabel = (assertion: ProjectableAssertion): string => {
    const from = assertion.from_entity_id ? entityNames.get(assertion.from_entity_id) : undefined;
    const to = assertion.to_entity_id ? entityNames.get(assertion.to_entity_id) : undefined;
    const prefix = from && to ? `${from} ${assertion.directed ? '→' : '—'} ${to}` : '';
    if (!prefix || !assertion.display.startsWith(prefix)) return assertion.display;
    let rest = assertion.display.slice(prefix.length);
    if (rest.startsWith(' · ')) rest = rest.slice(3);
    const kindText = kindLabelOf?.(assertion.kind);
    if (kindText && rest.startsWith(kindText)) rest = rest.slice(kindText.length);
    if (rest.startsWith(' · ')) rest = rest.slice(3);
    return rest;
  };
  const nodes: CanvasNode[] = assertions
    .filter((assertion) => assertion.object_type === 'entity')
    .map((assertion) => {
      const layout = nodeLayout.get(assertion.target_id);
      return {
        id: assertion.target_id,
        node_id: assertion.target_id,
        entity_id: assertion.target_id,
        name: assertion.display,
        kind: assertion.kind,
        // 服务端角色为准：显式空数组也覆盖旧画布，只有字段缺省时才回退布局。
        roles: assertion.roles ?? layout?.roles ?? [],
        // 别名属于内容，不来自旧工作区；这里只用旧画布的布局。
        aliases: [],
        x: assertion.x ?? layout?.x ?? 0,
        y: assertion.y ?? layout?.y ?? 0,
        group_id: layout?.group_id ?? null,
        source_labels: assertionSourceLabels(assertion),
        source_count: (assertion.sources ?? []).length,
        pending: false,
        accepted: false,
      };
    });
  const edges: CanvasEdge[] = assertions
    .filter((assertion) => assertion.object_type === 'relation')
    .map((assertion) => {
      const layout = edgeLayout.get(assertion.target_id);
      const text = relationLabel(assertion);
      return {
        id: assertion.target_id,
        relation_id: assertion.target_id,
        source: assertion.from_entity_id ?? layout?.source ?? '',
        target: assertion.to_entity_id ?? layout?.target ?? '',
        from_entity_id: assertion.from_entity_id ?? layout?.from_entity_id ?? '',
        to_entity_id: assertion.to_entity_id ?? layout?.to_entity_id ?? '',
        kind: assertion.kind,
        label: !assertion.held_for_proof ? text
          : text ? `${text}（待举证主张）` : '待举证主张',
        credibility: (assertion.credibility ?? layout?.credibility
          ?? 'suspected') as CanvasEdge['credibility'],
        directed: assertion.directed ?? layout?.directed ?? false,
        source_labels: assertionSourceLabels(assertion),
        pending: false,
        accepted: false,
      };
    });
  return { nodes, edges, groups: base.groups };
}

function nodeRect(node: CanvasNode): { x: number; y: number; w: number; h: number } {
  return { x: node.x, y: node.y, w: NODE_WIDTH, h: NODE_HEIGHT };
}

function groupRect(group: CanvasGroup): { x: number; y: number; w: number; h: number } {
  return { x: group.x, y: group.y, w: group.width, h: group.height };
}

function borderPoint(node: CanvasNode, towardX: number, towardY: number): { x: number; y: number } {
  const cx = node.x + NODE_WIDTH / 2;
  const cy = node.y + NODE_HEIGHT / 2;
  const dx = towardX - cx;
  const dy = towardY - cy;
  if (dx === 0 && dy === 0) return { x: cx, y: cy };
  const scale = Math.min((NODE_WIDTH / 2) / Math.abs(dx || 1e-6),
    (NODE_HEIGHT / 2) / Math.abs(dy || 1e-6));
  return { x: cx + dx * scale, y: cy + dy * scale };
}

/** 矩形节点边界上的落点：从中心朝目标方向与可见边框求交。 */
function boxBorderPoint(
  cx: number, cy: number, halfWidth: number, halfHeight: number,
  towardX: number, towardY: number,
): { x: number; y: number } {
  const dx = towardX - cx;
  const dy = towardY - cy;
  if (dx === 0 && dy === 0) return { x: cx, y: cy };
  const scale = Math.min(halfWidth / Math.abs(dx || 1e-6),
    halfHeight / Math.abs(dy || 1e-6));
  return { x: cx + dx * scale, y: cy + dy * scale };
}

export function buildGraphSvg(input: ExportInput): { svg: string; width: number; height: number } {
  const { model, rules, projection } = input;
  const marks = new Map<string, number[]>();
  for (const reference of projection?.references ?? []) {
    const values = marks.get(reference.targetId) ?? [];
    values.push(reference.index);
    marks.set(reference.targetId, values);
  }
  const referenceMark = (id: string) => (marks.get(id) ?? []).map((n) => `[${n}]`).join(' ');
  const groups = projection ? [] : model.groups;
  const legendRules = projection
    ? rules.credibility.filter((rule) => rule.value !== 'ruled_out')
    : rules.credibility;
  const collapsed = new Set(groups.filter((group) => group.collapsed).map((group) => group.id));
  const nodes = model.nodes.filter((node) => projection
    ? projection.includedIds.has(node.id)
    : !node.group_id || !collapsed.has(node.group_id));
  const nodeById = new Map(nodes.map((node) => [node.id, node]));
  const activeLayers = input.activeLayers;
  const inactiveMode = input.inactiveLayerMode ?? 'dim';
  const edges = model.edges
    .filter((edge) => nodeById.has(edge.source) && nodeById.has(edge.target)
      && (!projection || (projection.includedIds.has(edge.id) && edge.credibility !== 'ruled_out')))
    .filter((edge) => !activeLayers || inactiveMode !== 'hide' || edgeLayerMatches(edge, activeLayers));
  const renderedIds = new Set([...nodes.map(({ id }) => id), ...edges.map(({ id }) => id)]);
  const visibleReferences = projection?.references.filter((item) => renderedIds.has(item.targetId)) ?? [];
  const footnotes = visibleReferences.slice(0, 12);
  const footerHeight = projection ? 24 + 20 * footnotes.length : 0;
  const rects = [...nodes.map(nodeRect), ...groups.map(groupRect)];
  const minX = rects.length > 0 ? Math.min(...rects.map((rect) => rect.x)) : 0;
  const minY = rects.length > 0 ? Math.min(...rects.map((rect) => rect.y)) : 0;
  const maxX = rects.length > 0 ? Math.max(...rects.map((rect) => rect.x + rect.w)) : 760;
  const maxY = rects.length > 0 ? Math.max(...rects.map((rect) => rect.y + rect.h)) : 320;
  const contentWidth = Math.max(700, maxX - minX);
  const contentHeight = Math.max(300, maxY - minY);
  const width = Math.round(contentWidth + PAD * 2);
  const height = Math.round(HEADER + contentHeight + PAD * 2 + LEGEND + footerHeight);
  const offsetX = PAD - minX;
  const offsetY = HEADER + PAD - minY;
  const parts: string[] = [];

  parts.push(`<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" `
    + `viewBox="0 0 ${width} ${height}" font-family='${FONT}'>`);
  parts.push(buildSvgMetadata(input.title));
  parts.push('<defs>');
  for (const rule of legendRules) {
    parts.push(`<marker id="arrow-${rule.value}" viewBox="0 0 10 10" refX="9" refY="5" `
      + `markerWidth="7" markerHeight="7" orient="auto-start-reverse">`
      + `<path d="M 0 0 L 10 5 L 0 10 z" fill="${rule.stroke}"/></marker>`);
  }
  parts.push('</defs>');
  parts.push(`<rect width="${width}" height="${height}" fill="#ffffff"/>`);
  parts.push(`<text x="${PAD}" y="38" font-size="20" font-weight="700" fill="#202c29">`
    + `${escapeXml(input.title)}</text>`);
  const subtitle = [
    input.caseTitle,
    projection?.profile === 'client' ? '客户沟通' : projection ? '当庭呈递' : null,
    projection?.version,
    input.generatedAt ? `导出 ${input.generatedAt}` : null,
  ].filter(Boolean).join(' · ');
  parts.push(`<text x="${PAD}" y="60" font-size="12" fill="#53635c">${escapeXml(subtitle)}</text>`);
  parts.push(`<line x1="${PAD}" y1="${HEADER - 8}" x2="${width - PAD}" y2="${HEADER - 8}" `
    + 'stroke="#d7ded7" stroke-width="1"/>');

  const g = (x: number, y: number, w: number, h: number) =>
    `x="${(x + offsetX).toFixed(1)}" y="${(y + offsetY).toFixed(1)}" `
    + `width="${w.toFixed(1)}" height="${h.toFixed(1)}"`;

  // 分组框（底层）
  for (const group of groups) {
    const rect = groupRect(group);
    const fill = group.color ?? '#eef3ef';
    parts.push(`<rect ${g(rect.x, rect.y, rect.w, rect.h)} rx="12" fill="${fill}" fill-opacity="0.55" `
      + 'stroke="#c6d0c8" stroke-dasharray="6 4"/>');
    const memberCount = model.nodes.filter((node) => node.group_id === group.id).length;
    parts.push(`<text x="${(rect.x + offsetX + 14).toFixed(1)}" y="${(rect.y + offsetY + 24).toFixed(1)}" `
      + `font-size="12" font-weight="700" fill="#44574d">${escapeXml(group.title)}`
      + `${group.collapsed ? `（已收起，${memberCount} 项）` : ''}</text>`);
  }

  // 关系边（按同端点错开，避免完全重叠）
  const pairCount = new Map<string, number>();
  for (const edge of edges) {
    const key = [edge.source, edge.target].sort().join('|');
    const index = pairCount.get(key) ?? 0;
    pairCount.set(key, index + 1);
    const rule = credibilityRule(rules, edge.credibility);
    const source = nodeById.get(edge.source)!;
    const target = nodeById.get(edge.target)!;
    const sourceCenter = { x: source.x + NODE_WIDTH / 2, y: source.y + NODE_HEIGHT / 2 };
    const targetCenter = { x: target.x + NODE_WIDTH / 2, y: target.y + NODE_HEIGHT / 2 };
    const start = borderPoint(source, targetCenter.x, targetCenter.y);
    const end = borderPoint(target, sourceCenter.x, sourceCenter.y);
    const sx = start.x + offsetX;
    const sy = start.y + offsetY;
    const tx = end.x + offsetX;
    const ty = end.y + offsetY;
    const dx = tx - sx;
    const dy = ty - sy;
    const length = Math.hypot(dx, dy) || 1;
    const nx = -dy / length;
    const ny = dx / length;
    const bend = (index % 3 - 1) * 18;
    const cx = (sx + tx) / 2 + nx * bend;
    const cy = (sy + ty) / 2 + ny * bend;
    const dash = rule.dash ? ` stroke-dasharray="${rule.dash}"` : '';
    const marker = edge.directed ? ` marker-end="url(#arrow-${edge.credibility})"` : '';
    const layerDimmed = Boolean(activeLayers && !edgeLayerMatches(edge, activeLayers));
    const groupAttrs = layerDimmed ? ' opacity="0.15"' : '';
    parts.push(`<g${groupAttrs}><path d="M ${sx.toFixed(1)} ${sy.toFixed(1)} Q ${cx.toFixed(1)} ${cy.toFixed(1)} `
      + `${tx.toFixed(1)} ${ty.toFixed(1)}" fill="none" stroke="${rule.stroke}" `
      + `stroke-width="${rule.width}"${dash}${marker} stroke-linecap="round"/>`);
    const labelX = 0.25 * sx + 0.5 * cx + 0.25 * tx;
    const labelY = 0.25 * sy + 0.5 * cy + 0.25 * ty;
    const main = `${edge.credibility === 'ruled_out' ? '✕ ' : ''}`
      + `${relationKindLabel(rules, edge.kind)}${edge.label ? ` · ${edge.label}` : ''}`;
    const sources = projection
      ? referenceMark(edge.id)
      : (input.showWorkingLabels && edge.source_labels.join('、'))
        || (edge.source_labels.length ? '有出处' : '无出处');
    const mainText = truncate(main, 260, 11);
    const sourceText = truncate(sources, 300, 10);
    const boxWidth = Math.max(textWidth(mainText, 11), textWidth(sourceText, 10)) + 14;
    parts.push(`<rect x="${(labelX - boxWidth / 2).toFixed(1)}" y="${(labelY - 20).toFixed(1)}" `
      + `width="${boxWidth.toFixed(1)}" height="30" rx="5" fill="#ffffff" fill-opacity="0.94" `
      + 'stroke="#d7ded7" stroke-width="0.8"/>'
      + `<text x="${labelX.toFixed(1)}" y="${(labelY - 7).toFixed(1)}" text-anchor="middle" `
      + `font-size="11" fill="#202c29">${escapeXml(mainText)}</text>`
      + `<text x="${labelX.toFixed(1)}" y="${(labelY + 5).toFixed(1)}" text-anchor="middle" `
      + `font-size="10" fill="#53635c">${escapeXml(sourceText)}</text></g>`);
  }

  // 主体节点
  for (const node of nodes) {
    const rect = nodeRect(node);
    parts.push(`<rect ${g(rect.x, rect.y, rect.w, rect.h)} rx="10" fill="#ffffff" `
      + 'stroke="#a7b5aa" stroke-width="1"/>');
    const x = rect.x + offsetX;
    const y = rect.y + offsetY;
    const name = truncate(node.name, NODE_WIDTH - 24, 13);
    parts.push(`<text x="${(x + 12).toFixed(1)}" y="${(y + 22).toFixed(1)}" font-size="13" `
      + `font-weight="650" fill="#202c29">${escapeXml(name)}</text>`);
    const roles = node.roles.map((role) => roleLabel(rules, role)).join('、');
    const meta = truncate(`${entityKindLabel(rules, node.kind)}${roles ? ` · ${roles}` : ''}`,
      NODE_WIDTH - 24, 10.5);
    parts.push(`<text x="${(x + 12).toFixed(1)}" y="${(y + 39).toFixed(1)}" font-size="10.5" `
      + `fill="#53635c">${escapeXml(meta)}</text>`);
    if (!projection && node.aliases.length > 0) {
      const aliases = truncate(`别名：${node.aliases.join('、')}`, NODE_WIDTH - 24, 10);
      parts.push(`<text x="${(x + 12).toFixed(1)}" y="${(y + 54).toFixed(1)}" font-size="10" `
        + `fill="#6b6862">${escapeXml(aliases)}</text>`);
    }
    const sourceText = projection ? referenceMark(node.id)
      : node.source_count > 0 ? `出处 ${node.source_count}` : '无出处';
    parts.push(`<text x="${(x + 12).toFixed(1)}" y="${(y + 68).toFixed(1)}" font-size="10" `
      + `fill="${node.source_count > 0 ? '#2f5d50' : '#8b8f8b'}">${escapeXml(sourceText)}</text>`);
    if (!projection && node.pending) {
      parts.push(`<rect x="${(x + rect.w - 54).toFixed(1)}" y="${(y + 8).toFixed(1)}" width="44" `
        + 'height="16" rx="4" fill="#fff3cd" stroke="#e0c060"/>'
        + `<text x="${(x + rect.w - 32).toFixed(1)}" y="${(y + 19.5).toFixed(1)}" `
        + 'text-anchor="middle" font-size="9.5" fill="#7a5b00">待确认</text>');
    }
  }

  // 图例
  const legendTop = height - LEGEND - footerHeight + 6;
  parts.push(`<line x1="${PAD}" y1="${legendTop - 10}" x2="${width - PAD}" y2="${legendTop - 10}" `
    + 'stroke="#d7ded7" stroke-width="1"/>');
  parts.push(`<text x="${PAD}" y="${legendTop + 8}" font-size="12" font-weight="700" `
    + 'fill="#44574d">图例</text>');
  const columnWidth = (width - PAD * 2) / legendRules.length;
  legendRules.forEach((rule, index) => {
    const x = PAD + index * columnWidth;
    const y = legendTop + 32;
    const dash = rule.dash ? ` stroke-dasharray="${rule.dash}"` : '';
    parts.push(`<line x1="${x}" y1="${y}" x2="${x + 44}" y2="${y}" stroke="${rule.stroke}" `
      + `stroke-width="${rule.width}"${dash} stroke-linecap="round"/>`);
    parts.push(`<text x="${x + 52}" y="${y + 4}" font-size="11.5" fill="#202c29">`
      + `${escapeXml(rule.label)}</text>`);
    parts.push(`<text x="${x + 52}" y="${y + 20}" font-size="9.5" fill="#6b6862">`
      + `${escapeXml(rule.hint)}</text>`);
  });
  if (projection) {
    for (const [line, reference] of footnotes.entries()) {
      const text = truncate(`[${reference.index}] ${reference.label}`, width - 2 * PAD, 11);
      parts.push(`<text x="${PAD}" y="${legendTop + 71 + line * 20}" font-size="11" fill="#44574d">`
        + `${escapeXml(text)}</text>`);
    }
  }
  const note = projection
    ? [projection.notice, visibleReferences.length > footnotes.length ? '完整编号见引用索引附表' : null]
        .filter(Boolean).join(' · ')
    : input.note ?? '内部工作图';
  parts.push(`<text x="${PAD}" y="${height - 18}" font-size="10" fill="#6b6862">`
    + `${escapeXml(note)}</text>`);
  parts.push('</svg>');
  return { svg: parts.join(''), width, height };
}

export function exportFileName(graphTitle: string, extension: 'svg' | 'png',
                               date = new Date()): string {
  const stamp = new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  }).format(date);
  const safe = graphTitle.replace(/[\\/:*?"<>|\s]+/g, '-').replace(/^-+|-+$/g, '') || '关系图';
  return `${safe}-${stamp}.${extension}`;
}

function triggerDownload(url: string, filename: string): void {
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
}

export function downloadSvgFile(filename: string, svg: string): void {
  const blob = new Blob([svg], { type: 'image/svg+xml;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  triggerDownload(url, filename);
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function downloadPngFile(filename: string, svg: string,
                                      width: number, height: number, scale = 2): Promise<void> {
  const image = new Image();
  const url = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
  await new Promise<void>((resolve, reject) => {
    image.onload = () => resolve();
    image.onerror = () => reject(new Error('PNG 导出失败：SVG 无法渲染'));
    image.src = url;
  });
  const canvas = document.createElement('canvas');
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  const context = canvas.getContext('2d');
  if (!context) throw new Error('PNG 导出失败：浏览器不支持 canvas');
  context.scale(scale, scale);
  context.fillStyle = '#ffffff';
  context.fillRect(0, 0, width, height);
  context.drawImage(image, 0, 0, width, height);
  const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/png'));
  if (!blob) throw new Error('PNG 导出失败：无法生成图片');
  const objectUrl = URL.createObjectURL(blob);
  triggerDownload(objectUrl, filename);
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
}

/** 与资金桶同一份响应（引用附表）里的逐边标注，供导出标注引用与豁免状态。 */
export interface FundFlowSvgMark {
  /** 同一张引用附表里的索引号（同一条边可能有多条出处）。 */
  indexes: number[];
  /** 该边没有金额：显示 0.00 而不是猜数。 */
  unpriced: boolean;
  /** 该边无方向：只画连线，不画箭头。 */
  undirected: boolean;
  /** 已人工豁免、按「待举证主张」标注。 */
  heldForProof: boolean;
}

export interface FundFlowSvgMetadata {
  profile: 'working' | 'client' | 'court';
  /** 例如「快照 v2」；工作态省略。 */
  version?: string;
  generatedAt?: string;
  digest?: string | null;
  notice?: string;
  /** 按关系 id 标注，与资金桶出自同一份响应。 */
  marks: ReadonlyMap<string, FundFlowSvgMark>;
  /** 主体在引用附表里的索引，按实体 id 标注（只标实际绘制的实体）。 */
  entityIndexes?: ReadonlyMap<string, readonly number[]>;
}

/** 资金流向专项 SVG（P2-H2 / TP-2.4B）：按单个币种聚合渲染流向与回流环。 */
export function buildFundFlowSvg({
  title,
  caseTitle,
  currency,
  bucket,
  entityNames,
  cycleEdgeKeys,
  metadata,
}: {
  title: string;
  caseTitle: string;
  currency: string;
  bucket: FundFlowAnalysisOut['currencies'][string];
  entityNames: Record<string, string>;
  cycleEdgeKeys?: ReadonlySet<string>;
  metadata?: FundFlowSvgMetadata;
}): { svg: string; width: number; height: number } {
  const ids = bucket.entity_balances.map((b) => b.entity_id);
  const n = Math.max(ids.length, 1);
  const width = 760;
  const height = 460;
  const cx = width / 2;
  const cy = height / 2 + 12;
  const radius = Math.min(width, height) * 0.34;
  const pos = new Map<string, { x: number; y: number }>();
  ids.forEach((id, idx) => {
    const angle = (2 * Math.PI * idx) / n - Math.PI / 2;
    pos.set(id, { x: cx + Math.cos(angle) * radius, y: cy + Math.sin(angle) * radius });
  });

  const marks = metadata?.marks;
  const entityIndexes = metadata?.entityIndexes;
  // 逐边标注：无向边不推断方向，未定价边如实显示「金额未填」。
  const flowFlags = (flow?: { edge_ids?: string[] }) => {
    const items = (flow?.edge_ids ?? [])
      .map((id) => marks?.get(id))
      .filter((item): item is FundFlowSvgMark => Boolean(item));
    return {
      directed: items.length === 0 ? true : items.some((item) => !item.undirected),
      unpriced: items.some((item) => item.unpriced),
      priced: items.some((item) => !item.unpriced),
      heldForProof: items.some((item) => item.heldForProof),
    };
  };
  const heldCount = marks
    ? [...marks.values()].filter((item) => item.heldForProof).length : 0;
  const profileLabel = metadata?.profile === 'court' ? '当庭呈递版'
    : metadata?.profile === 'client' ? '客户沟通版' : '工作视图';
  const metaBits = metadata
    ? [profileLabel, metadata.version,
       metadata.generatedAt ? `生成 ${metadata.generatedAt}` : null,
       metadata.digest ? `摘要 ${metadata.digest.slice(0, 12)}` : null,
       heldCount > 0 ? `已豁免待举证 ${heldCount} 条` : null].filter(Boolean)
    : [];
  const maxTotal = Math.max(...bucket.flows.map((f) => f.total_cents), 1);
  // 与下方主体节点矩形（148×48）保持一致，箭头落在可见边界而非中心。
  const nodeHalfWidth = 74;
  const nodeHalfHeight = 24;
  const flowBend = 26;
  // 对外标识（档案/快照版本/摘要）与逐边标注放在图下方，避免压住环形布局。
  const footerLines: string[] = [];
  if (metaBits.length > 0) footerLines.push(metaBits.join(' · '));
  if (metadata) {
    for (const flow of bucket.flows) {
      const flags = flowFlags(flow);
      const tags = [
        flags.unpriced ? (flags.priced ? '含未标价' : '金额未填') : null,
        flags.directed ? null : '方向未定',
        flags.heldForProof ? '待举证主张' : null,
      ].filter(Boolean);
      // 每个有引用的边都要进脚注（不只异常边），索引沿用同一张引用附表。
      const markText = (flow.edge_ids ?? [])
        .flatMap((id) => (marks?.get(id)?.indexes ?? []).map((index) => `[${index}]`)).join(' ');
      if (!markText && tags.length === 0) continue;
      const fromName = entityNames[flow.from_id] ?? flow.from_id;
      const toName = entityNames[flow.to_id] ?? flow.to_id;
      // 无向端点不写方向箭头，用破折号连接。
      const link = flags.directed ? '→' : '—';
      const head = `${markText ? `${markText} ` : ''}${fromName} ${link} ${toName}`;
      footerLines.push(tags.length ? `${head}：${tags.join('、')}` : head);
    }
    // 主体索引同样进脚注：只有实际绘制的实体（entity_balances）才需要标号。
    for (const bal of bucket.entity_balances) {
      const indexes = entityIndexes?.get(bal.entity_id);
      if (!indexes || indexes.length === 0) continue;
      const markText = indexes.map((index) => `[${index}]`).join(' ');
      footerLines.push(`${markText} ${entityNames[bal.entity_id] ?? bal.entity_id}（主体）`);
    }
    if (metadata.notice) footerLines.push(metadata.notice);
  }
  const footerHeight = footerLines.length > 0 ? 16 + 16 * footerLines.length : 0;
  const totalHeight = height + footerHeight;
  const parts: string[] = [
    `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${totalHeight}" viewBox="0 0 ${width} ${totalHeight}" font-family='${FONT}'>`,
    buildSvgMetadata(`${title} · 资金流向（${currency}）`),
    '<defs>',
    '<marker id="ff-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#2f5d50"/></marker>',
    '<marker id="ff-arrow-cycle" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#b3261e"/></marker>',
    '</defs>',
    `<rect width="${width}" height="${totalHeight}" fill="#ffffff"/>`,
    `<text x="24" y="34" font-size="18" font-weight="700" fill="#202c29">${escapeXml(title)} · 资金流向（${escapeXml(currency)}）</text>`,
    `<text x="24" y="54" font-size="12" fill="#53635c">${escapeXml(caseTitle)} · 共 ${bucket.flows.length} 条净流向 · 环路 ${bucket.cycles.length} 条</text>`,
  ];

  const labelFontSize = 11;
  const labelLineHeight = labelFontSize + 1;
  const labelGap = 6;
  const labelMargin = 6;
  // 双向对的两条标签分别落在各自弧线靠近起点的一侧，方向明确且天然错开。
  const labelAnchorT = 0.3;

  type FlowDrawing = {
    fromId: string;
    toId: string;
    hasReverse: boolean;
    isCycle: boolean;
    directed: boolean;
    start: { x: number; y: number };
    end: { x: number; y: number };
    controlX: number;
    controlY: number;
    stroke: string;
    strokeWidth: number;
    labelText: string;
    labelX: number;
    labelY: number;
    labelWidth: number;
  };

  const drawings: FlowDrawing[] = bucket.flows.flatMap((flow): FlowDrawing[] => {
    const fromPos = pos.get(flow.from_id);
    const toPos = pos.get(flow.to_id);
    if (!fromPos || !toPos) return [];
    const isCycle = Boolean(cycleEdgeKeys?.has(`${flow.from_id}->${flow.to_id}`));
    const flags = flowFlags(flow);
    const stroke = isCycle ? '#b3261e' : '#2f5d50';
    const strokeWidth = flow.total_cents > 0 ? Math.max(1.5, Math.min(8, 1.5 + (flow.total_cents / maxTotal) * 6)) : 1.5;
    const midX = (fromPos.x + toPos.x) / 2;
    const midY = (fromPos.y + toPos.y) / 2;
    // 仅当同一对主体存在反向净流向时，两条弧线各自偏向自身有向连线右侧，避免重叠。
    const hasReverse = bucket.flows.some(
      (other) => other.from_id === flow.to_id && other.to_id === flow.from_id,
    );
    const dx = toPos.x - fromPos.x;
    const dy = toPos.y - fromPos.y;
    const length = Math.hypot(dx, dy) || 1;
    const controlX = hasReverse ? midX + (-dy / length) * flowBend : midX;
    const controlY = hasReverse ? midY + (dx / length) * flowBend : midY - 14;
    // 端点沿中心朝控制点方向裁到卡片可见边缘，让箭头 marker 露在节点外。
    const start = boxBorderPoint(fromPos.x, fromPos.y, nodeHalfWidth, nodeHalfHeight, controlX, controlY);
    const end = boxBorderPoint(toPos.x, toPos.y, nodeHalfWidth, nodeHalfHeight, controlX, controlY);
    const amountLabel = (flow.total_cents / 100).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    // 单纯未定价不写 0.00 而写「金额未填」；有价有缺则保留已知额并标缺口。
    // 无向且未填金额要同时提示两项，不能只留「方向未定」。
    const amountText = !flags.directed && flow.total_cents === 0 && !flags.unpriced ? ''
      : !flags.unpriced ? amountLabel
        : flags.priced ? `${amountLabel}（含未标价）` : '金额未填';
    const labelText = amountText + (flags.directed ? '' : amountText ? '（方向未定）' : '方向未定');
    const t = hasReverse ? labelAnchorT : 0.5;
    const mt = 1 - t;
    const labelX = hasReverse ? mt * mt * start.x + 2 * mt * t * controlX + t * t * end.x : controlX;
    const labelY = hasReverse ? mt * mt * start.y + 2 * mt * t * controlY + t * t * end.y : controlY;
    return [{
      fromId: flow.from_id, toId: flow.to_id, hasReverse, isCycle, directed: flags.directed,
      start, end, controlX, controlY, stroke, strokeWidth,
      labelText, labelX, labelY, labelWidth: textWidth(labelText, labelFontSize),
    }];
  });

  // 反向对若仍不满足按实际文本宽高算出的最小间距，沿垂直于两端连线的方向各自向外推开。
  for (const a of drawings) {
    if (!a.hasReverse) continue;
    const b = drawings.find((item) => item !== a && item.fromId === a.toId && item.toId === a.fromId);
    if (!b || drawings.indexOf(a) > drawings.indexOf(b)) continue;
    const needX = (a.labelWidth + b.labelWidth) / 2 + labelGap;
    const needY = labelLineHeight + labelGap;
    const dxLabel = Math.abs(a.labelX - b.labelX);
    const dyLabel = Math.abs(a.labelY - b.labelY);
    if (dxLabel >= needX || dyLabel >= needY) continue;
    const chordDx = a.end.x - a.start.x;
    const chordDy = a.end.y - a.start.y;
    const chordLength = Math.hypot(chordDx, chordDy) || 1;
    const nx = -chordDy / chordLength;
    const ny = chordDx / chordLength;
    const dominantIsX = Math.abs(nx) >= Math.abs(ny);
    const dominantNeed = dominantIsX ? needX : needY;
    const dominantHave = dominantIsX ? dxLabel : dyLabel;
    const extra = (dominantNeed - dominantHave) / (2 * Math.max(Math.abs(nx), Math.abs(ny), 0.2)) + 2;
    const midChordX = (a.start.x + a.end.x) / 2;
    const midChordY = (a.start.y + a.end.y) / 2;
    const signA = Math.sign((a.labelX - midChordX) * nx + (a.labelY - midChordY) * ny) || 1;
    a.labelX += nx * signA * extra;
    a.labelY += ny * signA * extra;
    b.labelX -= nx * signA * extra;
    b.labelY -= ny * signA * extra;
  }

  for (const drawing of drawings) {
    // 标签夹在画布内，避免被裁掉。
    const halfWidth = drawing.labelWidth / 2;
    const labelX = Math.min(Math.max(drawing.labelX, halfWidth + labelMargin), width - halfWidth - labelMargin);
    const labelY = Math.min(Math.max(drawing.labelY, labelLineHeight + labelMargin), height - labelMargin);
    parts.push(
      `<path d="M ${drawing.start.x.toFixed(1)} ${drawing.start.y.toFixed(1)} Q ${drawing.controlX.toFixed(1)} ${drawing.controlY.toFixed(1)} ${drawing.end.x.toFixed(1)} ${drawing.end.y.toFixed(1)}" fill="none" stroke="${drawing.stroke}" stroke-width="${drawing.strokeWidth.toFixed(1)}"${drawing.directed ? ` marker-end="url(#${drawing.isCycle ? 'ff-arrow-cycle' : 'ff-arrow'})"` : ' stroke-dasharray="6 4"'}/>`,
      `<text x="${labelX.toFixed(1)}" y="${labelY.toFixed(1)}" text-anchor="middle" font-size="${labelFontSize}" font-weight="600" fill="${drawing.stroke}">${escapeXml(drawing.labelText)}</text>`,
    );
  }

  for (const bal of bucket.entity_balances) {
    const p = pos.get(bal.entity_id);
    if (!p) continue;
    const label = truncate(entityNames[bal.entity_id] ?? bal.entity_id, 130, 12);
    const netYuan = (bal.net_cents / 100).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    parts.push(
      `<rect x="${(p.x - 74).toFixed(1)}" y="${(p.y - 24).toFixed(1)}" width="148" height="48" rx="8" fill="#ffffff" stroke="#a7b5aa"/>`,
      `<text x="${p.x.toFixed(1)}" y="${(p.y - 4).toFixed(1)}" text-anchor="middle" font-size="12" font-weight="600" fill="#202c29">${escapeXml(label)}</text>`,
      `<text x="${p.x.toFixed(1)}" y="${(p.y + 14).toFixed(1)}" text-anchor="middle" font-size="10.5" fill="${bal.net_cents >= 0 ? '#2f5d50' : '#b3261e'}">净 ${bal.net_cents >= 0 ? '+' : ''}${escapeXml(netYuan)}</text>`,
    );
  }

  footerLines.forEach((line, idx) => {
    parts.push(
      `<text x="24" y="${(height + 26 + idx * 16).toFixed(1)}" font-size="10.5" fill="#53635c">${escapeXml(line)}</text>`,
    );
  });

  parts.push('</svg>');
  return { svg: parts.join(''), width, height: totalHeight };
}
