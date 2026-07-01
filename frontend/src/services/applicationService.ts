import type { ApplicationRecord, MaterialItem, MaterialPackage, MaterialAlert, MaterialDetailData, MaterialReviewStatusData, AchievementItem, FilledFormField } from '../types/application';
import type { AgentFieldEvidenceMatrix } from './agentService';
import { apiClient } from './apiClient';

interface ApiResponse<T> {
    success: boolean;
    data: T;
    message: string;
}

interface ApplicationApi {
    id: string;
    policy_id?: string;
    status: string;
    created_at: string;
    updated_at?: string;
    pre_review_type?: string | null;
    pre_review_result?: Record<string, unknown> | null;
    material_package?: Record<string, unknown> | null;
    redirect_url?: string | null;
    redirect_time?: string | null;
    estimated_review_stage?: string | null;
    estimated_result_date?: string | null;
    actual_result?: string | null;
    reject_reason?: string | null;
    grant_amount?: number | null;
    estimated_amount_min?: number | null;
    estimated_amount_max?: number | null;
    estimated_amount_text?: string | null;
    estimated_amount_confidence?: number | null;
    estimated_amount_explain?: Record<string, unknown> | null;
    estimated_amount_version?: string | null;
    result_screenshot_url?: string | null;
    policy_title?: string | null;
    policy_agency?: string | null;
    policy_amount?: string | null;
}

interface MaterialApi {
    id: string;
    category: string;
    material_type?: string | null;
    file_name: string;
    file_size?: number | null;
    created_at: string;
    valid_from?: string | null;
    valid_to?: string | null;
    status?: string | null;
    ocr_content?: string | null;
    extracted_data?: Record<string, unknown> | null;
    review_status?: string | null;
    review_detail?: Record<string, unknown> | null;
}

interface MaterialReviewStatusApi {
    id: string;
    review_status?: string | null;
    review_detail?: Record<string, unknown> | null;
    extracted_data?: Record<string, unknown> | null;
    file_name: string;
}

interface BatchMaterialRouteCandidateApi {
    material_template_id: string;
    material_template_name: string;
    material_template_category?: string | null;
    confidence: number;
    reason?: string | null;
}

interface BatchMaterialRouteItemApi {
    material_id: string;
    file_name: string;
    route_status: string;
    review_status?: string | null;
    material_template_id?: string | null;
    material_template_name?: string | null;
    material_template_category?: string | null;
    confidence?: number | null;
    reason?: string | null;
    candidates?: BatchMaterialRouteCandidateApi[];
}

interface BatchMaterialRouteResponseApi {
    uploaded_count: number;
    auto_matched_count: number;
    needs_confirm_count: number;
    unmatched_count: number;
    items: BatchMaterialRouteItemApi[];
    agents?: Array<Record<string, unknown>>;
}

interface EnterpriseApi {
    id: string;
}

export interface GeneratedApplicationFile {
    name: string;
    file_id: string;
    file_type: string;
    download_url: string;
    local_path?: string | null;
    variant?: string | null;
}

export interface ApplicationFormFillResult {
    application_id: string;
    status: string;
    message: string;
    template_title: string;
    template_role: string;
    filled_fields_count: number;
    pending_fields_count: number;
    agent_mode?: string | null;
    confidence?: number | null;
    filled_fields?: Array<Record<string, unknown>>;
    need_user_confirm_fields?: Array<Record<string, unknown>>;
    evidence_report?: Record<string, unknown> | null;
    generated_files: GeneratedApplicationFile[];
}

export interface ApplicationFormAnalyzeField {
    label: string;
    field_type?: string;
    required?: boolean;
    source_hint?: string;
    source_ref?: string;
    fill_strategy?: string;
    risk?: string;
    confidence?: number;
}

export interface ApplicationFormAnalyzeSection {
    name: string;
    purpose?: string;
    fields?: ApplicationFormAnalyzeField[];
    notes?: string[];
    source_ref?: string;
}

export interface ApplicationFormAnalyzeResult {
    policy_id: string;
    template_title: string;
    template_role: string;
    file_name: string;
    source_path: string;
    analyzer_mode: string;
    summary: string;
    section_count: number;
    field_count: number;
    sections: ApplicationFormAnalyzeSection[];
    official_materials_found: string[];
    warnings: string[];
    field_evidence_matrix?: AgentFieldEvidenceMatrix | null;
    raw_analysis?: Record<string, unknown>;
}

export interface GeneratedApplicationSummary {
    id: string;
    status: string;
}

export interface BatchMaterialRouteCandidate {
    materialTemplateId: string;
    materialTemplateName: string;
    materialTemplateCategory?: string;
    confidence: number;
    reason?: string;
}

export interface BatchMaterialRouteItem {
    materialId: string;
    fileName: string;
    routeStatus: 'matched' | 'needs_confirm' | 'unmatched' | string;
    reviewStatus?: string;
    materialTemplateId?: string;
    materialTemplateName?: string;
    materialTemplateCategory?: string;
    confidence: number;
    reason?: string;
    candidates: BatchMaterialRouteCandidate[];
}

export interface BatchMaterialRouteResult {
    uploadedCount: number;
    autoMatchedCount: number;
    needsConfirmCount: number;
    unmatchedCount: number;
    items: BatchMaterialRouteItem[];
    agents: Array<Record<string, unknown>>;
}

const MOCK_POLICY_META: Record<string, { title: string; agency: string; amount: string }> = {
    mock_policy_ai_compute: { title: '人工智能算力平台专项补贴', agency: '苏州市工信局', amount: '最高 50 万' },
    mock_policy_rnd_platform: { title: '企业研发机构与创新平台奖励', agency: '江苏省科技厅', amount: '30 - 100 万' },
    mock_policy_digital_transform: { title: '苏州市智改数转专项资金', agency: '苏州市工信局', amount: '最高 200 万' },
    mock_policy_hightech_cultivation: { title: '高新技术企业培育资金', agency: '苏州市科技局', amount: '20 万' },
    mock_policy_llm_support: { title: '大模型专项扶持计划', agency: '深圳市科技创新委', amount: '最高 500 万' },
};

