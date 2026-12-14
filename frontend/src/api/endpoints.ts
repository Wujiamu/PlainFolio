/** Typed wrappers over the frozen API contract; UI never builds raw URLs. */
import { api, query } from './client';
import type { Page } from './client';
import type { components } from './types';

/**
 * Types are aliases of `types.ts`, which `openapi-typescript` generates from
 * `docs/openapi.json`.  Re-declaring shapes here is how the UI silently drifts
 * from the frozen contract, so every name below resolves to the generated one.
 */
type Schemas = components['schemas'];
export type { Schemas };

export type CaseOverview = Schemas['CaseOverview'];
export type Deadline = Schemas['Deadline'];
export type Annotation = Schemas['AnnotationOutput'] & {
  /** 多帧图片的框选帧（0 基）；生成类型更新后由后端契约接管。 */
  frame?: number | null;
};

export type CaseSummary = Schemas['CaseSummary'];
export type Coverage = Schemas['Coverage'];
export type IntakeStatus = Schemas['IntakeStatus'];
export type JobStatus = Schemas['JobStatus'];
export type MaterialSummary = Schemas['MaterialSummary'];
export type JobItemError = Schemas['JobItemError'];
export type JobStatusOutput = Schemas['GetJobStatusOutput'];
export type SourceLocation = Schemas['SourceLocation'];
export type ReadSourceOutput = Schemas['ReadSourceOutput'];
export type SearchHit = Schemas['SearchHit-Output'];
export type SearchOutput = Schemas['SearchCaseOutput-Output'];
export type IntakeItem = Schemas['IntakeItem'];
export type AnalysisSummary = Schemas['AnalysisSummary'];
export type AnalysisVersionSummary = Schemas['AnalysisVersionSummary'];
export type AnalysisVersionOutput = Schemas['GetAnalysisVersionOutput'];
export type GetOriginalOutput = Schemas['GetOriginalOutput'];
export type CreateWorkingCopyOutput = Schemas['CreateWorkingCopyOutput'];
export type TimeEntryOut = Schemas['TimeEntryOut'];
export type TimeDayOutput = Schemas['TimeDayOutput'];
export type DashboardDeadlineItem = Schemas['DashboardDeadlineItem'];
export type DashboardDeadlinesOutput = Schemas['DashboardDeadlinesOutput'];
export type CaseWorkStatus = Schemas['CaseSummary']['work_status'];
export type CaseSortBy = 'next_due' | 'created_at' | 'case_number' | 'work_status' | 'title';
export type CaseSortDir = 'asc' | 'desc';
export type CaseDeadlineFilter = 'all' | 'overdue' | 'due_soon' | 'has_open';
export type ReviewInboxDomain = Schemas['ReviewInboxItem']['domain'];
export type ReviewInboxItem = Schemas['ReviewInboxItem'];
export type ReviewInboxOutput = Schemas['ReviewInboxOutput'];
export type FileVersionSummary = Schemas['FileVersionSummary'];
export type FileVersionDiffOutput = Schemas['FileVersionDiffOutput-Output'];
export type FundFlowAnalysisOut = Schemas['FundFlowAnalysisOutput-Output'];
export type WorkloadProjectionOut = Schemas['WorkloadProjectionOutput-Output'];
export type GraphTemplateListOut = Schemas['GraphTemplateListOutput-Output'];
export type GraphTemplateOut = GraphTemplateListOut['items'][number];
export type MaterialImpactOut = Schemas['MaterialImpactOutput'];
export type TopologyAuditOut = Schemas['TopologyAuditOutput'];
export type ChecklistItemStatus = Schemas['StageChecklistItemOut']['status'];
export type StageChecklistItemOut = Schemas['StageChecklistItemOut'];
export type StageChecklistOut = Schemas['StageChecklistOut'];
export type ChecklistTemplateOut = Schemas['ChecklistTemplateOut'];
export type CaseChecklistsOutput = Schemas['CaseChecklistsOutput-Output'];
export type ChecklistAlertOut = Schemas['ChecklistAlertOut'];
export type CaseAlertsOutput = Schemas['CaseAlertsOutput'];
export type RateCategoryOut = Schemas['RateCategoryOut'];
export type RateCategoriesOutput = Schemas['RateCategoriesOutput'];
export type FactEventTrack = Schemas['FactEventOut']['track'];
export type FactEventOut = Schemas['FactEventOut'];
export type FactDateCandidateOut = Schemas['FactDateCandidateOut'];
export type FactTimelineOutput = Schemas['FactTimelineOutput'];
export type FactMatrixStrength = Schemas['MatrixCellOut']['strength'];
export type MatrixPropositionOut = Schemas['MatrixPropositionOut'];
export type MatrixRowOut = Schemas['MatrixRowOut'];
export type MatrixCellOut = Schemas['MatrixCellOut'];
export type EvidenceMatrixOutput = Schemas['EvidenceMatrixOutput'];
export type MatrixProposalOut = Schemas['MatrixProposalOut'];
export type DisputeNodeKind = Schemas['DisputeNodeOut']['kind'];
export type DisputeNodeSide = Schemas['DisputeNodeOut']['side'];
export type DisputeNodeStrength = NonNullable<Schemas['DisputeNodeOut']['strength']>;
export type DisputeNodeOut = Schemas['DisputeNodeOut'];
export type DisputeTreeOutput = Schemas['DisputeTreeOutput'];
export type ScenarioKind = Schemas['ClaimScenarioOut']['scenario_kind'];
export type ClaimScenarioOut = Schemas['ClaimScenarioOut'];
export type ExposureTierOut = Schemas['ExposureTierOut'];
export type CurrencyExposureOut = Schemas['CurrencyExposureOut'];
export type ClaimExposureOutput = Schemas['ClaimExposureOutput-Output'];
export type AnnotationBBox = Schemas['AnnotationBBox'];
export type CoverageItemOut = Schemas['CoverageItemOut'];
export type CoverageLedgerOut = Schemas['CoverageLedgerOut'];
export type DocReviewLinkOut = Schemas['DocReviewLinkOut'];
export type ReviewWorkbenchOutput = Schemas['ReviewWorkbenchOutput-Output'];

/**
 * Images that can hold more than one frame.  Mirrors the backend
 * `source_notes.MULTI_FRAME_IMAGE_SUFFIXES` so preview, save and export all
 * address the same frame; keep the two lists in step.
 */
export const MULTI_FRAME_IMAGE_SUFFIXES = ['tif', 'tiff', 'gif', 'webp'];

/** 该文件名是否属于多帧图片（TIFF/GIF/WebP）；决定是否显示帧号并固定预览帧。 */
export function isMultiFrameImage(name: string): boolean {
  const dot = name.lastIndexOf('.');
  return dot >= 0 && MULTI_FRAME_IMAGE_SUFFIXES.includes(name.slice(dot + 1).toLowerCase());
}

export interface CaseListFilters {
  q?: string;
  work_status?: CaseWorkStatus | '';
  deadline_filter?: CaseDeadlineFilter | '';
  sort_by?: CaseSortBy;
  sort_dir?: CaseSortDir;
}

function caseFilterParams(filters?: CaseListFilters): Record<string, string | undefined> {
  if (!filters) return {};
  return {
    q: filters.q?.trim() || undefined,
    work_status: filters.work_status || undefined,
    deadline_filter:
      filters.deadline_filter && filters.deadline_filter !== 'all'
        ? filters.deadline_filter
        : undefined,
    sort_by: filters.sort_by || undefined,
    sort_dir: filters.sort_by && filters.sort_dir ? filters.sort_dir : undefined,
  };
}

