import { apiClient } from './apiClient';

export interface AgentProfileSummary {
    ready: boolean;
    enterprise_id?: string;
    enterprise_name?: string;
    completeness_score?: number;
    material_count?: number;
    message?: string;
}

export interface AgentIntent {
    code: string;
    label: string;
    description: string;
    confidence: number;
    matched_keywords: string[];
}

export interface AgentToolStep {
    name: string;
    status: 'done' | 'blocked' | 'empty' | string;
    detail: string;
}

export interface AgentTraceStep {
    stage: string;
    status: 'done' | 'failed' | 'blocked' | string;
    model?: string | null;
    summary: string;
}

export interface AgentExecutionStep {
    id: string;
    name: string;
    role: string;
    status: 'done' | 'partial' | 'pending' | 'ready' | 'empty' | 'fallback' | 'failed' | 'blocked' | string;
    model?: string | null;
    input?: unknown;
    output?: string;
}

export interface AgentEvidenceItem {
    id: string;
    type: 'material' | 'form_flow' | 'condition' | string;
    requirement: string;
    status: 'covered' | 'missing' | 'form_flow' | 'risk' | string;
    status_label: string;
    matched_material_id?: string | null;
    matched_material_name?: string | null;
    evidence?: string | null;
    confidence?: number | null;
    action?: string | null;
}

export interface AgentEvidenceMatrix {
    policy_id?: string | null;
    policy_title?: string | null;
    summary: {
        total?: number;
        covered?: number;
        missing?: number;
        form_flow?: number;
        risk?: number;
    };
    items: AgentEvidenceItem[];
}

export interface AgentMaterialGapItem {
    id: string;
    category: 'qualification' | 'required' | 'field_evidence' | 'conditional' | string;
    category_label: string;
    priority?: number;
    source?: string | null;
    source_label?: string | null;
    requirement: string;
    status?: string | null;
    status_label?: string | null;
    reason?: string | null;
    suggested_material?: string | null;
    action?: string | null;
    field_label?: string | null;
    target_id?: string | null;
    matched_material_id?: string | null;
    matched_material_name?: string | null;
}

export interface AgentMaterialGapSection {
    category: string;
    label: string;
    description?: string | null;
    priority?: number;
    count: number;
    items: AgentMaterialGapItem[];
}

export interface AgentMaterialGapMatrix {
    policy_id?: string | null;
    policy_title?: string | null;
    summary: {
        total?: number;
        qualification?: number;
        required?: number;
        field_evidence?: number;
        conditional?: number;
        high_priority?: number;
    };
    sections: AgentMaterialGapSection[];
    items: AgentMaterialGapItem[];
}

export interface AgentFieldEvidenceItem {
    id: string;
    target_id?: string | null;
    field_label: string;
    status: 'located' | 'missing' | 'needs_confirm' | 'image' | string;
    status_label: string;
    value?: string | null;
    source_type?: string | null;
    source_name?: string | null;
    source_material_id?: string | null;
    source_material_name?: string | null;
    source_material_file_name?: string | null;
    source_material_status?: string | null;
    source_material_status_label?: string | null;
    source_evidence_terms?: string[] | null;
    material_category?: string | null;
    material_category_label?: string | null;
    missing_reason?: string | null;
    priority?: number | null;
    material_state?: string | null;
    suggested_upload?: boolean | null;
    evidence?: string | null;
    confidence?: number | null;
    suggested_material?: string | null;
    action?: string | null;
    feedback_status?: string | null;
    feedback_note?: string | null;
    feedback_created_at?: string | null;
}

export interface AgentFieldEvidenceMatrix {
    application_id?: string | null;
    policy_id?: string | null;
    policy_title?: string | null;
    template_title?: string | null;
    message?: string | null;
    feedback_count?: number | null;
    summary: {
        total?: number;
        located?: number;
        missing?: number;
        needs_confirm?: number;
        image?: number;
        uploaded_candidates?: number;
    };
    items: AgentFieldEvidenceItem[];
}