const MOCK_PRE_REVIEW_TIME: Record<string, string> = {
    app1: '2026-02-25',
    app2: undefined as unknown as string,
    app3: '2026-02-15',
    app4: '2025-10-12',
    app5: '2025-10-10',
};

type MockPackageMeta = {
    totalItems: number;
    completedItems: number;
    status: MaterialPackage['status'];
    lastUpdated: string;
    preReviewScore?: number;
};

const MOCK_PACKAGE_META: Record<string, MockPackageMeta> = {
    mock_policy_ai_compute: {
        totalItems: 8,
        completedItems: 8,
        status: 'ready',
        lastUpdated: '2026-03-01',
        preReviewScore: 92,
    },
    mock_policy_rnd_platform: {
        totalItems: 12,
        completedItems: 7,
        status: 'drafting',
        lastUpdated: '2026-03-03',
    },
    mock_policy_digital_transform: {
        totalItems: 10,
        completedItems: 10,
        status: 'ai_reviewing',
        lastUpdated: '2026-02-28',
        preReviewScore: 78,
    },
    mock_policy_llm_support: {
        totalItems: 15,
        completedItems: 15,
        status: 'exported',
        lastUpdated: '2025-11-15',
        preReviewScore: 88,
    },
};

const MOCK_LLM_DETAIL_CHECKLIST: MaterialDetailData['checklist'] = [
    { name: '企业基本信息', status: 'ready', source: '已匹配：营业执照' },
    { name: '大模型训练技术方案', status: 'ready', source: 'AI 生成并人工修订' },
    { name: '核心算法说明', status: 'ready', source: 'AI 生成并人工修订' },
    { name: '数据来源合规证明', status: 'warning', source: '已上传：数据合规声明', note: '建议补充第三方授权证明原件' },
    { name: '算力资源证明', status: 'ready', source: '已匹配：算力资源证明' },
    { name: 'GPU 资源使用流水', status: 'warning', source: '已上传：平台截图', note: '建议补充完整周期导出明细' },
    { name: '模型评测报告', status: 'missing', note: '缺少权威机构评测报告（含基准集指标）' },
    { name: '安全对齐测试报告', status: 'warning', source: '已上传：内部测试摘要', note: '建议补充第三方红队测试结论' },
    { name: '财务报表', status: 'ready', source: '已匹配：2025年度审计报告' },
    { name: '研发费用专项审计报告', status: 'missing', note: '缺少会计师签章版本（退回关键原因）' },
    { name: '知识产权清单', status: 'ready', source: '已匹配：软著证书（3项）' },
    { name: '研发人员名单', status: 'ready', source: '已匹配：核心技术团队名单' },
    { name: '项目里程碑计划', status: 'ready', source: 'AI 生成并人工修订' },
    { name: '应用落地案例', status: 'warning', source: '已上传：案例简介', note: '建议补充客户验收/上线证明' },
    { name: '风险与应急预案', status: 'ready', source: 'AI 生成并人工修订' },
];

const getMockAppSuffix = (appId?: string): string | undefined => {
    if (!appId) return undefined;
    const m = appId.match(/_(app\d+)$/);
    return m?.[1];
};

const normalizeStatus = (status?: string | null): ApplicationRecord['status'] => {
    if (!status) return 'generating';
    const s = status.toLowerCase();
    if (
        s === 'generating' || s === 'pre_reviewed' || s === 'pending_redirect' ||
        s === 'redirected' || s === 'estimated_reviewing' || s === 'passed' ||
        s === 'rejected' || s === 'returned' || s === 'granted'
    ) {
        return s as ApplicationRecord['status'];
    }
    if (s === 'draft') return 'generating';
    return 'generating';
};

const toWan = (amount?: number | null, fallback?: string | null): string => {
    if (typeof amount === 'number') {
        return `${(amount / 10000).toFixed(amount % 10000 === 0 ? 0 : 1)} 万`;
    }
    return fallback || '以政策原文为准';
};

const mapApplicationApi = (row: ApplicationApi): ApplicationRecord => {
    const mappedStatus = normalizeStatus(row.status);
    const mockMeta = row.policy_id ? MOCK_POLICY_META[row.policy_id] : undefined;
    const appSuffix = getMockAppSuffix(row.id);
    const mappedPreReviewTime = appSuffix ? MOCK_PRE_REVIEW_TIME[appSuffix] : undefined;
    return {
        id: row.id,
        policyTitle: row.policy_title || mockMeta?.title || `政策 ${row.id}`,
        agency: row.policy_agency || mockMeta?.agency || '-',
        amount: row.policy_amount || row.estimated_amount_text || mockMeta?.amount || toWan(row.grant_amount, null),
        estimatedAmountText: row.estimated_amount_text || undefined,
        estimatedAmountConfidence: row.estimated_amount_confidence ?? undefined,
        status: mappedStatus,
        materialGenerateTime: row.created_at ? row.created_at.slice(0, 10) : '-',
        preReviewTime: mappedPreReviewTime || (row.created_at ? row.created_at.slice(0, 10) : undefined),
        preReviewType: row.pre_review_type === 'expert' ? 'expert' : 'ai',
        redirectUrl: row.redirect_url || undefined,
        redirectTime: row.redirect_time ? row.redirect_time.slice(0, 10) : undefined,
        estimatedReviewStage: row.estimated_review_stage || undefined,
        estimatedResultDate: row.estimated_result_date ? row.estimated_result_date.slice(0, 10) : undefined,
        actualResult:
            row.actual_result === 'passed' || row.actual_result === 'rejected' || row.actual_result === 'returned'
                ? row.actual_result
                : undefined,
        resultScreenshotUrl: row.result_screenshot_url || undefined,
        rejectReason: row.reject_reason || undefined,
        grantAmount: row.grant_amount != null ? toWan(row.grant_amount, null) : undefined,
        progress:
            mappedStatus === 'granted' || mappedStatus === 'passed' || mappedStatus === 'rejected' || mappedStatus === 'returned'
                ? 100
                : mappedStatus === 'estimated_reviewing'
                    ? 70
                    : mappedStatus === 'redirected'
                        ? 60
                        : mappedStatus === 'pending_redirect'
                            ? 50
                            : mappedStatus === 'pre_reviewed'
                                ? 35
                                : 15,
    };
};