export const casesApi = {
  dashboard: (offset: number, limit: number, signal?: AbortSignal, filters?: CaseListFilters) =>
    api.get<Page<CaseOverview>>(
      `/api/v1/dashboard${query({ offset, limit, ...caseFilterParams(filters) })}`, signal),
  /** 首页跨案期限时间轴：全部未归档案件的期限，不分页（不受 dashboard 50 条限制）。 */
  deadlines: (signal?: AbortSignal) =>
    api.get<DashboardDeadlinesOutput>('/api/v1/dashboard/deadlines', signal),
  dashboardAlerts: (signal?: AbortSignal) =>
    api.get<CaseAlertsOutput>('/api/v1/dashboard/alerts', signal),
  alerts: (caseId: string, signal?: AbortSignal) =>
    api.get<CaseAlertsOutput>(`/api/v1/cases/${caseId}/alerts`, signal),
  overview: (caseId: string, signal?: AbortSignal) =>
    api.get<CaseOverview>(`/api/v1/cases/${caseId}`, signal),
  updateMetadata: (caseId: string, body: Omit<Schemas['CaseMetadataInput'], 'case_id'>) =>
    api.patch<CaseOverview>(`/api/v1/cases/${caseId}/metadata`, { case_id: caseId, ...body }),
  schedule: (caseId: string, body: Omit<Schemas['CaseScheduleInput'], 'case_id'>) =>
    api.patch<CaseOverview>(`/api/v1/cases/${caseId}/schedule`, { case_id: caseId, ...body }),
  create: (
    title: string,
    description?: string,
    metadata?: {
      case_number?: string | null;
      plaintiff?: string | null;
      defendant?: string | null;
      work_status?: CaseWorkStatus;
    },
  ) =>
    api.post<Schemas['CreateCaseOutput']>('/api/v1/cases', {
      title,
      description,
      ...(metadata ?? {}),
    }),
  list: (
    offset: number, limit: number, signal?: AbortSignal,
    archived?: boolean, filters?: CaseListFilters,
  ) =>
    api.get<Page<CaseSummary>>(
      `/api/v1/cases${query({
        offset,
        limit,
        archived: archived === undefined ? undefined : String(archived),
        ...caseFilterParams(filters),
      })}`, signal),
  archive: (caseId: string, expectedRevision: number) =>
    api.post<CaseOverview>(`/api/v1/cases/${caseId}/archive`,
      { case_id: caseId, expected_revision: expectedRevision }),
  unarchive: (caseId: string, expectedRevision: number) =>
    api.post<CaseOverview>(`/api/v1/cases/${caseId}/unarchive`,
      { case_id: caseId, expected_revision: expectedRevision }),
  reviewInbox: (
    caseId: string,
    params?: { domain?: ReviewInboxDomain; offset?: number; limit?: number },
    signal?: AbortSignal,
  ) =>
    api.get<ReviewInboxOutput>(
      `/api/v1/cases/${caseId}/review-inbox${query(params ?? {})}`, signal),
  dashboardWorkload: (month?: string, signal?: AbortSignal) =>
    api.get<WorkloadProjectionOut>(
      `/api/v1/dashboard/workload${query(month ? { month } : {})}`, signal),
};

/** 模块开关（Phase 1）：本机启用了哪些可选功能面，前端据此隐藏入口。 */
export const modulesApi = {
  list: (signal?: AbortSignal) =>
    api.get<Schemas['ModulesOutput']>('/api/v1/modules', signal),
};

/** 工时（P2 持久化）：计时/补录/日视图/按标题汇总/费率与导出。 */
export const timeApi = {
  day: (caseId: string, workDate: string, signal?: AbortSignal) =>
    api.get<TimeDayOutput>(`/api/v1/cases/${caseId}/time${query({ work_date: workDate })}`,
      signal),
  start: (caseId: string, body: { node_id?: string | null; node_title: string;
                                  rate_category?: string | null }) =>
    api.post<TimeEntryOut>(`/api/v1/cases/${caseId}/time/start`, { case_id: caseId, ...body }),
  stop: (caseId: string, entryId: string) =>
    api.post<TimeEntryOut>(`/api/v1/cases/${caseId}/time/entries/${entryId}/stop`,
      { case_id: caseId, entry_id: entryId }),
  add: (caseId: string, body: { node_id?: string | null; node_title: string; hours: number;
                                work_date: string; note?: string | null;
                                rate_category?: string | null }) =>
    api.post<TimeEntryOut>(`/api/v1/cases/${caseId}/time/entries`, { case_id: caseId, ...body }),
  remove: (caseId: string, entryId: string) =>
    api.post<TimeEntryOut>(`/api/v1/cases/${caseId}/time/entries/${entryId}/remove`,
      { case_id: caseId, entry_id: entryId }),
  rates: (signal?: AbortSignal) =>
    api.get<RateCategoriesOutput>('/api/v1/time/rates', signal),
  saveRate: (body: {
    code: string; label: string; currency?: string;
    hourly_rate_cents: number; position?: number; is_default?: boolean;
  }) =>
    api.post<RateCategoriesOutput>('/api/v1/time/rates', body),
  exportCsv: (
    caseId: string,
    params?: { from_date?: string; to_date?: string; rate_category?: string },
    signal?: AbortSignal,
  ) =>
    api.blob(`/api/v1/cases/${caseId}/time/export${query({
      from_date: params?.from_date,
      to_date: params?.to_date,
      rate_category: params?.rate_category,
      fmt: 'csv',
    })}`, signal),
};

export const checklistsApi = {
  list: (caseId: string, signal?: AbortSignal) =>
    api.get<CaseChecklistsOutput>(`/api/v1/cases/${caseId}/checklists`, signal),
  init: (caseId: string, body: {
    stage_key: string;
    progress_node_id?: string | null;
    title?: string | null;
    due_date?: string | null;
  }) =>
    api.post<StageChecklistOut>(`/api/v1/cases/${caseId}/checklists/init`,
      { case_id: caseId, ...body }),
  updateItem: (caseId: string, checklistId: string, itemId: string, body: {
    expected_revision: number;
    status?: ChecklistItemStatus;
    linked_material_id?: string | null;
    clear_material?: boolean;
    note?: string | null;
    title?: string;
    required?: boolean;
  }) =>
    api.patch<StageChecklistOut>(
      `/api/v1/cases/${caseId}/checklists/${checklistId}/items/${itemId}`,
      { case_id: caseId, checklist_id: checklistId, item_id: itemId, ...body }),
  removeItem: (caseId: string, checklistId: string, itemId: string, expectedRevision: number) =>
    api.post<StageChecklistOut>(
      `/api/v1/cases/${caseId}/checklists/${checklistId}/items/${itemId}/remove`,
      { case_id: caseId, checklist_id: checklistId, item_id: itemId,
        expected_revision: expectedRevision }),
};