export interface AgentAnalysisBlock {
    title: string;
    items: string[];
}

export interface AgentGapItem {
    dimension: string;
    required?: string;
    current?: string;
    gap_desc: string;
    suggestion: string;
}

export interface AgentRecommendation {
    policy_id: string;
    title: string;
    agency?: string | null;
    region?: string | null;
    policy_type?: string | null;
    support_domain?: string | null;
    score?: number | null;
    status: string;
    estimated_amount?: number | null;
    estimated_amount_text?: string | null;
    reasons: string[];
    gap_items?: AgentGapItem[];
    missing_materials: string[];
    required_materials: string[];
    conditions?: string[];
    next_actions: string[];
    calculated_at?: string | null;
    knowledge_graph?: {
        node_id?: string | null;
        relations: string[];
        edges?: Array<{
            relation: string;
            source: string;
            target: string;
        }>;
    };
}

export interface AgentNextStep {
    label: string;
    path: string;
    type: string;
    policy_id?: string;
}

export interface AgentGapAnalysisBlocker {
    type: string;
    severity: string;
    dimension?: string | null;
    current_value?: string | null;
    required_value?: string | null;
    gap_desc: string;
    suggestion?: string | null;
}

export interface AgentGapAnalysis {
    entity_id: string;
    enterprise_name?: string | null;
    policy: {
        policy_id: string;
        title: string;
        match_score?: number | null;
        match_status?: string | null;
        policy_type?: string | null;
        support_domain?: string | null;
        region?: string | null;
    };
    status: string;
    summary: {
        match_score?: number | null;
        match_status?: string | null;
        blocker_count?: number;
        high_blocker_count?: number;
        material_count?: number;
        ready_item_count?: number;
    };
    blockers: AgentGapAnalysisBlocker[];
    ready_items: string[];
    policy_requirements: {
        materials?: string[];
        prerequisites?: string[];
        conditions?: string[];
    };
    evidence: string[];
    next_actions: string[];
}

export interface AgentGrowthPolicy {
    policy_id: string;
    title: string;
    policy_type?: string | null;
    support_domain?: string | null;
    region?: string | null;
    match_score?: number | null;
    match_status?: string | null;
    blocker_count?: number;
    high_blocker_count?: number;
    actions?: string[];
}

export interface AgentGrowthStage {
    stage: string;
    title: string;
    description?: string;
    actions: string[];
    policies: AgentGrowthPolicy[];
}

export interface AgentGrowthPath {
    entity_id: string;
    current_certifications: string[];
    recommended_path: AgentGrowthStage[];
    quick_wins: AgentGrowthPolicy[];
    summary: {
        policy_count?: number;
        material_count?: number;
        stage_count?: number;
    };
}

export interface AgentResponse {
    type: string;
    llm_enabled: boolean;
    model?: string | null;
    intent: AgentIntent;
    content: string;
    final_answer_fallback?: boolean;
    profile: AgentProfileSummary;
    recommendations: AgentRecommendation[];
    gap_analysis?: AgentGapAnalysis | null;
    growth_path?: AgentGrowthPath | null;
    analysis_blocks: AgentAnalysisBlock[];
    next_steps: AgentNextStep[];
    tools_used: string[];
    tool_steps: AgentToolStep[];
    agent_trace: AgentTraceStep[];
    application_context?: Record<string, unknown> | null;
    agent_execution_chain?: AgentExecutionStep[];
    evidence_matrix?: AgentEvidenceMatrix | null;
    field_evidence_matrix?: AgentFieldEvidenceMatrix | null;
    material_gap_matrix?: AgentMaterialGapMatrix | null;
    generated_at: string;
}

export interface AgentMessageResult {
    session_id: string;
    response: AgentResponse;
}

export interface AgentSessionSummary {
    id: string;
    title: string;
    context?: Record<string, unknown> | null;
    created_at?: string;
    updated_at?: string;
}

export interface AgentStoredMessage {
    id: string;
    role: 'user' | 'assistant' | string;
    content: string;
    metadata?: AgentResponse | Record<string, unknown> | null;
    created_at?: string;
}