const normalizeMaterialCategory = (category?: string | null): MaterialItem['category'] => {
    const c = (category || '').toLowerCase();
    if (c === 'license' || c === 'finance' || c === 'qualification' || c === 'ip' || c === 'personnel' || c === 'project') {
        return c as MaterialItem['category'];
    }
    return 'project';
};

const toMaterialStatus = (row: MaterialApi): MaterialItem['status'] => {
    if ((row.status || '').toLowerCase() === 'expired') return 'expired';
    if (!row.valid_to) return 'valid';
    const validTo = new Date(row.valid_to);
    if (Number.isNaN(validTo.getTime())) return 'valid';
    const now = new Date();
    if (validTo.getTime() < now.getTime()) return 'expired';
    const days = Math.ceil((validTo.getTime() - now.getTime()) / (1000 * 60 * 60 * 24));
    if (days <= 30) return 'expiring';
    return 'valid';
};

const mapMaterialApi = (row: MaterialApi): MaterialItem => ({
    id: row.id,
    name: row.file_name,
    category: normalizeMaterialCategory(row.category),
    materialType: row.material_type || '未分类',
    uploadDate: row.created_at ? row.created_at.slice(0, 10) : '-',
    validFrom: row.valid_from || undefined,
    validTo: row.valid_to || undefined,
    status: toMaterialStatus(row),
    fileType: row.file_name.includes('.') ? row.file_name.split('.').pop()?.toUpperCase() || 'FILE' : 'FILE',
    fileSize: row.file_size || undefined,
    ocrContent: row.ocr_content || undefined,
    extractedData: row.extracted_data || undefined,
    reviewStatus: (row.review_status as MaterialItem['reviewStatus']) || undefined,
    reviewDetail: row.review_detail || undefined,
});

const mapBatchMaterialRouteCandidate = (
    row: BatchMaterialRouteCandidateApi,
): BatchMaterialRouteCandidate => ({
    materialTemplateId: String(row.material_template_id || ''),
    materialTemplateName: String(row.material_template_name || ''),
    materialTemplateCategory: row.material_template_category ? String(row.material_template_category) : undefined,
    confidence: typeof row.confidence === 'number' ? row.confidence : 0,
    reason: row.reason ? String(row.reason) : undefined,
});

const mapBatchMaterialRouteResult = (
    row: BatchMaterialRouteResponseApi,
): BatchMaterialRouteResult => ({
    uploadedCount: Number(row.uploaded_count || 0),
    autoMatchedCount: Number(row.auto_matched_count || 0),
    needsConfirmCount: Number(row.needs_confirm_count || 0),
    unmatchedCount: Number(row.unmatched_count || 0),
    agents: Array.isArray(row.agents) ? row.agents : [],
    items: (Array.isArray(row.items) ? row.items : []).map((item) => ({
        materialId: String(item.material_id || ''),
        fileName: String(item.file_name || ''),
        routeStatus: String(item.route_status || 'unmatched'),
        reviewStatus: item.review_status ? String(item.review_status) : undefined,
        materialTemplateId: item.material_template_id ? String(item.material_template_id) : undefined,
        materialTemplateName: item.material_template_name ? String(item.material_template_name) : undefined,
        materialTemplateCategory: item.material_template_category ? String(item.material_template_category) : undefined,
        confidence: typeof item.confidence === 'number' ? item.confidence : 0,
        reason: item.reason ? String(item.reason) : undefined,
        candidates: (Array.isArray(item.candidates) ? item.candidates : []).map(mapBatchMaterialRouteCandidate),
    })),
});

const mapChecklistFromPackage = (pkg?: Record<string, unknown> | null): MaterialDetailData['checklist'] => {
    const rows = (pkg?.checklist as unknown[]) || [];
    return rows
        .map((r) => r as Record<string, unknown>)
        .map((r) => ({
            id: r.id ? String(r.id) : undefined,
            name: String(r.name || '材料项'),
            category: r.category ? String(r.category) : undefined,
            status: (r.status === 'ready' || r.status === 'missing' || r.status === 'warning' ? r.status : 'warning') as 'ready' | 'missing' | 'warning',
            source: r.source ? String(r.source) : undefined,
            note: r.note ? String(r.note) : undefined,
            uploadedMaterialIds: Array.isArray(r.uploaded_material_ids)
                ? r.uploaded_material_ids.map((value) => String(value)).filter(Boolean)
                : undefined,
            uploadedFileNames: Array.isArray(r.uploaded_file_names)
                ? r.uploaded_file_names.map((value) => String(value)).filter(Boolean)
                : undefined,
            uploadedFileCount: typeof r.uploaded_file_count === 'number' ? r.uploaded_file_count : undefined,
        }));
};

const mapGeneratedDocumentsFromPackage = (pkg?: Record<string, unknown> | null): MaterialDetailData['generatedDocuments'] => {
    const rows = (pkg?.generated_documents as unknown[]) || [];
    return rows
        .map((r) => r as Record<string, unknown>)
        .map((r, idx) => ({
            name: String(r.name || `申报材料${idx + 1}`),
            content: String(r.content || ''),
        }))
        .filter((doc) => doc.content.trim().length > 0);
};

const mapGeneratedFormFiles = (rows?: unknown[]): MaterialDetailData['generatedFormFiles'] => (
    (Array.isArray(rows) ? rows : [])
        .map((r) => r as Record<string, unknown>)
        .map((r) => ({
            name: String(r.name || r.file_name || '申报表文件'),
            fileId: String(r.file_id || r.name || ''),
            fileType: String(r.file_type || '').toLowerCase(),
            downloadUrl: String(r.download_url || ''),
            localPath: r.local_path ? String(r.local_path) : undefined,
            variant: r.variant ? String(r.variant) : undefined,
        }))
        .filter((file) => file.fileId && file.downloadUrl)
);

const mapStringArray = (rows: unknown): string[] => (
    Array.isArray(rows) ? rows.map(String).filter(Boolean) : []
);