export const materialsApi = {
  list: (caseId: string, params: { category?: string; status?: IntakeStatus; offset: number; limit: number },
         signal?: AbortSignal) =>
    api.get<Schemas['ListMaterialsOutput-Output']>(
      `/api/v1/cases/${caseId}/materials${query(params)}`, signal),
  acquisition: (caseId: string, materialId: string, acquisition: string, expectedRevision: number) =>
    api.patch<Schemas['RevisionOutput']>(
      `/api/v1/cases/${caseId}/materials/${materialId}/acquisition`,
      { case_id: caseId, material_id: materialId, acquisition, expected_revision: expectedRevision }),
  classify: (caseId: string, materialId: string, category: string, expectedRevision: number) =>
    api.patch<Schemas['RevisionOutput']>(
      `/api/v1/cases/${caseId}/materials/${materialId}/classification`,
      { case_id: caseId, material_id: materialId, category, expected_revision: expectedRevision }),
  rename: (caseId: string, materialId: string, displayName: string, expectedRevision: number) =>
    api.patch<Schemas['RevisionOutput']>(
      `/api/v1/cases/${caseId}/materials/${materialId}/display-name`,
      { case_id: caseId, material_id: materialId, display_name: displayName,
        expected_revision: expectedRevision }),
  intakeItems: (caseId: string, intakeId: string, offset: number, limit: number,
                signal?: AbortSignal) =>
    api.get<Page<IntakeItem>>(
      `/api/v1/cases/${caseId}/intakes/${intakeId}/items${query({ offset, limit })}`, signal),
  job: (caseId: string, jobId: string, signal?: AbortSignal) =>
    api.get<JobStatusOutput>(`/api/v1/cases/${caseId}/jobs/${jobId}`, signal),
  retry: (caseId: string, jobId: string) =>
    api.post<Schemas['RetryJobOutput']>(
      `/api/v1/cases/${caseId}/jobs/${jobId}/retry`, {}),
  upload: (caseId: string, form: FormData, signal?: AbortSignal) =>
    api.upload<Schemas['BrowserUploadInput'] & { intake_id: string; job_id: string }>(
      `/api/v1/cases/${caseId}/intakes/upload`, form, signal),
  createWorkingCopy: (caseId: string, fileVersionId: string, displayName?: string) =>
    api.post<Schemas['CreateWorkingCopyOutput']>(
      `/api/v1/cases/${caseId}/working-copies`,
      { case_id: caseId, file_version_id: fileVersionId,
        ...(displayName === undefined ? {} : { display_name: displayName }) }),
  registerVersion: (caseId: string, workingCopyId: string, expectedRevision: number) =>
    api.post<Schemas['RegisterFileVersionOutput']>(
      `/api/v1/cases/${caseId}/working-copies/${workingCopyId}/file-versions`,
      { case_id: caseId, working_copy_id: workingCopyId, expected_revision: expectedRevision }),
  reparse: (caseId: string, fileVersionId: string, forceOcrPages: number[] = []) =>
    api.post<Schemas['ReparseOutput']>(
      `/api/v1/cases/${caseId}/file-versions/${fileVersionId}/parse-runs`,
      { case_id: caseId, file_version_id: fileVersionId, force_ocr_pages: forceOcrPages }),
  original: (caseId: string, materialId: string, signal?: AbortSignal) =>
    api.get<Schemas['GetOriginalOutput']>(
      `/api/v1/cases/${caseId}/materials/${materialId}/original`, signal),
  /** 目录导入前需要已上传目录文件的字节（提交时只认 import_material_id）。 */
  downloadBlob: (caseId: string, fileVersionId: string, signal?: AbortSignal) =>
    api.blob(`/api/v1/cases/${caseId}/file-versions/${fileVersionId}/download`, signal),
  coverageMatrix: (caseId: string, graphId?: string, signal?: AbortSignal) =>
    api.get<Schemas['CorpusCoverageMatrix-Output']>(
      `/api/v1/cases/${caseId}/materials/coverage-matrix${query({ graph_id: graphId })}`, signal),
  fileVersions: (caseId: string, materialId?: string, signal?: AbortSignal) =>
    api.get<Schemas['ListFileVersionsOutput']>(
      `/api/v1/cases/${caseId}/file-versions${query({ material_id: materialId })}`, signal),
  diffVersions: (caseId: string, leftVersionId: string, rightVersionId: string, signal?: AbortSignal) =>
    api.get<FileVersionDiffOutput>(
      `/api/v1/cases/${caseId}/materials/diff${query({
        left_version_id: leftVersionId,
        right_version_id: rightVersionId,
      })}`, signal),
  boxedExcerptUrl: (
    caseId: string,
    fileVersionId: string,
    bbox: AnnotationBBox,
    page?: number,
    frame?: number,
  ) =>
    `/api/v1/cases/${caseId}/file-versions/${fileVersionId}/boxed-excerpt${query({
      page,
      frame,
      x: bbox.x,
      y: bbox.y,
      w: bbox.w,
      h: bbox.h,
    })}`,
};

export const searchApi = {
  search: (caseId: string, body: { query: string; mode: string; scope?: string;
                                  currency?: string; offset?: number; limit?: number },
           signal?: AbortSignal) =>
    api.post<SearchOutput>(`/api/v1/cases/${caseId}/search`, { case_id: caseId, ...body }, signal),
  readSource: (caseId: string, sourceRef: string, contextChars = 200, signal?: AbortSignal) =>
    api.get<ReadSourceOutput>(
      `/api/v1/cases/${caseId}/sources/${sourceRef}${query({ context_chars: contextChars })}`,
      signal),
  extractedText: (caseId: string, fileVersionId: string, signal?: AbortSignal) =>
    api.get<Schemas['ExtractedTextOutput-Output']>(
      `/api/v1/cases/${caseId}/file-versions/${fileVersionId}/text`, signal),
  indexStatus: (caseId: string, signal?: AbortSignal) =>
    api.get<Coverage>(`/api/v1/cases/${caseId}/index-status`, signal),
};

/** 事实时间线/矩阵出处：候选写作 `seg:<uuid>`，已保存事件为简单 UUID；统一取出片段 ID。 */
export function sourceRefSegmentId(sourceRef: string): string {
  const trimmed = sourceRef.trim();
  return /^seg:/i.test(trimmed) ? trimmed.slice(4).trim() : trimmed;
}

export const analysisApi = {
  list: (caseId: string, offset: number, limit: number, signal?: AbortSignal) =>
    api.get<Page<AnalysisSummary>>(
      `/api/v1/cases/${caseId}/analyses${query({ offset, limit })}`, signal),
  save: (caseId: string, body: { title: string; content: string; statement_kind: string;
                                 source_refs: string[]; analysis_id?: string;
                                 expected_revision?: number }) =>
    api.post<Schemas['SaveAnalysisOutput']>(
      `/api/v1/cases/${caseId}/analyses`, { case_id: caseId, ...body }),
  review: (caseId: string, analysisId: string, versionId: string, expectedRevision: number,
           reviewStatus: string) =>
    api.post<Schemas['ReviewAnalysisOutput']>(
      `/api/v1/cases/${caseId}/analyses/${analysisId}/versions/${versionId}/review`,
      { case_id: caseId, analysis_id: analysisId, version_id: versionId,
        expected_revision: expectedRevision, review_status: reviewStatus }),
  versions: (caseId: string, analysisId: string, offset: number, limit: number,
             signal?: AbortSignal) =>
    api.get<Page<AnalysisVersionSummary>>(
      `/api/v1/cases/${caseId}/analyses/${analysisId}/versions${query({ offset, limit })}`,
      signal),
  version: (caseId: string, analysisId: string, versionId: string, signal?: AbortSignal) =>
    api.get<AnalysisVersionOutput>(
      `/api/v1/cases/${caseId}/analyses/${analysisId}/versions/${versionId}`, signal),
  coverage: (caseId: string, analysisId: string, versionId: string, signal?: AbortSignal) =>
    api.get<CoverageLedgerOut>(
      `/api/v1/cases/${caseId}/analyses/${analysisId}/versions/${versionId}/coverage`, signal),
};

