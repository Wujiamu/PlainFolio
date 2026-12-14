export const EXPORT_SOFTWARE_NAME = 'PlainFolio (素章)';

/**
 * 对外导出 SVG 统一字体栈：优先使用 SIL OFL 1.1 开源可商用中文字体，
 * 未安装时回退系统通用无衬线字体，避免在对外分发图件中硬编码受限商业字体名。
 */
export const EXPORT_SVG_FONT_FAMILY =
  '"Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Micro Hei", system-ui, sans-serif';

function escapeMetaXml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&apos;');
}

export function buildSvgMetadata(title: string): string {
  return '<metadata>'
    + '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
    + 'xmlns:dc="http://purl.org/dc/elements/1.1/">'
    + '<rdf:Description>'
    + `<dc:title>${escapeMetaXml(title)}</dc:title>`
    + `<dc:creator>${EXPORT_SOFTWARE_NAME}</dc:creator>`
    + '</rdf:Description>'
    + '</rdf:RDF>'
    + '</metadata>';
}