export interface AgentSessionDetail {
    session: AgentSessionSummary;
    messages: AgentStoredMessage[];
}

interface ApiResponse<T> {
    success: boolean;
    data: T;
    message: string;
}

interface EnterpriseApi {
    id: string;
}

export interface MatchRunResult {
    created: number;
    updated: number;
    total: number;
}

export interface ApplicationDraftResult {
    id: string;
    policy_id: string;
    status: string;
    policy_title?: string | null;
    material_package?: unknown;
}

export const AgentService = {
    async listSessions(): Promise<AgentSessionSummary[]> {
        const response = await apiClient.get<ApiResponse<AgentSessionSummary[]>>('/api/v1/chat/sessions');
        return response.data?.data || [];
    },

    async getSession(sessionId: string): Promise<AgentSessionDetail> {
        const response = await apiClient.get<ApiResponse<AgentSessionDetail>>(`/api/v1/chat/sessions/${sessionId}`);
        if (!response.data?.data) {
            throw new Error(response.data?.message || '会话记录为空');
        }
        return response.data.data;
    },

    async sendMessage(payload: {
        message: string;
        session_id?: string | null;
        context?: Record<string, unknown>;
    }): Promise<AgentMessageResult> {
        const response = await apiClient.post<ApiResponse<AgentMessageResult>>('/api/v1/chat/message', payload);
        if (!response.data?.data) {
            throw new Error(response.data?.message || '智能体响应为空');
        }
        return response.data.data;
    },

    async runMatching(): Promise<MatchRunResult> {
        const enterpriseRes = await apiClient.get<ApiResponse<EnterpriseApi>>('/api/v1/enterprises/mine');
        const enterpriseId = enterpriseRes.data.data?.id;
        if (!enterpriseId) {
            throw new Error('未找到当前企业画像，请先完善企业资料');
        }

        const response = await apiClient.post<ApiResponse<MatchRunResult>>('/api/v1/matching/calculate', {
            entity_type: 'enterprise',
            entity_id: enterpriseId,
        });
        if (!response.data?.data) {
            throw new Error(response.data?.message || '匹配计算失败');
        }
        return response.data.data;
    },

    async createApplicationDraft(policyId: string): Promise<ApplicationDraftResult> {
        const enterpriseRes = await apiClient.get<ApiResponse<EnterpriseApi>>('/api/v1/enterprises/mine');
        const enterpriseId = enterpriseRes.data.data?.id;
        if (!enterpriseId) {
            throw new Error('未找到当前企业画像，请先完善企业资料');
        }

        const existingRes = await apiClient.get<ApiResponse<ApplicationDraftResult[]>>('/api/v1/applications');
        const existing = (existingRes.data.data || []).find((item) => item.policy_id === policyId);
        if (existing) {
            return existing;
        }

        const response = await apiClient.post<ApiResponse<ApplicationDraftResult>>('/api/v1/applications', {
            entity_id: enterpriseId,
            entity_type: 'enterprise',
            policy_id: policyId,
        });
        if (!response.data?.data) {
            throw new Error(response.data?.message || '申报草稿创建失败');
        }
        return response.data.data;
    },

    async generateApplicationMaterial(policyId: string): Promise<ApplicationDraftResult> {
        const enterpriseRes = await apiClient.get<ApiResponse<EnterpriseApi>>('/api/v1/enterprises/mine');
        const enterpriseId = enterpriseRes.data.data?.id;
        if (!enterpriseId) {
            throw new Error('未找到当前企业画像，请先完善企业资料');
        }

        const response = await apiClient.post<ApiResponse<ApplicationDraftResult>>(
            '/api/v1/applications/generate-material',
            {
                policy_id: policyId,
                entity_id: enterpriseId,
                entity_type: 'enterprise',
            },
            { timeout: 240000 },
        );
        if (!response.data?.data) {
            throw new Error(response.data?.message || '材料清单生成失败');
        }
        return response.data.data;
    },
};