export const reviewWorkbenchApi = {
  /** analysis_version_id 明确钉住要核对的版本；省略时服务端按最新版本处理。 */
  links: (caseId: string, analysisId?: string, signal?: AbortSignal, analysisVersionId?: string) =>
    api.get<ReviewWorkbenchOutput>(
      `/api/v1/cases/${caseId}/review-links${query({
        analysis_id: analysisId,
        analysis_version_id: analysisVersionId,
      })}`, signal),
  /** 已保存正文只传 analysis_id + analysis_version_id；临时草稿传 document_text。 */
  scan: (caseId: string, body: {
    analysis_id?: string | null;
    analysis_version_id?: string | null;
    document_text?: string | null;
  }) =>
    api.post<ReviewWorkbenchOutput>(`/api/v1/cases/${caseId}/review-links/scan`,
      { case_id: caseId, ...body }),
  create: (caseId: string, body: Omit<Schemas['CreateReviewLinkInput'], 'case_id' | 'bbox' | 'analysis_id' | 'source_ref' | 'target_material_id' | 'page_no' | 'note'> & {
    analysis_id?: string | null;
    source_ref?: string | null;
    target_material_id?: string | null;
    page_no?: number | null;
    bbox?: AnnotationBBox | null;
    note?: string | null;
  }) =>
    api.post<ReviewWorkbenchOutput>(`/api/v1/cases/${caseId}/review-links`,
      { case_id: caseId, ...body }),
  update: (
    caseId: string,
    linkId: string,
    body: {
      expected_revision: number;
      status?: 'confirmed' | 'pending' | 'rejected';
      source_ref?: string | null;
      target_material_id?: string | null;
      page_no?: number | null;
      bbox?: AnnotationBBox | null;
      note?: string | null;
    },
  ) =>
    api.patch<ReviewWorkbenchOutput>(`/api/v1/cases/${caseId}/review-links/${linkId}`,
      { case_id: caseId, link_id: linkId, ...body }),
  remove: (caseId: string, linkId: string, expectedRevision: number) =>
    api.post<ReviewWorkbenchOutput>(`/api/v1/cases/${caseId}/review-links/${linkId}/remove`,
      { case_id: caseId, link_id: linkId, expected_revision: expectedRevision }),
};

/** Code-point offsets from the API, converted for JavaScript's UTF-16 strings. */
export function codePointToUtf16(text: string, codePointOffset: number): number {
  let units = 0;
  let seen = 0;
  for (const char of text) {
    if (seen >= codePointOffset) break;
    units += char.length;
    seen += 1;
  }
  return units;
}

export const annotationsApi = {
  list: (caseId: string, term: string, offset: number, limit: number,
         fileVersionId?: string, signal?: AbortSignal) =>
    api.get<Page<Annotation>>(`/api/v1/cases/${caseId}/annotations${query({
      query: term, file_version_id: fileVersionId, offset, limit,
    })}`, signal),
  create: (caseId: string, body: Omit<Schemas['CreateAnnotationInput'], 'case_id' | 'bbox' | 'frame'> & {
    bbox?: AnnotationBBox | null;
    /** 多帧图片的框选归属；生成类型更新前先在此显式声明。 */
    frame?: number | null;
  }) =>
    api.post<Annotation>(`/api/v1/cases/${caseId}/annotations`, { case_id: caseId, ...body }),
  review: (item: Annotation, text: string) =>
    api.post<Annotation>(`/api/v1/cases/${item.case_id}/annotations/${item.annotation_id}/review`,
      { case_id: item.case_id, annotation_id: item.annotation_id, reviewed_text: text }),
};

/** 办案进度（P4）：写命令返回完整快照；类型全部来自生成契约。 */
export type ProgressSnapshot = Schemas['ProgressSnapshot-Output'];
export type ProgressNodeOut = Schemas['ProgressNodeOut'];
export type ProgressChangeOut = Schemas['ProgressChangeOut'];
export type ProgressRulesOutput = Schemas['ProgressRulesOutput'];
export type ChangeSeqsOutput = Schemas['ChangeSeqsOutput'];

/** 主体关系图（P3 契约）：读取整案工作区，写命令返回同一工作区快照。 */
export type GraphWorkspaceOut = Schemas['GraphWorkspace-Output'];
export type GraphRulesResponse = Schemas['GraphRulesOutput'];
export type SnapshotOutSchemas = Schemas['SnapshotOut'];
export type RemovalImpact = Schemas['RemovalImpactOut'];