const mapAgentRows = (rows: unknown) => (
    Array.isArray(rows)
        ? rows
            .map((r) => r as Record<string, unknown>)
            .map((r) => ({
                name: String(r.name || '智能体'),
                status: String(r.status || 'unknown'),
                summary: r.summary ? String(r.summary) : undefined,
            }))
        : []
);

const mapBatchRows = (rows: unknown) => (
    Array.isArray(rows)
        ? rows
            .map((r) => r as Record<string, unknown>)
            .map((r) => ({
                batchName: String(r.batch_name || r.batchName || '申报表批次'),
                status: String(r.status || 'unknown'),
                summary: r.summary ? String(r.summary) : undefined,
                risks: mapStringArray(r.risks),
                nextQuestions: mapStringArray(r.next_questions || r.nextQuestions),
                fieldCount: Array.isArray(r.fields) ? r.fields.length : undefined,
            }))
        : []
);

type FieldFeedbackRow = {
    status?: string;
    note?: string;
};

const feedbackKey = (value: unknown) => String(value || '').trim();
const stripPendingValuePrefix = (value?: string) => (
    value
        ? value.replace(/^(?:\u5f85\u786e\u8ba4|\u8bf7\u786e\u8ba4|\u5efa\u8bae\u786e\u8ba4)\s*[:\uff1a]\s*/, '')
        : value
);

const mapFieldFeedbackIndex = (pkg?: Record<string, unknown> | null): Record<string, FieldFeedbackRow> => {
    const index: Record<string, FieldFeedbackRow> = {};
    const rows = Array.isArray(pkg?.field_evidence_feedback) ? pkg.field_evidence_feedback : [];
    rows.forEach((raw) => {
        const row = raw as Record<string, unknown>;
        const feedback = {
            status: row.status ? String(row.status) : undefined,
            note: row.note ? String(row.note) : undefined,
        };
        [row.target_id, row.field_label].forEach((key) => {
            const normalized = feedbackKey(key);
            if (normalized) index[normalized] = feedback;
        });
    });
    return index;
};

const mapFilledFieldRows = (rows: unknown, feedbackIndex: Record<string, FieldFeedbackRow> = {}) => (
    Array.isArray(rows)
        ? rows
            .map((r) => r as Record<string, unknown>)
            .map((r) => {
                const targetId = r.target_id ? String(r.target_id) : undefined;
                const fieldLabel = String(r.field_label || r.raw_label || '字段');
                const feedback = feedbackIndex[feedbackKey(targetId)] || feedbackIndex[feedbackKey(fieldLabel)];
                return {
                    targetId,
                    fieldLabel,
                    action: r.action ? String(r.action) : undefined,
                    value: r.value != null ? String(r.value) : undefined,
                    sourceType: r.source_type ? String(r.source_type) : undefined,
                    sourceName: r.source_name ? String(r.source_name) : undefined,
                    sourceMaterialId: r.source_material_id ? String(r.source_material_id) : undefined,
                    sourceMaterialFileName: r.source_material_file_name ? String(r.source_material_file_name) : undefined,
                    evidence: r.evidence ? String(r.evidence) : undefined,
                    confidence: typeof r.confidence === 'number' ? r.confidence : undefined,
                    reviewReason: r.review_reason ? String(r.review_reason) : undefined,
                    feedbackStatus: r.feedback_status ? String(r.feedback_status) : feedback?.status,
                    feedbackNote: r.feedback_note ? String(r.feedback_note) : feedback?.note,
                    insertedImagesCount: typeof r.inserted_images_count === 'number' ? r.inserted_images_count : undefined,
                };
            })
        : []
);

const mapImageTargetRows = (rows: unknown) => (
    Array.isArray(rows)
        ? rows
            .map((r) => r as Record<string, unknown>)
            .map((r) => ({
                targetId: r.target_id ? String(r.target_id) : undefined,
                fieldLabel: String(r.field_label || r.raw_label || '图片字段'),
                action: 'insert_image',
                value: r.target_text ? String(r.target_text) : undefined,
                sourceType: 'none',
                evidence: r.row_context ? String(r.row_context) : undefined,
            }))
        : []
);

const mapFieldEvidenceMatrixFromReport = (
    report: Record<string, unknown>,
): AgentFieldEvidenceMatrix | undefined => {
    const auditSummary = (report.field_audit_summary as Record<string, unknown>) || {};
    const auditRows = auditSummary.items;
    const rows = Array.isArray(auditRows) && auditRows.length ? auditRows : report.field_evidence_constraints;
    if (!Array.isArray(rows) || !rows.length) return undefined;
    const items = rows
        .map((r) => r as Record<string, unknown>)
        .map((r, index) => ({
            id: String(r.id || `report-field-${index + 1}`),
            target_id: r.target_id ? String(r.target_id) : undefined,
            field_label: String(r.field_label || '申请表字段'),
            status: String(r.status || 'missing') as AgentFieldEvidenceMatrix['items'][number]['status'],
            status_label: String(r.status_label || '待处理'),
            value: r.value ? String(r.value) : undefined,
            source_type: r.source_type ? String(r.source_type) : undefined,
            source_name: r.source_name ? String(r.source_name) : undefined,
            source_material_id: r.source_material_id ? String(r.source_material_id) : undefined,
            source_material_file_name: r.source_material_file_name ? String(r.source_material_file_name) : undefined,
            source_evidence_terms: Array.isArray(r.source_evidence_terms) ? r.source_evidence_terms.map(String) : undefined,
            material_category: r.material_category ? String(r.material_category) : undefined,
            material_category_label: r.material_category_label ? String(r.material_category_label) : undefined,
            missing_reason: r.missing_reason ? String(r.missing_reason) : undefined,
            priority: typeof r.priority === 'number' ? r.priority : undefined,
            suggested_upload: typeof r.suggested_upload === 'boolean' ? r.suggested_upload : undefined,
            evidence: r.evidence ? String(r.evidence) : undefined,
            suggested_material: r.suggested_material ? String(r.suggested_material) : undefined,
            action: r.action ? String(r.action) : undefined,
            feedback_status: r.feedback_status ? String(r.feedback_status) : undefined,
            feedback_note: r.feedback_note ? String(r.feedback_note) : undefined,
        }))
        .map((item) => (
            item.feedback_status === 'source_correct'
                ? {
                    ...item,
                    status: 'located' as AgentFieldEvidenceMatrix['items'][number]['status'],
                    status_label: '\u5df2\u786e\u8ba4\u91c7\u7528',
                    value: stripPendingValuePrefix(item.value),
                    suggested_material: undefined,
                    action: item.action || '\u7528\u6237\u5df2\u786e\u8ba4\u8be5\u5019\u9009\u6765\u6e90\u6b63\u786e\uff0c\u4e0b\u6b21\u751f\u6210\u5c06\u6b63\u5f0f\u91c7\u7528\u3002',
                }
                : item
        ));
    return {
        policy_id: report.policy_id ? String(report.policy_id) : undefined,
        policy_title: report.policy_title ? String(report.policy_title) : undefined,
        template_title: report.template_title ? String(report.template_title) : undefined,
        message: auditSummary.message ? String(auditSummary.message) : '本次智能填表生成的字段核验清单。',
        summary: {
            total: items.length,
            located: items.filter((item) => ['located', 'image', 'written', 'written_review'].includes(item.status)).length,
            missing: items.filter((item) => ['missing', 'source_wrong', 'skipped'].includes(item.status)).length,
            needs_confirm: items.filter((item) => item.status === 'needs_confirm' || item.status === 'written_review').length,
            image: items.filter((item) => /图片|照片|LOGO|经营场所/.test(item.field_label) || item.status === 'image').length,
            uploaded_candidates: items.filter((item) => Boolean(item.source_material_id || item.source_material_file_name)).length,
        },
        items,
    };
};

