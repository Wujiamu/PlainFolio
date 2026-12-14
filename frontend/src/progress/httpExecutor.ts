/**
 * P4 进度快照映射：将后端 OpenAPI ProgressSnapshot 映射为前端进度视图模型。
 */
import type { ProgressSnapshot as ApiSnapshot } from '../api/endpoints';
import type {
  Actor, Entry, ProgressChange, ProgressLink, ProgressNode, ProgressRelation,
  ProgressSnapshot,
} from './types';

function mapNode(node: ApiSnapshot['nodes'][number]): ProgressNode {
  return {
    id: node.id, case_id: node.case_id, parent_id: node.parent_id,
    position: node.position, kind: node.kind, state: node.state, title: node.title,
    note: node.note, date_start: node.date_start, date_end: node.date_end,
    template_ref: node.template_ref, created_by: node.created_by as Actor,
    updated_by: node.updated_by as Actor, request_key: node.request_key,
    removed_at: node.removed_at, revision: node.revision,
    created_at: node.created_at, updated_at: node.updated_at,
  };
}

function mapRelation(relation: ApiSnapshot['relations'][number]): ProgressRelation {
  return {
    id: relation.id, case_id: relation.case_id, from_node_id: relation.from_node_id,
    to_node_id: relation.to_node_id, type: relation.type, note: relation.note,
    created_by: relation.created_by as Actor, removed_at: relation.removed_at,
    created_at: relation.created_at,
  };
}

function mapLink(link: ApiSnapshot['links'][number]): ProgressLink {
  return {
    id: link.id, case_id: link.case_id, node_id: link.node_id,
    material_id: link.material_id, analysis_id: link.analysis_id,
    annotation_id: link.annotation_id, created_by: link.created_by as Actor,
    created_at: link.created_at, display_name: link.display_name,
  };
}

function mapChange(change: ApiSnapshot['changes'][number]): ProgressChange {
  return {
    id: change.id, case_id: change.case_id, seq: change.seq, command: change.command,
    actor: change.actor as Actor, entry: change.entry as Entry,
    diff: change.diff.map((entry) => ({
      target: entry.target, id: entry.id, before: entry.before, after: entry.after,
      before_rev: entry.before_rev, after_rev: entry.after_rev,
    })),
    review_state: change.review_state, reviewed_at: change.reviewed_at,
    reverted_by: change.reverted_by, created_at: change.created_at,
  };
}

export function mapSnapshot(api: ApiSnapshot): ProgressSnapshot {
  return {
    case_id: api.case_id, seq: api.seq,
    nodes: api.nodes.map(mapNode),
    relations: api.relations.map(mapRelation),
    links: api.links.map(mapLink),
    pending_changes: api.pending_changes.map(mapChange),
    changes: api.changes.map(mapChange),
    last_change_id: api.last_change_id ?? null,
  };
}