export const graphApi = {
  rules: (signal?: AbortSignal) =>
    api.get<GraphRulesResponse>('/api/v1/graph/rules', signal),
  templates: (signal?: AbortSignal) =>
    api.get<GraphTemplateListOut>('/api/v1/graph/templates', signal),
  applyTemplate: (caseId: string, graphId: string, templateKey: string, requestKey?: string) =>
    api.post<GraphWorkspaceOut>(
      `/api/v1/cases/${caseId}/graphs/${graphId}/apply-template`,
      { case_id: caseId, graph_id: graphId, template_key: templateKey, request_key: requestKey },
    ),
  fundFlows: (caseId: string, graphId?: string, signal?: AbortSignal) =>
    api.get<FundFlowAnalysisOut>(
      `/api/v1/cases/${caseId}/graphs/fund-flows${query({ graph_id: graphId })}`, signal),
  /** 整案工作区；传 graphId 只收窄该图的成员、分组与快照。 */
  workspace: (caseId: string, graphId?: string, signal?: AbortSignal) =>
    api.get<GraphWorkspaceOut>(
      `/api/v1/cases/${caseId}/graphs${graphId ? `/${graphId}` : ''}`, signal),
  snapshots: (caseId: string, graphId: string, signal?: AbortSignal) =>
    api.get<Schemas['SnapshotListOutput']>(
      `/api/v1/cases/${caseId}/graphs/${graphId}/snapshots`, signal),
  snapshot: (caseId: string, snapshotId: string, signal?: AbortSignal) =>
    api.get<SnapshotOutSchemas>(`/api/v1/cases/${caseId}/snapshots/${snapshotId}`, signal),
  diff: (caseId: string, snapshotId: string, targetId?: string | null,
         signal?: AbortSignal) =>
    api.get<Schemas['SnapshotDiffOut']>(
      `/api/v1/cases/${caseId}/snapshots/${snapshotId}/diff${query({ target_id: targetId })}`,
      signal),
  removalImpact: (caseId: string, target: { entity_id?: string; relation_id?: string },
                  signal?: AbortSignal) =>
    api.get<RemovalImpact>(
      `/api/v1/cases/${caseId}/graph/removal-impact${query(target)}`, signal),

  addEntity: (caseId: string, body: Omit<Schemas['AddEntityInput'], 'case_id'>) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/entities`,
      { case_id: caseId, ...body }),
  updateEntity: (caseId: string, entityId: string,
                 body: Omit<Schemas['UpdateEntityInput'], 'case_id' | 'entity_id'>) =>
    api.patch<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/entities/${entityId}`,
      { case_id: caseId, entity_id: entityId, ...body }),
  removeEntity: (caseId: string, entityId: string, expectedRevision: number) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/entities/${entityId}/remove`,
      { case_id: caseId, entity_id: entityId, expected_revision: expectedRevision }),
  restoreEntity: (caseId: string, entityId: string, expectedRevision: number) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/entities/${entityId}/restore`,
      { case_id: caseId, entity_id: entityId, expected_revision: expectedRevision }),
  addAlias: (caseId: string, entityId: string, alias: string) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/entities/${entityId}/aliases`,
      { case_id: caseId, entity_id: entityId, alias }),
  removeAlias: (caseId: string, aliasId: string) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/aliases/${aliasId}/remove`,
      { case_id: caseId, alias_id: aliasId }),

  addRelation: (caseId: string, body: Omit<Schemas['AddGraphRelationInput'], 'case_id'>) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/relations`,
      { case_id: caseId, ...body }),
  updateRelation: (caseId: string, relationId: string,
                   body: Omit<Schemas['UpdateRelationInput-Input'], 'case_id' | 'relation_id'>) =>
    api.patch<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/relations/${relationId}`,
      { case_id: caseId, relation_id: relationId, ...body }),
  removeRelation: (caseId: string, relationId: string, expectedRevision: number) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/relations/${relationId}/remove`,
      { case_id: caseId, relation_id: relationId, expected_revision: expectedRevision }),
  restoreRelation: (caseId: string, relationId: string, expectedRevision: number) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/relations/${relationId}/restore`,
      { case_id: caseId, relation_id: relationId, expected_revision: expectedRevision }),

  addSource: (caseId: string, body: Omit<Schemas['AddSourceInput'], 'case_id'>) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/sources`,
      { case_id: caseId, ...body }),
  removeSource: (caseId: string, sourceId: string, downgradeTo?: string | null) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/sources/${sourceId}/remove`,
      { case_id: caseId, source_id: sourceId, downgrade_to: downgradeTo ?? null }),

  createGraph: (caseId: string, body: Omit<Schemas['CreateGraphInput'], 'case_id'>) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/graphs`,
      { case_id: caseId, ...body }),
  updateGraph: (caseId: string, graphId: string,
                body: Omit<Schemas['UpdateGraphInput'], 'case_id' | 'graph_id'>) =>
    api.patch<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/graphs/${graphId}`,
      { case_id: caseId, graph_id: graphId, ...body }),
  removeGraph: (caseId: string, graphId: string, expectedRevision: number) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/graphs/${graphId}/remove`,
      { case_id: caseId, graph_id: graphId, expected_revision: expectedRevision }),
  addToGraph: (caseId: string, graphId: string,
               body: Omit<Schemas['AddToGraphInput'], 'case_id' | 'graph_id'>) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/graphs/${graphId}/members`,
      { case_id: caseId, graph_id: graphId, ...body }),
  removeFromGraph: (caseId: string, graphId: string,
                    body: Omit<Schemas['RemoveFromGraphInput'], 'case_id' | 'graph_id'>) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/graphs/${graphId}/members/remove`,
      { case_id: caseId, graph_id: graphId, ...body }),
  saveLayout: (caseId: string, graphId: string,
               body: Omit<Schemas['SaveLayoutInput'], 'case_id' | 'graph_id'>) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/graphs/${graphId}/layout`,
      { case_id: caseId, graph_id: graphId, ...body }),
  upsertGroup: (caseId: string, graphId: string,
                body: Omit<Schemas['UpsertGroupInput'], 'case_id' | 'graph_id'>) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/graphs/${graphId}/groups`,
      { case_id: caseId, graph_id: graphId, ...body }),
  removeGroup: (caseId: string, groupId: string, expectedRevision: number) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/groups/${groupId}/remove`,
      { case_id: caseId, group_id: groupId, expected_revision: expectedRevision }),
  setNodeGroup: (caseId: string, graphId: string, entityId: string, groupId: string | null) =>
    api.post<GraphWorkspaceOut>(
      `/api/v1/cases/${caseId}/graph/graphs/${graphId}/nodes/${entityId}/group`,
      { case_id: caseId, graph_id: graphId, entity_id: entityId, group_id: groupId }),

  createSnapshot: (caseId: string, graphId: string,
                   body: Omit<Schemas['CreateSnapshotInput'], 'case_id' | 'graph_id'>) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/graphs/${graphId}/snapshots`,
      { case_id: caseId, graph_id: graphId, ...body }),
  restoreSnapshot: (caseId: string, snapshotId: string) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/snapshots/${snapshotId}/restore`,
      { case_id: caseId, snapshot_id: snapshotId }),
  addConsent: (caseId: string, snapshotId: string,
               body: Omit<Schemas['AddConsentInput'], 'case_id' | 'snapshot_id'>) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/snapshots/${snapshotId}/consents`,
      { case_id: caseId, snapshot_id: snapshotId, ...body }),
  acceptChange: (caseId: string, changeId: string) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/changes/${changeId}/accept`,
      { case_id: caseId, change_id: changeId }),
  acceptAll: (caseId: string, changeIds?: string[], expectedSeq?: number | null) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/changes/accept-all`,
      { case_id: caseId, change_ids: changeIds ?? [], expected_seq: expectedSeq ?? null }),
  revertChange: (caseId: string, changeId: string) =>
    api.post<GraphWorkspaceOut>(`/api/v1/cases/${caseId}/graph/changes/${changeId}/revert`,
      { case_id: caseId, change_id: changeId }),
};

/** 证据目录（P3 契约）：上传预览只解析不落库，提交导入全部为待确认草稿。 */
export type EvidenceCatalog = Schemas['EvidenceCatalogOut-Output'];

export const evidenceApi = {
  catalog: (caseId: string, signal?: AbortSignal) =>
    api.get<EvidenceCatalog>(`/api/v1/cases/${caseId}/evidence-catalog`, signal),
  exportUrl: (caseId: string) => `/api/v1/cases/${caseId}/evidence-catalog/export`,
  bundleUrl: (caseId: string) => `/api/v1/cases/${caseId}/evidence-catalog/bundle`,
  /** 解析已上传到本案的目录文件（DOCX / XLSX / CSV），不写库。 */
  previewImport: (caseId: string, form: FormData, signal?: AbortSignal) =>
    api.upload<Schemas['ImportPreviewOutput']>(
      `/api/v1/cases/${caseId}/evidence-catalog/import/preview`, form, signal),
  importCatalog: (caseId: string,
                  body: Omit<Schemas['ImportEvidenceCatalogInput-Input'], 'case_id'>) =>
    api.post<EvidenceCatalog>(`/api/v1/cases/${caseId}/evidence-catalog/import`,
      { case_id: caseId, ...body }),

  addGroup: (caseId: string,
             body: Omit<Schemas['AddEvidenceGroupInput'], 'case_id'>) =>
    api.post<EvidenceCatalog>(`/api/v1/cases/${caseId}/evidence-catalog/groups`,
      { case_id: caseId, ...body }),
  updateGroup: (caseId: string, groupId: string,
                body: Omit<Schemas['UpdateEvidenceGroupInput'], 'case_id' | 'group_id'>) =>
    api.patch<EvidenceCatalog>(`/api/v1/cases/${caseId}/evidence-catalog/groups/${groupId}`,
      { case_id: caseId, group_id: groupId, ...body }),
  reorderGroups: (caseId: string, groupIds: string[]) =>
    api.post<EvidenceCatalog>(`/api/v1/cases/${caseId}/evidence-catalog/groups/reorder`,
      { case_id: caseId, group_ids: groupIds }),
  removeGroup: (caseId: string, groupId: string, expectedRevision: number) =>
    api.post<EvidenceCatalog>(
      `/api/v1/cases/${caseId}/evidence-catalog/groups/${groupId}/remove`,
      { case_id: caseId, group_id: groupId, expected_revision: expectedRevision }),

  addItem: (caseId: string, body: Omit<Schemas['AddEvidenceItemInput'], 'case_id'>) =>
    api.post<EvidenceCatalog>(`/api/v1/cases/${caseId}/evidence-catalog/items`,
      { case_id: caseId, ...body }),
  updateItem: (caseId: string, itemId: string,
               body: Omit<Schemas['UpdateEvidenceItemInput'], 'case_id' | 'item_id'>) =>
    api.patch<EvidenceCatalog>(`/api/v1/cases/${caseId}/evidence-catalog/items/${itemId}`,
      { case_id: caseId, item_id: itemId, ...body }),
  moveItem: (caseId: string, itemId: string,
             body: Omit<Schemas['MoveEvidenceItemInput'], 'case_id' | 'item_id'>) =>
    api.post<EvidenceCatalog>(`/api/v1/cases/${caseId}/evidence-catalog/items/${itemId}/move`,
      { case_id: caseId, item_id: itemId, ...body }),
  removeItem: (caseId: string, itemId: string, expectedRevision: number) =>
    api.post<EvidenceCatalog>(`/api/v1/cases/${caseId}/evidence-catalog/items/${itemId}/remove`,
      { case_id: caseId, item_id: itemId, expected_revision: expectedRevision }),
  confirmItem: (caseId: string, itemId: string, expectedRevision: number) =>
    api.post<EvidenceCatalog>(`/api/v1/cases/${caseId}/evidence-catalog/items/${itemId}/confirm`,
      { case_id: caseId, item_id: itemId, expected_revision: expectedRevision }),
  rejectItem: (caseId: string, itemId: string, expectedRevision: number) =>
    api.post<EvidenceCatalog>(`/api/v1/cases/${caseId}/evidence-catalog/items/${itemId}/reject`,
      { case_id: caseId, item_id: itemId, expected_revision: expectedRevision }),

  addBinding: (caseId: string,
               body: Omit<Schemas['AddEvidenceBindingInput'], 'case_id'>) =>
    api.post<EvidenceCatalog>(`/api/v1/cases/${caseId}/evidence-catalog/bindings`,
      { case_id: caseId, ...body }),
  removeBinding: (caseId: string, bindingId: string) =>
    api.post<EvidenceCatalog>(
      `/api/v1/cases/${caseId}/evidence-catalog/bindings/${bindingId}/remove`,
      { case_id: caseId, binding_id: bindingId }),
  confirmBinding: (caseId: string, bindingId: string, expectedRevision: number) =>
    api.post<EvidenceCatalog>(
      `/api/v1/cases/${caseId}/evidence-catalog/bindings/${bindingId}/confirm`,
      { case_id: caseId, binding_id: bindingId, expected_revision: expectedRevision }),
  rejectBinding: (caseId: string, bindingId: string, expectedRevision: number) =>
    api.post<EvidenceCatalog>(
      `/api/v1/cases/${caseId}/evidence-catalog/bindings/${bindingId}/reject`,
      { case_id: caseId, binding_id: bindingId, expected_revision: expectedRevision }),

  acceptChange: (caseId: string, changeId: string) =>
    api.post<EvidenceCatalog>(
      `/api/v1/cases/${caseId}/evidence-catalog/changes/${changeId}/accept`,
      { case_id: caseId, change_id: changeId }),
  acceptAll: (caseId: string, changeIds?: string[], expectedSeq?: number | null) =>
    api.post<EvidenceCatalog>(`/api/v1/cases/${caseId}/evidence-catalog/changes/accept-all`,
      { case_id: caseId, change_ids: changeIds ?? [], expected_seq: expectedSeq ?? null }),
  revertChange: (caseId: string, changeId: string) =>
    api.post<EvidenceCatalog>(
      `/api/v1/cases/${caseId}/evidence-catalog/changes/${changeId}/revert`,
      { case_id: caseId, change_id: changeId }),
};

/** 诉请金额（P3 契约）：读快照 + 金额候选；写命令返回整份快照。 */
export type ClaimSnapshotOut = Schemas['ClaimSnapshot-Output'];
export type ClaimAmountCandidatesOut = Schemas['ClaimAmountCandidates'];

export const claimsApi = {
  snapshot: (caseId: string, signal?: AbortSignal) =>
    api.get<ClaimSnapshotOut>(`/api/v1/cases/${caseId}/claims`, signal),
  /** 本案 exact_values(kind='amount') 候选；金额无法精确到分时 amount_cents 为 null。 */
  amountCandidates: (caseId: string, term?: string, signal?: AbortSignal) =>
    api.get<ClaimAmountCandidatesOut>(
      `/api/v1/cases/${caseId}/claims/amount-candidates${query({ query: term })}`, signal),
  seq: (caseId: string, signal?: AbortSignal) =>
    api.get<ChangeSeqsOutput>(`/api/v1/cases/${caseId}/changes/seq`, signal),

  addGroup: (caseId: string, body: Omit<Schemas['AddClaimGroupInput'], 'case_id'>) =>
    api.post<ClaimSnapshotOut>(`/api/v1/cases/${caseId}/claims/groups`,
      { case_id: caseId, ...body }),
  updateGroup: (caseId: string, groupId: string,
                body: Omit<Schemas['UpdateClaimGroupInput'], 'case_id' | 'group_id'>) =>
    api.patch<ClaimSnapshotOut>(`/api/v1/cases/${caseId}/claims/groups/${groupId}`,
      { case_id: caseId, group_id: groupId, ...body }),
  moveGroup: (caseId: string, groupId: string, expectedRevision: number,
              direction: 'up' | 'down') =>
    api.post<ClaimSnapshotOut>(`/api/v1/cases/${caseId}/claims/groups/${groupId}/move`,
      { case_id: caseId, group_id: groupId, expected_revision: expectedRevision, direction }),
  removeGroup: (caseId: string, groupId: string, expectedRevision: number) =>
    api.post<ClaimSnapshotOut>(`/api/v1/cases/${caseId}/claims/groups/${groupId}/remove`,
      { case_id: caseId, group_id: groupId, expected_revision: expectedRevision }),

  addItem: (caseId: string, body: Omit<Schemas['AddClaimItemInput'], 'case_id'>) =>
    api.post<ClaimSnapshotOut>(`/api/v1/cases/${caseId}/claims/items`,
      { case_id: caseId, ...body }),
  updateItem: (caseId: string, itemId: string,
               body: Omit<Schemas['UpdateClaimItemInput'], 'case_id' | 'item_id'>) =>
    api.patch<ClaimSnapshotOut>(`/api/v1/cases/${caseId}/claims/items/${itemId}`,
      { case_id: caseId, item_id: itemId, ...body }),
  moveItem: (caseId: string, itemId: string, expectedRevision: number,
             direction: 'up' | 'down') =>
    api.post<ClaimSnapshotOut>(`/api/v1/cases/${caseId}/claims/items/${itemId}/move`,
      { case_id: caseId, item_id: itemId, expected_revision: expectedRevision, direction }),
  removeItem: (caseId: string, itemId: string, expectedRevision: number) =>
    api.post<ClaimSnapshotOut>(`/api/v1/cases/${caseId}/claims/items/${itemId}/remove`,
      { case_id: caseId, item_id: itemId, expected_revision: expectedRevision }),
  restoreItem: (caseId: string, itemId: string, expectedRevision: number) =>
    api.post<ClaimSnapshotOut>(`/api/v1/cases/${caseId}/claims/items/${itemId}/restore`,
      { case_id: caseId, item_id: itemId, expected_revision: expectedRevision }),

  acceptChange: (caseId: string, changeId: string) =>
    api.post<ClaimSnapshotOut>(`/api/v1/cases/${caseId}/claims/changes/${changeId}/accept`,
      { case_id: caseId, change_id: changeId }),
  acceptAll: (caseId: string, changeIds?: string[], expectedSeq?: number | null) =>
    api.post<ClaimSnapshotOut>(`/api/v1/cases/${caseId}/claims/changes/accept-all`,
      { case_id: caseId, change_ids: changeIds ?? [], expected_seq: expectedSeq ?? null }),
  revertChange: (caseId: string, changeId: string) =>
    api.post<ClaimSnapshotOut>(`/api/v1/cases/${caseId}/claims/changes/${changeId}/revert`,
      { case_id: caseId, change_id: changeId }),
  exposure: (caseId: string, signal?: AbortSignal) =>
    api.get<ClaimExposureOutput>(`/api/v1/cases/${caseId}/claims/exposure`, signal),
  saveScenario: (caseId: string, body: {
    scenario_kind: ScenarioKind;
    currency: string;
    recovery_rate_bps: number;
    litigation_cost_cents?: number;
    note?: string | null;
  }) =>
    api.post<ClaimExposureOutput>(`/api/v1/cases/${caseId}/claims/scenarios`,
      { case_id: caseId, ...body }),
  removeScenario: (caseId: string, scenarioId: string, expectedRevision: number) =>
    api.post<ClaimExposureOutput>(
      `/api/v1/cases/${caseId}/claims/scenarios/${scenarioId}/remove`,
      { case_id: caseId, scenario_id: scenarioId, expected_revision: expectedRevision }),
};

export const factEventsApi = {
  list: (
    caseId: string,
    params?: { track?: FactEventTrack; from_date?: string; to_date?: string },
    signal?: AbortSignal,
  ) =>
    api.get<FactTimelineOutput>(`/api/v1/cases/${caseId}/fact-events${query(params ?? {})}`, signal),
  create: (caseId: string, body: Omit<Schemas['CreateFactEventInput'], 'case_id'>) =>
    api.post<FactEventOut>(`/api/v1/cases/${caseId}/fact-events`, { case_id: caseId, ...body }),
  update: (
    caseId: string,
    eventId: string,
    body: { expected_revision: number } & Partial<Omit<
      Schemas['UpdateFactEventInput'], 'case_id' | 'event_id' | 'expected_revision'>>,
  ) =>
    api.patch<FactEventOut>(`/api/v1/cases/${caseId}/fact-events/${eventId}`,
      { case_id: caseId, event_id: eventId, ...body }),
  remove: (caseId: string, eventId: string, expectedRevision: number) =>
    api.post<FactEventOut>(`/api/v1/cases/${caseId}/fact-events/${eventId}/remove`,
      { case_id: caseId, event_id: eventId, expected_revision: expectedRevision }),
};

export const evidenceMatrixApi = {
  get: (caseId: string, signal?: AbortSignal) =>
    api.get<EvidenceMatrixOutput>(`/api/v1/cases/${caseId}/evidence-matrix`, signal),
  exportUrl: (caseId: string) => `/api/v1/cases/${caseId}/evidence-matrix/export`,
  addProposition: (caseId: string, body: { title: string; category?: string | null }) =>
    api.post<EvidenceMatrixOutput>(`/api/v1/cases/${caseId}/evidence-matrix/propositions`,
      { case_id: caseId, ...body }),
  upsertCell: (caseId: string, body: Omit<Schemas['UpsertMatrixCellInput'], 'case_id'>) =>
    api.post<EvidenceMatrixOutput>(`/api/v1/cases/${caseId}/evidence-matrix/cells`,
      { case_id: caseId, ...body }),
  removeCell: (caseId: string, cellId: string, expectedRevision: number) =>
    api.post<EvidenceMatrixOutput>(`/api/v1/cases/${caseId}/evidence-matrix/cells/${cellId}/remove`,
      { case_id: caseId, cell_id: cellId, expected_revision: expectedRevision }),
  acceptProposal: (caseId: string, proposalId: string) =>
    api.post<EvidenceMatrixOutput>(
      `/api/v1/cases/${caseId}/evidence-matrix/proposals/${proposalId}/accept`,
      { case_id: caseId, proposal_id: proposalId }),
  rejectProposal: (caseId: string, proposalId: string) =>
    api.post<EvidenceMatrixOutput>(
      `/api/v1/cases/${caseId}/evidence-matrix/proposals/${proposalId}/reject`,
      { case_id: caseId, proposal_id: proposalId }),
};

export const disputesApi = {
  tree: (caseId: string, signal?: AbortSignal) =>
    api.get<DisputeTreeOutput>(`/api/v1/cases/${caseId}/disputes`, signal),
  addNode: (caseId: string, body: Omit<Schemas['AddDisputeNodeInput'], 'case_id'>) =>
    api.post<DisputeTreeOutput>(`/api/v1/cases/${caseId}/disputes/nodes`,
      { case_id: caseId, ...body }),
  updateNode: (
    caseId: string,
    nodeId: string,
    body: Omit<Schemas['UpdateDisputeNodeInput'], 'case_id' | 'node_id'>,
  ) =>
    api.patch<DisputeTreeOutput>(`/api/v1/cases/${caseId}/disputes/nodes/${nodeId}`,
      { case_id: caseId, node_id: nodeId, ...body }),
  removeNode: (caseId: string, nodeId: string, expectedRevision: number) =>
    api.post<DisputeTreeOutput>(`/api/v1/cases/${caseId}/disputes/nodes/${nodeId}/remove`,
      { case_id: caseId, node_id: nodeId, expected_revision: expectedRevision }),
  reviewNode: (
    caseId: string,
    nodeId: string,
    expectedRevision: number,
    reviewState: 'confirmed' | 'rejected',
  ) =>
    api.post<DisputeTreeOutput>(`/api/v1/cases/${caseId}/disputes/nodes/${nodeId}/review`,
      {
        case_id: caseId,
        node_id: nodeId,
        expected_revision: expectedRevision,
        review_state: reviewState,
      }),
};

export const progressApi = {
  rules: (signal?: AbortSignal) =>
    api.get<ProgressRulesOutput>('/api/v1/progress/rules', signal),
  snapshot: (caseId: string, signal?: AbortSignal) =>
    api.get<ProgressSnapshot>(`/api/v1/cases/${caseId}/progress`, signal),
  seqs: (caseId: string, signal?: AbortSignal) =>
    api.get<ChangeSeqsOutput>(`/api/v1/cases/${caseId}/changes/seq`, signal),
  addNode: (caseId: string, body: Omit<Schemas['AddNodeInput'], 'case_id'>) =>
    api.post<ProgressSnapshot>(`/api/v1/cases/${caseId}/progress/nodes`, { case_id: caseId, ...body }),
  updateNode: (caseId: string, nodeId: string, expectedRevision: number,
               changes: Schemas['NodeChanges']) =>
    api.patch<ProgressSnapshot>(`/api/v1/cases/${caseId}/progress/nodes/${nodeId}`,
      { case_id: caseId, node_id: nodeId, expected_revision: expectedRevision, changes }),
  moveNode: (caseId: string, nodeId: string, expectedRevision: number,
             newParentId: string | null, beforeNodeId?: string | null) =>
    api.post<ProgressSnapshot>(`/api/v1/cases/${caseId}/progress/nodes/${nodeId}/move`,
      { case_id: caseId, node_id: nodeId, expected_revision: expectedRevision,
        new_parent_id: newParentId, before_node_id: beforeNodeId ?? null }),
  setActiveStage: (caseId: string, stageId: string, expectedRevision: number) =>
    api.post<ProgressSnapshot>(`/api/v1/cases/${caseId}/progress/active-stage`,
      { case_id: caseId, stage_id: stageId, expected_revision: expectedRevision }),
  insertFragment: (caseId: string, fragmentKey: string, parentId?: string | null,
                   beforeNodeId?: string | null) =>
    api.post<ProgressSnapshot>(`/api/v1/cases/${caseId}/progress/fragments`,
      { case_id: caseId, fragment_key: fragmentKey, parent_id: parentId ?? null,
        before_node_id: beforeNodeId ?? null }),
  removeNode: (caseId: string, nodeId: string, expectedRevision: number) =>
    api.post<ProgressSnapshot>(`/api/v1/cases/${caseId}/progress/nodes/${nodeId}/remove`,
      { case_id: caseId, node_id: nodeId, expected_revision: expectedRevision }),
  restoreNode: (caseId: string, nodeId: string, expectedRevision: number) =>
    api.post<ProgressSnapshot>(`/api/v1/cases/${caseId}/progress/nodes/${nodeId}/restore`,
      { case_id: caseId, node_id: nodeId, expected_revision: expectedRevision }),
  addRelation: (caseId: string, fromNodeId: string, toNodeId: string,
                relationType: string, note?: string | null) =>
    api.post<ProgressSnapshot>(`/api/v1/cases/${caseId}/progress/relations`,
      { case_id: caseId, from_node_id: fromNodeId, to_node_id: toNodeId,
        relation_type: relationType, note: note ?? null }),
  removeRelation: (caseId: string, relationId: string) =>
    api.post<ProgressSnapshot>(`/api/v1/cases/${caseId}/progress/relations/${relationId}/remove`,
      { case_id: caseId, relation_id: relationId }),
  link: (caseId: string, nodeId: string, target: Schemas['LinkTarget']) =>
    api.post<ProgressSnapshot>(`/api/v1/cases/${caseId}/progress/links`,
      { case_id: caseId, node_id: nodeId, target }),
  unlink: (caseId: string, linkId: string) =>
    api.post<ProgressSnapshot>(`/api/v1/cases/${caseId}/progress/links/${linkId}/remove`,
      { case_id: caseId, link_id: linkId }),
  acceptChange: (caseId: string, changeId: string) =>
    api.post<ProgressSnapshot>(`/api/v1/cases/${caseId}/progress/changes/${changeId}/accept`,
      { case_id: caseId, change_id: changeId }),
  acceptAll: (caseId: string, changeIds?: string[], expectedSeq?: number | null) =>
    api.post<ProgressSnapshot>(`/api/v1/cases/${caseId}/progress/changes/accept-all`,
      { case_id: caseId, change_ids: changeIds ?? [], expected_seq: expectedSeq ?? null }),
  revertChange: (caseId: string, changeId: string) =>
    api.post<ProgressSnapshot>(`/api/v1/cases/${caseId}/progress/changes/${changeId}/revert`,
      { case_id: caseId, change_id: changeId }),
};

/** 图表一源三态导出、程序硬门禁、共现辅助、防漏审计与表格映射（全部类型来自生成契约）。 */
export type ChartPreflightOut = Schemas['ChartPreflight'];
export type ChartAuditBundleOut = Omit<Schemas['ChartAuditBundle-Output'], 'fund_flow'> & {
  /** 资金投影：仅在请求带 graph_scope.currency 时由服务端同批边聚合。 */
  fund_flow?: FundFlowAnalysisOut | null;
};
export type ChartCitationTableOut = Omit<Schemas['ChartCitationTable-Output'], 'fund_flow'> & {
  fund_flow?: FundFlowAnalysisOut | null;
};
/**
 * 服务端投影范围（与 ChartGraphScope 对应）。客户端只声明可见图层/币种，
 * 由服务端在选定 live 或冻结图上过滤边，预检与引用行因此同源。
 */
export interface ChartGraphScopeIn {
  /** null/省略=不按图层过滤；[]=隐藏全部图层。 */
  relation_kinds?: string[] | null;
  include_disputed?: boolean;
  /** 归一化为大写；无币种金额归入 unknown_currency。 */
  currency?: string | null;
}
export type ChartRequestIn = Omit<Schemas['ChartRequest'], 'graph_scope'> & {
  graph_scope?: ChartGraphScopeIn | null;
};
export type CitationRequestIn = Omit<Schemas['CitationRequest'], 'graph_scope'> & {
  graph_scope?: ChartGraphScopeIn | null;
};
export type CooccurrenceOut = Schemas['CooccurrenceOutput-Output'];
export type SegmentHintsOut = Schemas['SegmentHints-Output'];
export type CorpusCoverageMatrixOut = Schemas['CorpusCoverageMatrix-Output'];
export type GraphAuditOut = Schemas['GraphAuditOutput-Output'];
export type EntityCandidateOut = Schemas['EntityCandidateOutput-Output'];
export type TablePreviewOut = Schemas['TablePreviewOutput'];
export type TableCompileOut = Schemas['TableCompileOutput'];
export type TableCommitOut = Schemas['TableCommitOutput-Output'];

export const chartsApi = {
  preflight: (caseId: string, body: ChartRequestIn, signal?: AbortSignal) =>
    api.post<ChartPreflightOut>(`/api/v1/cases/${caseId}/charts/preflight`, body, signal),
  citationTableJson: (caseId: string, body: Omit<CitationRequestIn, 'format'>, signal?: AbortSignal) =>
    api.post<ChartCitationTableOut>(
      `/api/v1/cases/${caseId}/charts/citation-table`, { ...body, format: 'json' }, signal),
  citationTableText: (caseId: string, body: CitationRequestIn & { format: 'md' | 'csv' },
                      signal?: AbortSignal) =>
    api.text('POST', `/api/v1/cases/${caseId}/charts/citation-table`, body, signal),
  auditBundle: (caseId: string, params: {
    chart_type: 'graph' | 'claims';
    target_id: string;
    profile: 'client' | 'court';
    snapshot_id?: string | null;
  }, signal?: AbortSignal) =>
    api.get<ChartAuditBundleOut>(
      `/api/v1/cases/${caseId}/charts/audit-bundle${query(params)}`, signal),
};

export const graphAssistApi = {
  cooccurrence: (caseId: string, params: {
    entity_a_id: string;
    entity_b_id: string;
    scope?: 'originals' | 'working';
    limit?: number;
  }, signal?: AbortSignal) =>
    api.get<CooccurrenceOut>(
      `/api/v1/cases/${caseId}/graphs/assist/cooccurrence${query(params)}`, signal),
  segmentHints: (caseId: string, segmentId: string, signal?: AbortSignal) =>
    api.get<SegmentHintsOut>(
      `/api/v1/cases/${caseId}/graphs/assist/segment-hints${query({ segment_id: segmentId })}`,
      signal),
  audit: (caseId: string, params?: { graph_id?: string; min_mentions?: number },
          signal?: AbortSignal) =>
    api.get<GraphAuditOut>(
      `/api/v1/cases/${caseId}/graphs/assist/audit${query(params ?? {})}`, signal),
  entityCandidates: (caseId: string, materialIds?: string[], signal?: AbortSignal) => {
    const search = new URLSearchParams();
    for (const id of materialIds ?? []) {
      if (id) search.append('material_ids', id);
    }
    const qs = search.toString();
    return api.get<EntityCandidateOut>(
      `/api/v1/cases/${caseId}/graphs/assist/entity-candidates${qs ? `?${qs}` : ''}`, signal);
  },
  materialImpact: (caseId: string, params: {
    material_id?: string;
    evidence_item_id?: string;
    graph_id?: string;
  }, signal?: AbortSignal) =>
    api.get<MaterialImpactOut>(
      `/api/v1/cases/${caseId}/graphs/assist/material-impact${query(params)}`, signal),
  topologyAudit: (caseId: string, params?: { graph_id?: string; large_fund_cents?: number },
                  signal?: AbortSignal) =>
    api.get<TopologyAuditOut>(
      `/api/v1/cases/${caseId}/graphs/assist/topology-audit${query(params ?? {})}`, signal),
};

export const tableImportApi = {
  previewMaterial: (caseId: string, body: Schemas['TablePreviewInput'], signal?: AbortSignal) =>
    api.post<TablePreviewOut>(
      `/api/v1/cases/${caseId}/graphs/import-table/preview`, body, signal),
  previewUpload: (caseId: string, form: FormData, signal?: AbortSignal) =>
    api.upload<TablePreviewOut>(
      `/api/v1/cases/${caseId}/graphs/import-table/preview-upload`, form, signal),
  compile: (caseId: string, body: Schemas['TableCompileInput'], signal?: AbortSignal) =>
    api.post<TableCompileOut>(
      `/api/v1/cases/${caseId}/graphs/import-table/compile`, body, signal),
  commit: (caseId: string, body: Schemas['TableCommitInput'], signal?: AbortSignal) =>
    api.post<TableCommitOut>(
      `/api/v1/cases/${caseId}/graphs/import-table/commit`, body, signal),
};