const mapFilledFormsFromPackage = (pkg?: Record<string, unknown> | null): MaterialDetailData['filledForms'] => {
    const rows = (pkg?.filled_forms as unknown[]) || [];
    const feedbackIndex = mapFieldFeedbackIndex(pkg);
    return rows
        .map((r) => r as Record<string, unknown>)
        .map((r) => {
            const report = (r.evidence_report as Record<string, unknown>) || {};
            const formAnalysis = (report.form_analysis as Record<string, unknown>) || {};
            return {
                templateTitle: String(r.template_title || '官网申报表'),
                templateRole: String(r.template_role || 'application_form'),
                status: String(r.status || 'generated'),
                message: String(r.message || ''),
                filledFieldsCount: Number(r.filled_fields_count || 0),
                pendingFieldsCount: Number(r.pending_fields_count || 0),
                agentMode: r.agent_mode ? String(r.agent_mode) : report.agent_mode ? String(report.agent_mode) : undefined,
                confidence: typeof r.confidence === 'number' ? r.confidence : typeof report.confidence === 'number' ? report.confidence : undefined,
                generatedAt: r.generated_at ? String(r.generated_at) : report.generated_at ? String(report.generated_at) : undefined,
                generatedFiles: mapGeneratedFormFiles(r.generated_files as unknown[]) || [],
                agents: mapAgentRows(report.agents),
                batchReports: mapBatchRows(report.batch_reports),
                filledFields: mapFilledFieldRows(report.filled_fields, feedbackIndex),
                pendingFields: [
                    ...mapFilledFieldRows(report.pending_fields, feedbackIndex),
                    ...mapFilledFieldRows(r.need_user_confirm_fields, feedbackIndex),
                ] as FilledFormField[],
                placeholderFields: mapFilledFieldRows(report.placeholder_fields, feedbackIndex),
                skippedFields: mapFilledFieldRows(report.skipped_fields, feedbackIndex),
                imageTargets: mapImageTargetRows(formAnalysis.image_targets),
                fieldEvidenceMatrix: mapFieldEvidenceMatrixFromReport(report),
                risks: mapStringArray(report.risks),
                nextQuestions: mapStringArray(report.next_questions),
                llmError: report.llm_error ? String(report.llm_error) : undefined,
                testDraft: Boolean(r.test_draft),
            };
        });
};

const mapPreReviewReport = (v?: Record<string, unknown> | null) => {
    if (!v) return undefined;
    const errors = Array.isArray(v.errors) ? v.errors.map(String) : [];
    const warnings = Array.isArray(v.warnings) ? v.warnings.map(String) : [];
    const suggestions = Array.isArray(v.suggestions) ? v.suggestions.map(String) : [];
    if (!errors.length && !warnings.length && !suggestions.length) return undefined;
    return { errors, warnings, suggestions };
};

const inferPackageStatus = (app: ApplicationApi): MaterialPackage['status'] => {
    const s = normalizeStatus(app.status);
    if (s === 'generating') return 'drafting';
    if (s === 'pre_reviewed') return 'ai_reviewing';
    if (s === 'pending_redirect' || s === 'redirected' || s === 'estimated_reviewing') return 'ready';
    return 'exported';
};

