import { Coins, Landmark, Lightbulb, Building2 } from 'lucide-react';
import { apiClient } from './apiClient';
import type {
    PolicyDetail,
    MatchPolicy,
    ProcessStep,
    PolicySupport,
    MaterialTemplateItem,
    BlockerDetail,
    RagMatchResult,
} from '../types/policy';

interface ApiResponse<T> {
    success: boolean;
    data: T;
    message: string;
}

interface PaginatedData<T> {
    total: number;
    page: number;
    page_size: number;
    items: T[];
}

interface PolicyListItemApi {
    id: string;
    title: string;
    issuing_authority: string | null;
    level: string | null;
    policy_type: string | null;
    support_domain: string | null;
    applicable_target: string | null;
    department_category: string | null;
    source_type: string;
    status: string;
    is_opc_policy: boolean;
    is_favorited: boolean;
    region: string | null;
    support_details: Record<string, unknown> | null;
    publish_date: string | null;
    expiry_date: string | null;
    apply_start_date: string | null;
    apply_end_date: string | null;
    semantic_score?: number | null;
}

interface SemanticSearchParams {
    query: string;
    level?: string;
    policy_type?: string;
    support_domain?: string;
    applicable_target?: string;
    department_category?: string;
    source_type?: string;
    status?: string;
    is_opc_policy?: boolean;
    region?: string;
    page?: number;
    page_size?: number;
}

interface PolicyDetailApi extends PolicyListItemApi {
    policy_number: string | null;
    classification: Record<string, unknown> | null;
    application_info: Record<string, unknown> | null;
    conditions: Record<string, unknown> | null;
    prerequisites: Record<string, unknown> | null;
    materials_required: Record<string, unknown> | null;
    review_status: string;
    original_text: string | null;
    interpretation: string | null;
    effective_date: string | null;
    expiry_date: string | null;
    apply_start_date: string | null;
    official_url: string | null;
    apply_url: string | null;
    created_at: string;
    updated_at: string;
}

interface EnterpriseApi {
    id: string;
}

interface MatchResultApi {
    policy_id: string;
    match_score: number;
    match_status: string;
    estimated_amount?: number | null;
    gap_list?: {
        summary?: string;
        reasons?: string[];
        evidence_reviews?: Array<{
            policy_id?: string;
            condition_index?: number;
            requirement_text?: string;
            material_id?: string;
            material_name?: string;
            status?: string;
            confidence?: number;
            evidence?: string[];
            missing?: string[];
            reason?: string;
        }>;
        gaps?: Array<{
            dimension?: string;
            current_value?: string;
            required_value?: string;
            gap_desc?: string;
            suggestion?: string;
        }>;
    } | null;
}

interface RagPolicyItemApi {
    policy_id?: string;
    policyId?: string;
    title?: string;
    agency?: string;
    policy_type?: string;
    policyType?: string;
    region?: string;
    match_score?: number | string;
    matchScore?: number | string;
    match_reason?: string;
    matchReason?: string;
    key_evidence?: string[];
    keyEvidence?: string[];
    gaps?: string[];
    suggested_actions?: string[];
    suggestedActions?: string[];
    estimated_amount?: string;
    estimatedAmount?: string;
}

interface RagMatchResultApi {
    policies?: RagPolicyItemApi[];
    summary?: string;
}

const pickSupportIcon = (title: string) => {
    if (title.includes('补贴') || title.includes('资金')) return Coins;
    if (title.includes('认定') || title.includes('资质')) return Landmark;
    if (title.includes('入驻') || title.includes('场地')) return Building2;
    return Lightbulb;
};

