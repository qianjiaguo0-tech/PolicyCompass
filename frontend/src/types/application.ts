// ==================== 申报记录 ====================

export type AppStatus =
    | 'generating'          // 材料生成中
    | 'pre_reviewed'        // 预审完成
    | 'pending_redirect'    // 待前往申报
    | 'redirected'          // 已前往申报
    | 'estimated_reviewing' // 预估审核中
    | 'passed'              // 已通过
    | 'rejected'            // 未通过
    | 'returned'            // 已退回
    | 'granted';            // 已拨付

export interface ApplicationRecord {
    id: string;
    policyTitle: string;
    agency: string;
    amount: string;
    estimatedAmountText?: string;
    estimatedAmountConfidence?: number;
    status: AppStatus;

    // 时间线
    materialGenerateTime: string;
    preReviewTime?: string;
    preReviewType?: 'ai' | 'expert';

    // 跳转
    redirectUrl?: string;
    redirectTime?: string;

    // 预估审核
    estimatedReviewStage?: string;
    estimatedResultDate?: string;

    // 用户反馈
    actualResult?: 'passed' | 'rejected' | 'returned';
    resultScreenshotUrl?: string;
    rejectReason?: string;
    grantAmount?: string;

    progress: number;
}

// ==================== 素材管理 ====================

export type MaterialCategory = 'license' | 'finance' | 'qualification' | 'ip' | 'personnel' | 'project';
export type MaterialStatus = 'valid' | 'expiring' | 'expired';

export type MaterialReviewStatus = 'none' | 'reviewing' | 'ocr_processing' | 'passed' | 'failed';

export interface MaterialItem {
    id: string;
    name: string;
    category: MaterialCategory;
    materialType: string;           // 具体类型（营业执照/审计报告 etc.）
    uploadDate: string;
    validFrom?: string;
    validTo?: string;
    status: MaterialStatus;
    fileType: string;
    fileSize?: number;              // 字节
    ocrContent?: string;            // OCR 原始文本
    extractedData?: Record<string, unknown>;  // 结构化提取数据
    reviewStatus?: MaterialReviewStatus;
    reviewDetail?: Record<string, unknown>;
}

export interface MaterialReviewStatusData {
    id: string;
    reviewStatus: MaterialReviewStatus;
    reviewDetail?: Record<string, unknown>;
    extractedData?: Record<string, unknown>;
    fileName: string;
}

// ==================== 企业成果 ====================

export type AchievementType = 'certification' | 'funding' | 'filing' | 'other';

export interface AchievementItem {
    id: string;
    enterpriseId: string;
    policyId?: string | null;
    applicationId?: string | null;
    achievementType: AchievementType;
    title: string;
    description?: string | null;
    grantAmount?: number | null;
    grantedAt?: string | null;
    evidence?: Record<string, unknown> | null;
    createdAt: string;
}

// ==================== 材料工厂 ====================

export type PackageStatus = 'drafting' | 'ai_reviewing' | 'expert_reviewing' | 'ready' | 'exported';

export interface ChecklistItem {
    id?: string;
    name: string;
    category?: string;
    status: 'ready' | 'missing' | 'warning';
    source?: string;
    note?: string;
    uploadedMaterialIds?: string[];
    uploadedFileNames?: string[];
    uploadedFileCount?: number;
}

export interface PreReviewReport {
    errors: string[];
    warnings: string[];
    suggestions: string[];
}

export interface GeneratedFormFile {
    name: string;
    fileId: string;
    fileType: string;
    downloadUrl: string;
    localPath?: string | null;
    variant?: 'submit' | 'review' | 'report' | string | null;
}

export interface AgentExecutionItem {
    name: string;
    status: string;
    summary?: string;
}

export interface AgentBatchReport {
    batchName: string;
    status: string;
    summary?: string;
    risks?: string[];
    nextQuestions?: string[];
    fieldCount?: number;
}

export interface FilledFormField {
    targetId?: string;
    fieldLabel: string;
    action?: string;
    value?: string;
    sourceType?: string;
    sourceName?: string;
    sourceMaterialId?: string;
    sourceMaterialFileName?: string;
    evidence?: string;
    confidence?: number;
    reviewReason?: string;
    feedbackStatus?: string;
    feedbackNote?: string;
    insertedImagesCount?: number;
}

export interface FilledApplicationForm {
    templateTitle: string;
    templateRole: string;
    status: string;
    message: string;
    filledFieldsCount: number;
    pendingFieldsCount: number;
    agentMode?: string | null;
    confidence?: number | null;
    generatedAt?: string | null;
    generatedFiles: GeneratedFormFile[];
    agents?: AgentExecutionItem[];
    batchReports?: AgentBatchReport[];
    filledFields?: FilledFormField[];
    pendingFields?: FilledFormField[];
    placeholderFields?: FilledFormField[];
    skippedFields?: FilledFormField[];
    imageTargets?: FilledFormField[];
    fieldEvidenceMatrix?: unknown;
    risks?: string[];
    nextQuestions?: string[];
    llmError?: string;
    testDraft?: boolean;
}

export interface MaterialPackage {
    id: string;
    policyTitle: string;
    totalItems: number;
    completedItems: number;
    status: PackageStatus;
    lastUpdated: string;
    preReviewScore?: number;
    materialChecklist?: ChecklistItem[];
    preReviewReport?: PreReviewReport;
}

// ==================== 素材缺失提示 ====================

export interface MaterialAlert {
    missingName: string;
    requiredByCount: number;       // 几项政策需要
}

// ==================== 材料生成详情页 ====================

export interface MaterialDetailData {
    applicationId: string;
    policyTitle: string;
    agency: string;
    completeness: number;            // 0-100 材料完整度
    checklist: ChecklistItem[];
    generatedFormFiles?: GeneratedFormFile[];
    filledForms?: FilledApplicationForm[];
    testDraft?: boolean;
    generatedDocuments?: Array<{
        name: string;
        content: string;
    }>;
    smartSuggestions: string[];
    preReviewScore?: number;
    preReviewReport?: PreReviewReport;
    isFinalized: boolean;            // 是否已定稿
    finalScore?: number;
    redirectUrl?: string;
    redirectLabel?: string;          // "科学技术部政务服务平台" 等
    reviewResult?: 'returned' | 'rejected' | 'passed';
    failureAnalysis?: {
        summary: string;
        keyPoints: string[];
        criticalFields: string[];
    };
}