export const ApplicationService = {
    getApplications: async (): Promise<ApplicationRecord[]> => {
        const response = await apiClient.get<ApiResponse<ApplicationApi[]>>('/api/v1/applications');
        return (response.data.data || []).map(mapApplicationApi);
    },

    getGeneratedApplicationForPolicy: async (policyId: string): Promise<GeneratedApplicationSummary | null> => {
        const response = await apiClient.get<ApiResponse<ApplicationApi[]>>('/api/v1/applications');
        const app = (response.data.data || []).find((row) => {
            const pkg = row.material_package;
            return row.policy_id === policyId && !!pkg && Object.keys(pkg).length > 0;
        });
        return app ? { id: app.id, status: app.status } : null;
    },

    getMaterials: async (): Promise<MaterialItem[]> => {
        const response = await apiClient.get<ApiResponse<MaterialApi[]>>('/api/v1/materials');
        return (response.data.data || []).map(mapMaterialApi);
    },

    uploadProjectMaterial: async (file: File): Promise<MaterialItem> => {
        const enterpriseRes = await apiClient.get<ApiResponse<EnterpriseApi>>('/api/v1/enterprises/mine');
        const enterpriseId = enterpriseRes.data.data?.id;
        if (!enterpriseId) {
            throw new Error('企业画像不存在，无法上传素材');
        }

        const form = new FormData();
        form.append('file', file);
        const response = await apiClient.post<ApiResponse<MaterialApi>>('/api/v1/materials/upload', form, {
            params: {
                entity_id: enterpriseId,
                entity_type: 'enterprise',
                category: 'project',
            },
            headers: {
                'Content-Type': 'multipart/form-data',
            },
        });
        return mapMaterialApi(response.data.data);
    },

    uploadProjectMaterials: async (files: File[]): Promise<MaterialItem[]> => {
        const uploaded: MaterialItem[] = [];
        for (const file of files) {
            uploaded.push(await ApplicationService.uploadProjectMaterial(file));
        }
        return uploaded;
    },

    uploadPolicyEvidenceMaterial: async (
        file: File,
        policyId: string,
        requirementText: string,
        conditionIndex?: number,
        options?: {
            materialTemplateId?: string;
            materialTemplateName?: string;
            materialTemplateCategory?: string;
        },
    ): Promise<MaterialItem> => {
        const enterpriseRes = await apiClient.get<ApiResponse<EnterpriseApi>>('/api/v1/enterprises/mine');
        const enterpriseId = enterpriseRes.data.data?.id;
        if (!enterpriseId) {
            throw new Error('企业画像不存在，无法上传佐证材料');
        }

        const form = new FormData();
        form.append('file', file);
        const params: Record<string, string | number> = {
            entity_id: enterpriseId,
            entity_type: 'enterprise',
            category: 'project',
            policy_id: policyId,
            requirement_text: requirementText,
        };
        if (typeof conditionIndex === 'number') {
            params.condition_index = conditionIndex;
        }
        if (options?.materialTemplateId) {
            params.material_template_id = options.materialTemplateId;
        }
        if (options?.materialTemplateName) {
            params.material_template_name = options.materialTemplateName;
        }
        if (options?.materialTemplateCategory) {
            params.material_template_category = options.materialTemplateCategory;
        }

        const response = await apiClient.post<ApiResponse<MaterialApi>>('/api/v1/materials/upload', form, {
            params: {
                ...params,
            },
            headers: {
                'Content-Type': 'multipart/form-data',
            },
        });
        return mapMaterialApi(response.data.data);
    },

    uploadPolicyEvidenceMaterials: async (
        files: File[],
        policyId: string,
        requirementText: string,
        conditionIndex?: number,
        options?: {
            materialTemplateId?: string;
            materialTemplateName?: string;
            materialTemplateCategory?: string;
        },
    ): Promise<MaterialItem[]> => {
        const uploaded: MaterialItem[] = [];
        for (const file of files) {
            uploaded.push(await ApplicationService.uploadPolicyEvidenceMaterial(
                file,
                policyId,
                requirementText,
                conditionIndex,
                options,
            ));
        }
        return uploaded;
    },

    batchAutoRoutePolicyMaterials: async (
        files: File[],
        policyId: string,
    ): Promise<BatchMaterialRouteResult> => {
        const enterpriseRes = await apiClient.get<ApiResponse<EnterpriseApi>>('/api/v1/enterprises/mine');
        const enterpriseId = enterpriseRes.data.data?.id;
        if (!enterpriseId) {
            throw new Error('企业画像不存在，无法上传申报材料');
        }

        const form = new FormData();
        files.forEach((file) => form.append('files', file));
        const response = await apiClient.post<ApiResponse<BatchMaterialRouteResponseApi>>('/api/v1/materials/batch-auto-route', form, {
            params: {
                entity_id: enterpriseId,
                entity_type: 'enterprise',
                category: 'project',
                policy_id: policyId,
            },
            headers: {
                'Content-Type': 'multipart/form-data',
            },
        });
        return mapBatchMaterialRouteResult(response.data.data);
    },

    exportDocx: async (applicationId: string): Promise<void> => {
        const response = await apiClient.get(`/api/v1/applications/${applicationId}/export-docx`, {
            responseType: 'blob',
        });
        const blob = response.data as Blob;
        const disposition = (response.headers as Record<string, string>)?.['content-disposition'] || '';
        const match = disposition.match(/filename\*=UTF-8''(.+)/);
        const filename = match ? decodeURIComponent(match[1]) : '申报材料包.docx';
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        window.URL.revokeObjectURL(url);
    },

    fillPolicyForm: async (
        policyId: string,
        payload: { attachmentUrl?: string; attachmentTitle?: string }
    ): Promise<ApplicationFormFillResult> => {
        const enterpriseRes = await apiClient.get<ApiResponse<EnterpriseApi>>('/api/v1/enterprises/mine');
        const enterpriseId = enterpriseRes.data.data?.id;
        if (!enterpriseId) {
            throw new Error('未找到当前企业画像，请先完善企业资料');
        }
        const response = await apiClient.post<ApiResponse<ApplicationFormFillResult>>(`/api/v1/applications/policy/${policyId}/fill-form`, {
            entity_id: enterpriseId,
            entity_type: 'enterprise',
            attachment_url: payload.attachmentUrl,
            attachment_title: payload.attachmentTitle,
        }, { timeout: 240000 });
        return response.data.data;
    },

    analyzePolicyAttachment: async (
        policyId: string,
        attachmentIndex: number,
    ): Promise<ApplicationFormAnalyzeResult> => {
        const response = await apiClient.get<ApiResponse<ApplicationFormAnalyzeResult>>(
            `/api/v1/applications/policy/${policyId}/attachments/${attachmentIndex}/analyze`,
            { timeout: 180000 },
        );
        return response.data.data;
    },

    analyzePolicyForm: async (policyId: string): Promise<ApplicationFormAnalyzeResult> => {
        const response = await apiClient.get<ApiResponse<ApplicationFormAnalyzeResult>>(
            `/api/v1/applications/policy/${policyId}/form/analyze`,
            { timeout: 180000 },
        );
        return response.data.data;
    },

    downloadGeneratedFile: async (file: GeneratedApplicationFile): Promise<void> => {
        const response = await apiClient.get(file.download_url, { responseType: 'blob' });
        const blob = response.data as Blob;
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = file.name;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        window.URL.revokeObjectURL(url);
    },

    downloadPolicyAttachment: async (
        policyId: string,
        attachmentIndex: number,
        fallbackName: string,
    ): Promise<void> => {
        const response = await apiClient.get(`/api/v1/applications/policy/${policyId}/attachments/${attachmentIndex}/download`, {
            params: { prefer_converted: true },
            responseType: 'blob',
        });
        const blob = response.data as Blob;
        const disposition = (response.headers as Record<string, string>)?.['content-disposition'] || '';
        const utf8Match = disposition.match(/filename\*=UTF-8''([^;]+)/i);
        const plainMatch = disposition.match(/filename="?([^";]+)"?/i);
        const filename = utf8Match
            ? decodeURIComponent(utf8Match[1])
            : plainMatch
                ? plainMatch[1]
                : fallbackName || '政策附件';
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        window.URL.revokeObjectURL(url);
    },

    deleteMaterial: async (materialId: string): Promise<void> => {
        await apiClient.delete(`/api/v1/materials/${materialId}`);
    },

    getMaterialReviewStatus: async (materialId: string): Promise<MaterialReviewStatusData> => {
        const response = await apiClient.get<ApiResponse<MaterialReviewStatusApi>>(`/api/v1/materials/${materialId}/review-status`);
        const row = response.data.data;
        return {
            id: row.id,
            reviewStatus: (row.review_status as MaterialReviewStatusData['reviewStatus']) || 'none',
            reviewDetail: row.review_detail || undefined,
            extractedData: row.extracted_data || undefined,
            fileName: row.file_name,
        };
    },

    getMaterial: async (materialId: string): Promise<MaterialItem> => {
        const response = await apiClient.get<ApiResponse<MaterialApi>>(`/api/v1/materials/${materialId}`, { timeout: 10000 });
        return mapMaterialApi(response.data.data);
    },

    getMaterialPreview: async (materialId: string): Promise<MaterialItem> => {
        const response = await apiClient.get<ApiResponse<MaterialApi>>(`/api/v1/materials/${materialId}/preview`, { timeout: 10000 });
        return mapMaterialApi(response.data.data);
    },

    getMaterialFileBlob: async (materialId: string): Promise<{ blob: Blob; contentType: string }> => {
        const response = await apiClient.get<Blob>(`/api/v1/materials/${materialId}/file`, {
            responseType: 'blob',
            timeout: 30000,
        });
        return {
            blob: response.data,
            contentType: response.headers['content-type'] || response.data.type || '',
        };
    },

    reReviewMaterial: async (
        materialId: string,
        policyId: string,
        requirementText: string,
        conditionIndex?: number,
        options?: {
            materialTemplateId?: string;
            materialTemplateName?: string;
            materialTemplateCategory?: string;
        },
    ): Promise<MaterialItem> => {
        const form = new FormData();
        form.append('file', new Blob([]));
        const params: Record<string, string | number> = {
            policy_id: policyId,
            requirement_text: requirementText,
        };
        if (typeof conditionIndex === 'number') {
            params.condition_index = conditionIndex;
        }
        if (options?.materialTemplateId) {
            params.material_template_id = options.materialTemplateId;
        }
        if (options?.materialTemplateName) {
            params.material_template_name = options.materialTemplateName;
        }
        if (options?.materialTemplateCategory) {
            params.material_template_category = options.materialTemplateCategory;
        }
        const response = await apiClient.post<ApiResponse<MaterialApi>>(`/api/v1/materials/${materialId}/re-review`, form, {
            params,
        });
        return mapMaterialApi(response.data.data);
    },

    getPackages: async (): Promise<MaterialPackage[]> => {
        const response = await apiClient.get<ApiResponse<ApplicationApi[]>>('/api/v1/applications');
        const apps = response.data.data || [];
        return apps
            .map((app) => {
            const mockMeta = app.policy_id ? MOCK_POLICY_META[app.policy_id] : undefined;
            const mockPkg = app.policy_id ? MOCK_PACKAGE_META[app.policy_id] : undefined;
            const checklist = mapChecklistFromPackage(app.material_package);
            const packageChecklist = app.policy_id === 'mock_policy_llm_support' ? MOCK_LLM_DETAIL_CHECKLIST : checklist;
            const preReview = mapPreReviewReport(app.pre_review_result || undefined);
            return {
                id: `pkg_${app.id}`,
                policyTitle: app.policy_title || mockMeta?.title || `政策 ${app.id}`,
                totalItems: mockPkg?.totalItems ?? packageChecklist.length,
                completedItems: mockPkg?.completedItems ?? packageChecklist.filter((i) => i.status === 'ready').length,
                status: mockPkg?.status ?? inferPackageStatus(app),
                lastUpdated: mockPkg?.lastUpdated ?? ((app.updated_at || app.created_at || '').slice(0, 10) || '-'),
                preReviewScore: mockPkg?.preReviewScore ?? (typeof app.pre_review_result?.score === 'number' ? Number(app.pre_review_result.score) : undefined),
                materialChecklist: packageChecklist.length ? packageChecklist : undefined,
                preReviewReport: preReview,
            };
            });
    },

    getMaterialAlerts: async (): Promise<MaterialAlert[]> => {
        const materials = await ApplicationService.getMaterials();
        const expiring = materials.filter((m) => m.status === 'expiring');
        const expired = materials.filter((m) => m.status === 'expired');
        const alerts: MaterialAlert[] = [];
        if (expired.length > 0) {
            alerts.push({ missingName: `过期素材（${expired[0].name} 等）`, requiredByCount: expired.length });
        }
        if (expiring.length > 0) {
            alerts.push({ missingName: `即将过期素材（${expiring[0].name} 等）`, requiredByCount: expiring.length });
        }
        return alerts;
    },

    getMaterialDetail: async (appId: string): Promise<MaterialDetailData> => {
        const [appRes, materials] = await Promise.all([
            apiClient.get<ApiResponse<ApplicationApi>>(`/api/v1/applications/${appId}`),
            ApplicationService.getMaterials(),
        ]);
        const app = appRes.data.data;
        const appSuffix = getMockAppSuffix(app.id);
        const checklistFromPkg = mapChecklistFromPackage(app.material_package);
        const checklist = app.policy_id === 'mock_policy_llm_support' && appSuffix === 'app5'
            ? MOCK_LLM_DETAIL_CHECKLIST
            : checklistFromPkg.length
            ? checklistFromPkg
            : materials.slice(0, 8).map((m) => ({
                name: m.name,
                status: (m.status === 'expired' ? 'missing' : m.status === 'expiring' ? 'warning' : 'ready') as 'ready' | 'missing' | 'warning',
                source: `已从素材库匹配：${m.materialType}`,
                note: m.status === 'expired' ? '素材已过期，请更新后重试' : undefined,
            }));

        const total = checklist.length || 1;
        const ready = checklist.filter((i) => i.status === 'ready').length;
        const completeness = Math.round((ready / total) * 100);

        const report = mapPreReviewReport(app.pre_review_result || undefined);
        const status = normalizeStatus(app.status);
        const isReturned = status === 'returned' || app.actual_result === 'returned';

        return {
            applicationId: app.id,
            policyTitle: app.policy_title || (app.policy_id ? MOCK_POLICY_META[app.policy_id]?.title : undefined) || `政策 ${app.id}`,
            agency: app.policy_agency || (app.policy_id ? MOCK_POLICY_META[app.policy_id]?.agency : undefined) || '-',
            completeness,
            checklist,
            generatedFormFiles: mapGeneratedFormFiles((app.material_package?.generated_form_files as unknown[]) || []),
            filledForms: mapFilledFormsFromPackage(app.material_package),
            testDraft: Boolean(app.material_package?.test_draft),
            generatedDocuments: mapGeneratedDocumentsFromPackage(app.material_package),
            smartSuggestions: app.policy_id === 'mock_policy_llm_support' && appSuffix === 'app5'
                ? [
                    '先补齐红色缺失项，再处理黄色预警项，重新发起 AI 预审。',
                    '研发费用专审报告需上传含会计师签章的最终版，否则会持续触发退回。',
                    '建议新增第三方模型评测报告与安全红队报告，显著降低复审风险。',
                ]
                : report?.suggestions || (checklist.some((c) => c.status !== 'ready')
                    ? ['优先补齐缺失/预警材料后，再发起预审。']
                    : []),
            preReviewScore: typeof app.pre_review_result?.score === 'number' ? Number(app.pre_review_result.score) : undefined,
            preReviewReport: report,
            isFinalized: status === 'passed' || status === 'granted',
            finalScore: status === 'passed' || status === 'granted'
                ? (typeof app.pre_review_result?.score === 'number' ? Number(app.pre_review_result.score) : undefined)
                : undefined,
            redirectUrl: app.redirect_url || undefined,
            redirectLabel: app.redirect_url ? '官方申报平台' : undefined,
            reviewResult: isReturned ? 'returned' : app.actual_result === 'rejected' ? 'rejected' : app.actual_result === 'passed' ? 'passed' : undefined,
            failureAnalysis: isReturned
                ? (app.policy_id === 'mock_policy_llm_support' && appSuffix === 'app5'
                    ? {
                        summary: '本次申报被退回，核心问题集中在研发费用专项审计报告与模型评测证明两项关键审核字段。',
                        keyPoints: [
                            '研发费用专项审计报告缺少会计师签章，无法通过财务真实性核验。',
                            '模型评测报告缺失，导致技术先进性与效果证明不足。',
                            '数据来源合规与安全对齐材料证据链不完整，存在复审驳回风险。',
                        ],
                        criticalFields: ['研发费用专项审计报告', '会计师签章', '模型评测报告', '数据来源合规', '安全对齐'],
                    }
                    : {
                        summary: app.reject_reason || '本次材料被退回，主要原因集中在关键字段完整性与一致性问题。',
                        keyPoints: [
                            app.reject_reason || '关键审核项未通过，请根据退回意见逐项修正。',
                            '建议先修复红色缺失项，再处理黄色预警项。',
                            '修复后重新提交并再次执行预审，确认错误项清零。',
                        ],
                        criticalFields: ['退回原因', '缺失材料', '预警项'],
                    })
                : undefined,
        };
    },

    submitFeedback: async (
        applicationId: string,
        payload: { result: 'passed' | 'rejected' | 'returned'; rejectReason?: string; grantAmount?: string }
    ): Promise<void> => {
        const parsedGrant = payload.grantAmount ? Number(payload.grantAmount) : undefined;
        await apiClient.post(`/api/v1/applications/${applicationId}/feedback`, {
            result: payload.result,
            reject_reason: payload.rejectReason || undefined,
            grant_amount: Number.isFinite(parsedGrant) ? parsedGrant : undefined,
        });
    },

    submitFieldEvidenceFeedback: async (
        applicationId: string,
        payload: {
            fieldLabel: string;
            targetId?: string | null;
            status: string;
            note?: string;
            sourceName?: string | null;
            evidence?: string | null;
            materialId?: string | null;
            materialFileName?: string | null;
        },
    ): Promise<void> => {
        await apiClient.post(`/api/v1/applications/${applicationId}/field-feedback`, {
            field_label: payload.fieldLabel,
            target_id: payload.targetId || undefined,
            status: payload.status,
            note: payload.note || undefined,
            source_name: payload.sourceName || undefined,
            evidence: payload.evidence || undefined,
            material_id: payload.materialId || undefined,
            material_file_name: payload.materialFileName || undefined,
        });
    },

    getAchievements: async (): Promise<AchievementItem[]> => {
        const response = await apiClient.get<ApiResponse<AchievementItem[]>>('/api/v1/enterprises/me/achievements');
        return response.data.data || [];
    },

    generateApplicationMaterial: async (
        policyId: string,
        options?: { allowIncomplete?: boolean },
    ): Promise<ApplicationApi> => {
        const enterpriseRes = await apiClient.get<ApiResponse<EnterpriseApi>>('/api/v1/enterprises/mine');
        const enterpriseId = enterpriseRes.data.data?.id;
        if (!enterpriseId) {
            throw new Error('未找到当前企业画像，请先完善企业资料');
        }
        const response = await apiClient.post<ApiResponse<ApplicationApi>>('/api/v1/applications/generate-material', {
            policy_id: policyId,
            entity_id: enterpriseId,
            entity_type: 'enterprise',
            allow_incomplete: !!options?.allowIncomplete,
        }, { timeout: 240000 });
        return response.data.data;
    },
};