const fmtDate = (v?: string | null): string => {
    if (!v) return '-';
    const d = new Date(v);
    if (Number.isNaN(d.getTime())) return v;
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

const parseDateOnly = (value?: string | null): Date | null => {
    if (!value) return null;
    const [datePart] = String(value).split('T');
    const parts = datePart.split('-').map(Number);
    if (parts.length !== 3 || parts.some((part) => Number.isNaN(part))) return null;
    const [year, month, day] = parts;
    const date = new Date(year, month - 1, day);
    return Number.isNaN(date.getTime()) ? null : date;
};

const todayDateOnly = (): Date => {
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    return today;
};

const derivePolicyStatus = (
    row: Pick<PolicyListItemApi, 'status' | 'apply_start_date' | 'apply_end_date' | 'expiry_date'>,
): MatchPolicy['policyStatus'] => {
    const today = todayDateOnly();
    const startDate = parseDateOnly(row.apply_start_date);
    const endDate = parseDateOnly(row.apply_end_date || row.expiry_date);

    if (row.status === 'expired') return '已失效';
    if (row.status === 'closed' || (endDate && endDate < today)) return '已截止';
    if (startDate && startDate > today) return '即将开始';
    return '开放申报';
};

const derivePolicyDetailStatus = (
    row: Pick<PolicyDetailApi, 'status' | 'apply_start_date' | 'apply_end_date' | 'expiry_date'>,
): PolicyDetail['status'] => {
    const today = todayDateOnly();
    const startDate = parseDateOnly(row.apply_start_date);
    const endDate = parseDateOnly(row.apply_end_date || row.expiry_date);
    const weekLater = new Date(today);
    weekLater.setDate(today.getDate() + 7);

    if (row.status === 'expired' || row.status === 'closed' || (endDate && endDate < today)) return 'closed';
    if (startDate && startDate > today) return 'upcoming';
    if (endDate && endDate <= weekLater) return 'expiring';
    return 'active';
};

const mapProcess = (applicationInfo: Record<string, unknown> | null): ProcessStep[] => {
    const rows = (applicationInfo?.process as unknown[]) || [];
    return rows.map((r, idx) => {
        const item = (r || {}) as Record<string, unknown>;
        return {
            step: Number(item.step || idx + 1),
            title: String(item.title || `步骤${idx + 1}`),
            date: String(item.date || '-'),
            status: (item.status as ProcessStep['status']) || 'pending',
        };
    });
};

const mapSupports = (supportDetails: Record<string, unknown> | null): PolicySupport[] => {
    const rows = (supportDetails?.supports as unknown[]) || [];
    return rows.map((r) => {
        const item = (r || {}) as Record<string, unknown>;
        const title = String(item.title || '支持项');
        return {
            icon: pickSupportIcon(title),
            title,
            desc: String(item.desc || ''),
        };
    });
};

const mapMaterialTemplates = (materialsRequired: Record<string, unknown> | null): MaterialTemplateItem[] => {
    const rows = (materialsRequired?.templates as unknown[]) || [];
    return rows.map((r, idx) => {
        const item = (r || {}) as Record<string, unknown>;
        return {
            id: String(item.id || `m-${idx + 1}`),
            name: String(item.name || `材料${idx + 1}`),
            status: (item.status as MaterialTemplateItem['status']) || 'pending',
            sourceOrHint: String(item.sourceOrHint || ''),
        };
    });
};

const mapBlockerDetails = (prerequisites: Record<string, unknown> | null): BlockerDetail[] => {
    const rows = (prerequisites?.blocker_details as unknown[]) || [];
    return rows.map((r, idx) => {
        const item = (r || {}) as Record<string, unknown>;
        return {
            id: String(item.id || `b-${idx + 1}`),
            title: String(item.title || `卡点${idx + 1}`),
            requirement: String(item.requirement || ''),
            currentStatus: String(item.currentStatus || ''),
            gap: String(item.gap || ''),
            suggestions: Array.isArray(item.suggestions) ? item.suggestions.map(String) : [],
            estimatedCost: String(item.estimatedCost || ''),
            estimatedTimeline: String(item.estimatedTimeline || ''),
        };
    });
};

const toConditionArray = (
    preferred: unknown,
    fallback: unknown,
    kind: 'required' | 'bonus' | 'exclusion',
): PolicyDetail['conditions']['required'] => {
    const rows = Array.isArray(preferred) ? preferred : Array.isArray(fallback) ? fallback : [];
    return rows
        .map((raw, idx) => {
            if (typeof raw === 'string') {
                return {
                    text: raw,
                    met: kind === 'exclusion',
                    passed: kind === 'exclusion',
                    gap: kind === 'required' ? '待上传材料佐证' : null,
                    score: kind === 'bonus' ? '加分项' : undefined,
                };
            }

            const item = (raw || {}) as Record<string, unknown>;
            const text = String(
                item.text
                || item.name
                || item.requirement
                || item.description
                || item.source_text
                || item.gap_desc
                || `条件${idx + 1}`,
            );
            return {
                text,
                met: typeof item.met === 'boolean'
                    ? item.met
                    : typeof item.passed === 'boolean'
                        ? item.passed
                        : kind === 'exclusion',
                passed: typeof item.passed === 'boolean' ? item.passed : kind === 'exclusion',
                gap: item.gap === null || item.gap === undefined ? (kind === 'required' ? '待上传材料佐证' : null) : String(item.gap),
                score: item.score ? String(item.score) : kind === 'bonus' ? '加分项' : undefined,
            };
        })
        .filter((item) => item.text.trim().length > 0);
};

const mapMatchStatusText = (status?: string): string => {
    if (status === 'matched') return '推荐申报';
    if (status === 'gap') return '存在缺口';
    if (status === 'not_matched') return '暂不推荐';
    return '匹配中';
};

const mapPolicyList = (row: PolicyListItemApi, match?: MatchResultApi): MatchPolicy => {
    const supportDetails = row.support_details || {};
    const gapItems = match?.gap_list?.gaps || [];
    const blockers = gapItems.length
        ? gapItems.map((item, idx) => ({
            id: `${match?.policy_id || row.id}-${idx}`,
            type: match?.match_status === 'not_matched' ? 'critical' : 'warning',
            message: item.gap_desc || item.required_value || item.dimension || '存在待补充材料',
            gap: item.suggestion,
        })) as MatchPolicy['blockers']
        : (((supportDetails.blockers as unknown[]) || []) as MatchPolicy['blockers']);
    const estimatedAmount = typeof match?.estimated_amount === 'number' && match.estimated_amount > 0
        ? `${match.estimated_amount} 万`
        : String((supportDetails.amount as string) || '以政策原文为准');
    const matchScore = typeof match?.match_score === 'number'
        ? Math.round(match.match_score)
        : Number((supportDetails.match_score as number) || 0);
    return {
        id: row.id,
        title: row.title,
        agency: row.issuing_authority || '-',
        policyLevel: (row.level as MatchPolicy['policyLevel']) || undefined,
        supportType: (row.policy_type as MatchPolicy['supportType']) || undefined,
        supportDomain: (row.support_domain as MatchPolicy['supportDomain']) || undefined,
        applicableTarget: (row.applicable_target as MatchPolicy['applicableTarget']) || undefined,
        departmentCategory: (row.department_category as MatchPolicy['departmentCategory']) || undefined,
        policyStatus: derivePolicyStatus(row),
        policySource: (row.source_type === 'park' ? '园区发布' : '政府发布') as MatchPolicy['policySource'],
        region: (row.region as MatchPolicy['region']) || '其他',
        isOpcPolicy: row.is_opc_policy,
        isFavorited: row.is_favorited,
        tags: (((supportDetails.tags as unknown[]) || []) as string[]).length
            ? ((supportDetails.tags as unknown[]) || []).map(String)
            : [row.policy_type || '政策'],
        amount: estimatedAmount,
        matchScore,
        matchText: mapMatchStatusText(match?.match_status),
        statusColor: '#3182ce',
        matchReason: String(match?.gap_list?.summary || (supportDetails.match_reason as string) || ''),
        blockers,
        isOpcExclusive: row.is_opc_policy,
        semanticScore: typeof row.semantic_score === 'number' ? row.semantic_score : undefined,
    };
};

const mapMatchBlockers = (match?: MatchResultApi): PolicyDetail['blockers'] => {
    const gapItems = match?.gap_list?.gaps || [];
    return gapItems.map((item, idx) => ({
        id: `${match?.policy_id || 'policy'}-${idx}`,
        type: match?.match_status === 'not_matched' ? 'critical' : 'warning',
        text: item.gap_desc || item.required_value || item.dimension || '存在待补充材料',
        message: item.gap_desc || item.required_value || item.dimension || '存在待补充材料',
        gap: item.suggestion,
    })) as PolicyDetail['blockers'];
};

const mapMatchBlockerDetails = (match?: MatchResultApi): BlockerDetail[] => {
    const gapItems = match?.gap_list?.gaps || [];
    return gapItems.map((item, idx) => ({
        id: `${match?.policy_id || 'policy'}-gap-${idx}`,
        title: item.dimension || `卡点${idx + 1}`,
        requirement: item.required_value || '以政策条件为准',
        currentStatus: item.current_value || '未在当前企业画像或已上传素材中识别到',
        gap: item.gap_desc || item.required_value || '存在待补充条件',
        suggestions: item.suggestion ? [item.suggestion] : ['补充对应证明材料后重新计算匹配度'],
        estimatedCost: '待评估',
        estimatedTimeline: '待评估',
    }));
};

const applyEvidenceReviews = (
    conditions: PolicyDetail['conditions']['required'],
    match?: MatchResultApi,
): PolicyDetail['conditions']['required'] => {
    const reviews = match?.gap_list?.evidence_reviews || [];
    if (!reviews.length) return conditions;
    return conditions.map((condition, idx) => {
        const review = reviews.find((item) => item.condition_index === idx)
            || reviews.find((item) => item.requirement_text && item.requirement_text === condition.text);
        if (!review) return condition;
        const passed = review.status === 'passed';
        const missing = Array.isArray(review.missing) ? review.missing.filter(Boolean).join('；') : '';
        return {
            ...condition,
            met: passed,
            passed,
            gap: passed
                ? `已上传材料核验通过${review.material_name ? `：${review.material_name}` : ''}`
                : `核验未通过${missing ? `：${missing}` : review.reason ? `：${review.reason}` : ''}`,
            evidenceReview: review,
        };
    });
};

const mapPolicyDetail = (row: PolicyDetailApi, match?: MatchResultApi): PolicyDetail => {
    const supportDetails = row.support_details || {};
    const conditions = row.conditions || {};
    const prerequisites = row.prerequisites || {};
    const materialTemplates = mapMaterialTemplates(row.materials_required || null);
    const matchedBlockers = mapMatchBlockers(match);
    const matchedBlockerDetails = mapMatchBlockerDetails(match);
    const blockerDetails = matchedBlockerDetails.length ? matchedBlockerDetails : mapBlockerDetails(prerequisites);
    const matchScore = typeof match?.match_score === 'number'
        ? Math.round(match.match_score)
        : Number((supportDetails.match_score as number) || 0);
    const requiredConditions = applyEvidenceReviews(
        toConditionArray(conditions.required, conditions.hard_requirements, 'required'),
        match,
    );
    return {
        id: row.id,
        title: row.title,
        department: row.issuing_authority || '-',
        publishDate: fmtDate(row.publish_date),
        validUntil: fmtDate(row.expiry_date || row.apply_end_date),
        status: derivePolicyDetailStatus(row),
        matchScore,
        interpretation: row.interpretation || '',
        blockers: matchedBlockers.length
            ? matchedBlockers
            : ((((prerequisites.blockers as unknown[]) || []) as PolicyDetail['blockers']) || []),
        conditions: {
            required: requiredConditions,
            bonus: toConditionArray(conditions.bonus, conditions.soft_preferences, 'bonus'),
            exclusion: toConditionArray(conditions.exclusion, conditions.negative_conditions, 'exclusion'),
        },
        supports: mapSupports(supportDetails),
        process: mapProcess(row.application_info || null),
        materialTemplates,
        blockerDetails,
    };
};

const getCurrentEnterpriseMatch = async (policyId: string): Promise<MatchResultApi | undefined> => {
    const enterpriseRes = await apiClient.get<ApiResponse<EnterpriseApi>>('/api/v1/enterprises/mine');
    const enterpriseId = enterpriseRes.data.data?.id;
    if (!enterpriseId) return undefined;

    const fetchMatch = async () => {
        const matchRes = await apiClient.get<ApiResponse<MatchResultApi[]>>(`/api/v1/matching/result/${enterpriseId}`);
        return (matchRes.data.data || []).find((row) => row.policy_id === policyId);
    };

    const existing = await fetchMatch();
    try {
        await apiClient.post('/api/v1/matching/calculate', {
            entity_type: 'enterprise',
            entity_id: enterpriseId,
            policy_ids: [policyId],
            use_llm_judge: false,
        }, { timeout: 5000 });
        return (await fetchMatch()) || existing;
    } catch (error) {
        console.error('Failed to refresh policy detail matching:', error);
        return existing;
    }
};

export const PolicyService = {
    getMatchedPolicies: async (onUpdated?: (data: MatchPolicy[]) => void): Promise<MatchPolicy[]> => {
        const policiesRes = await apiClient.get<ApiResponse<PaginatedData<PolicyListItemApi>>>('/api/v1/policies', {
            params: { page: 1, page_size: 100 },
        });
        const policies = policiesRes.data.data?.items || [];

        // Try to get enterprise and calculate matches. This runs inline but
        // catches every error so the page always renders at least the bare
        // policy list.
        let enterpriseId: string | null = null;
        try {
            const enterpriseRes = await apiClient.get<ApiResponse<EnterpriseApi>>('/api/v1/enterprises/mine');
            enterpriseId = enterpriseRes.data.data?.id || null;
        } catch (e) {
            console.warn('无法获取企业画像，匹配计算跳过:', e);
        }

        if (enterpriseId) {
            // Fetch any previously-cached match results while we wait for
            // re-calculation.
            let matchMap = new Map<string, MatchResultApi>();
            try {
                const matchRes = await apiClient.get<ApiResponse<MatchResultApi[]>>(`/api/v1/matching/result/${enterpriseId}`);
                for (const row of matchRes.data.data || []) {
                    matchMap.set(row.policy_id, row);
                }
            } catch (_) { /* no cached results yet */ }

            const initialData = policies
                .map((row) => mapPolicyList(row, matchMap.get(row.id)))
                .sort((a, b) => b.matchScore - a.matchScore);

            // Trigger re-calculation in background; update UI when done.
            (async () => {
                try {
                    await apiClient.post('/api/v1/matching/calculate', {
                        entity_type: 'enterprise',
                        entity_id: enterpriseId,
                        policy_ids: policies.map((row) => row.id),
                        use_llm_judge: false,
                    }, { timeout: 60000 });

                    const matchRes = await apiClient.get<ApiResponse<MatchResultApi[]>>(`/api/v1/matching/result/${enterpriseId}`);
                    matchMap = new Map((matchRes.data.data || []).map((row) => [row.policy_id, row]));
                    const updated = policies
                        .map((row) => mapPolicyList(row, matchMap.get(row.id)))
                        .sort((a, b) => b.matchScore - a.matchScore);
                    onUpdated?.(updated);
                } catch (error) {
                    console.warn('Background match calculation failed:', error);
                }
            })();

            return initialData;
        }

        return policies.map((row) => mapPolicyList(row));
    },

    getPolicyDetail: async (id: string): Promise<PolicyDetail> => {
        const response = await apiClient.get<ApiResponse<PolicyDetailApi>>(`/api/v1/policies/${id}`);
        try {
            const match = await getCurrentEnterpriseMatch(id);
            return mapPolicyDetail(response.data.data, match);
        } catch (error) {
            console.error('Failed to load policy detail matching:', error);
            return mapPolicyDetail(response.data.data);
        }
    },

    semanticSearchPolicies: async (params: SemanticSearchParams): Promise<MatchPolicy[]> => {
        const response = await apiClient.get<ApiResponse<PaginatedData<PolicyListItemApi>>>('/api/v1/policies/semantic-search', {
            params: {
                query: params.query,
                level: params.level,
                policy_type: params.policy_type,
                support_domain: params.support_domain,
                applicable_target: params.applicable_target,
                department_category: params.department_category,
                source_type: params.source_type,
                status: params.status,
                is_opc_policy: params.is_opc_policy,
                region: params.region,
                page: params.page ?? 1,
                page_size: params.page_size ?? 100,
            },
        });
        return (response.data.data?.items || []).map((row) => mapPolicyList(row));
    },

    ragMatchPolicies: async (description: string, topK: number = 5): Promise<RagMatchResult> => {
        const response = await apiClient.post<ApiResponse<RagMatchResultApi>>('/api/v1/matching/rag-match', {
            description,
            entity_type: 'enterprise',
            top_k: topK,
        }, { timeout: 180000 });
        const data = response.data.data || {};
        return {
            summary: data.summary || '',
            policies: (data.policies || []).map((row) => ({
                policyId: String(row.policyId ?? row.policy_id ?? ''),
                title: String(row.title ?? ''),
                agency: String(row.agency ?? ''),
                policyType: String(row.policyType ?? row.policy_type ?? ''),
                region: String(row.region ?? ''),
                matchScore: Number(row.matchScore ?? row.match_score ?? 0),
                matchReason: String(row.matchReason ?? row.match_reason ?? ''),
                keyEvidence: Array.isArray(row.keyEvidence) ? row.keyEvidence : Array.isArray(row.key_evidence) ? row.key_evidence : [],
                gaps: Array.isArray(row.gaps) ? row.gaps : [],
                suggestedActions: Array.isArray(row.suggestedActions) ? row.suggestedActions : Array.isArray(row.suggested_actions) ? row.suggested_actions : [],
                estimatedAmount: String(row.estimatedAmount ?? row.estimated_amount ?? ''),
            })),
        };
    },

    toggleFavorite: async (policyId: string, isFavorited: boolean): Promise<boolean> => {
        if (isFavorited) {
            await apiClient.delete(`/api/v1/policies/${policyId}/favorite`);
            return false;
        }
        await apiClient.post(`/api/v1/policies/${policyId}/favorite`);
        return true;
    },
};
