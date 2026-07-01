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
            reviewer?: string;
            source?: string;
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

const cleanProcessText = (value: unknown): string => {
    const text = value === null || value === undefined ? '' : String(value);
    const cleaned = text.replace(/\s+/g, ' ').trim();
    if (!cleaned) return '';

    const compact = cleaned.replace(/\s/g, '');
    const questionCount = (compact.match(/\?/g) || []).length;
    const cjkCount = (compact.match(/[\u4e00-\u9fa5]/g) || []).length;
    if (compact.length > 0 && questionCount / compact.length > 0.35 && cjkCount < 2) return '';

    return cleaned;
};

const asArray = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);

const includesAny = (text: string, keywords: string[]): boolean => (
    keywords.some((keyword) => text.includes(keyword))
);

const truncateText = (text: string, maxLength = 180): string => (
    text.length > maxLength ? `${text.slice(0, maxLength)}...` : text
);

const findProcessSource = (text: string, keywords: string[]): string | undefined => {
    const parts = text
        .split(/[\n。；;]+/)
        .map((part) => cleanProcessText(part))
        .filter(Boolean);
    const hit = parts.find((part) => includesAny(part, keywords));
    return hit ? truncateText(hit) : undefined;
};

const extractProcessSection = (originalText?: string | null): string => {
    const text = cleanProcessText(originalText);
    if (!text) return '';

    const sectionMatch = text.match(/二[、.．]\s*组织实施([\s\S]*?)(?:三[、.．]\s*工作要求|四[、.．]|$)/);
    if (sectionMatch?.[0]) return cleanProcessText(sectionMatch[0]);

    const fallbackMatch = text.match(/(?:申报流程|申报方式|组织实施)([\s\S]{0,1200})/);
    return cleanProcessText(fallbackMatch?.[0] || '');
};

const buildFallbackProcess = (
    applicationInfo: Record<string, unknown> | null,
    originalText?: string | null,
    applyUrl?: string | null,
): ProcessStep[] => {
    const applyEntry = cleanProcessText(applicationInfo?.['申报入口'] || applicationInfo?.apply_url || applyUrl);
    const processText = [
        applicationInfo?.['申报方式'],
        applicationInfo?.official_page_evidence,
        extractProcessSection(originalText),
    ]
        .map((item) => cleanProcessText(item))
        .filter(Boolean)
        .join('\n');

    if (!processText && !applyEntry) return [];

    const steps: ProcessStep[] = [];
    const addStep = (title: string, description: string, keywords: string[]) => {
        if (steps.some((step) => step.title === title)) return;
        steps.push({
            step: steps.length + 1,
            title,
            date: '-',
            status: 'pending',
            description,
            sourceType: 'official_text',
            sourceText: findProcessSource(processText, keywords),
        });
    };

    if (applyEntry || includesAny(processText, ['登录', '申报入口', '服务云', '平台', '在线填报', '网上填报'])) {
        const platformName = includesAny(`${processText} ${applyEntry}`, ['企业服务云', 'ssme.sh.gov.cn'])
            ? '上海市企业服务云'
            : '申报平台';
        addStep(
            `登录${platformName}`,
            `进入${platformName}，按通知要求发起线上申报。${applyEntry ? ` 入口：${applyEntry}` : ''}`,
            ['登录', '申报入口', '服务云', '平台', '在线填报', '网上填报'],
        );
    }

    if (includesAny(processText, ['在线填报', '网上填报', '填报'])) {
        addStep(
            '在线填报申报信息',
            '按系统要求填写申报信息。',
            ['在线填报', '网上填报', '填报'],
        );
    }

    if (includesAny(processText, ['上传电子材料', '上传材料', '电子材料'])) {
        addStep(
            '上传电子材料',
            '按要求上传申报佐证材料。',
            ['上传电子材料', '上传材料', '电子材料'],
        );
    }

    if (includesAny(processText, ['打印', '申请表', '报送', '纸质材料'])) {
        addStep(
            '打印申请表并报送',
            '完成网上填报后，打印系统生成的申请表，并按要求报送。',
            ['打印', '申请表', '报送', '纸质材料'],
        );
    }

    if (includesAny(processText, ['审核', '实地抽查', '推荐'])) {
        addStep(
            '主管部门审核推荐',
            '主管部门审核申报信息和佐证材料，符合要求后推荐至上级主管部门。',
            ['审核', '实地抽查', '推荐'],
        );
    }

    return steps;
};

const mapProcess = (
    applicationInfo: Record<string, unknown> | null,
    originalText?: string | null,
    applyUrl?: string | null,
): ProcessStep[] => {
    const rows = (
        asArray(applicationInfo?.process_steps).length
            ? asArray(applicationInfo?.process_steps)
            : asArray(applicationInfo?.process)
        || []
    );
    const steps = rows.map((r, idx) => {
        const item = (r || {}) as Record<string, unknown>;
        const title = cleanProcessText(item.title);
        const description = cleanProcessText(item.description);
        const date = cleanProcessText(item.date);
        const sourceText = cleanProcessText(item.source_text);
        return {
            step: Number(item.step || idx + 1),
            title: title || `步骤${idx + 1}`,
            date: date || '-',
            status: (item.status as ProcessStep['status']) || 'pending',
            description: description || undefined,
            sourceType: item.source_type ? String(item.source_type) : undefined,
            sourceText: sourceText || undefined,
        };
    }).filter((step) => step.description || step.sourceText || !step.title.startsWith('步骤'));

    return steps.length ? steps : buildFallbackProcess(applicationInfo, originalText, applyUrl);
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

const SOURCE_TYPE_LABELS: Record<string, string> = {
    official_attachment: '官方附件',
    official_text: '官网原文',
    official_explicit: '官方明示',
    llm_extracted: '模型抽取',
    ai_suggested: 'AI 建议',
};

const toMaterialItem = (
    raw: unknown,
    idx: number,
    category: MaterialTemplateItem['category'],
    defaultRequired: boolean,
): MaterialTemplateItem | null => {
    const item = (raw || {}) as Record<string, unknown>;
    const isString = typeof raw === 'string';
    const name = String(
        isString
            ? raw
            : item.name
            || item.title
            || item.requirement
            || item.description
            || item.source_text
            || '',
    ).trim();
    if (!name) return null;

    const sourceType = String(
        item.source_type
        || (category === 'ai_supplementary' ? 'ai_suggested' : 'official_text'),
    );
    const sourceText = item.source_text || item.source_quote || item.evidence || item.quote;
    const sourceFile = item.source_file || item.attachment_title || item.attachment || item.file_name;
    const sourceLabel = SOURCE_TYPE_LABELS[sourceType] || sourceType;
    const sourceOrHint = String(
        item.sourceOrHint
        || item.source_hint
        || (sourceText ? `${sourceLabel}：${sourceText}` : sourceFile ? `${sourceLabel}：${sourceFile}` : sourceLabel),
    );
    const uploadedMaterialIds = Array.isArray(item.uploaded_material_ids)
        ? item.uploaded_material_ids.map((value) => String(value)).filter(Boolean)
        : undefined;
    const uploadedFileNames = Array.isArray(item.uploaded_file_names)
        ? item.uploaded_file_names.map((value) => String(value)).filter(Boolean)
        : undefined;

    return {
        id: String(item.id || `${category || 'material'}-${idx + 1}`),
        name,
        status: (item.status as MaterialTemplateItem['status']) || 'pending',
        sourceOrHint,
        required: typeof item.required === 'boolean' ? item.required : defaultRequired,
        category,
        sourceType,
        sourceText: sourceText ? String(sourceText) : undefined,
        sourceFile: sourceFile ? String(sourceFile) : undefined,
        description: item.description ? String(item.description) : undefined,
        uploadedMaterialId: item.uploaded_material_id ? String(item.uploaded_material_id) : undefined,
        uploadedFileName: item.uploaded_file_name ? String(item.uploaded_file_name) : undefined,
        uploadedMaterialIds,
        uploadedFileNames,
        uploadedFileCount: typeof item.uploaded_file_count === 'number' ? item.uploaded_file_count : undefined,
        reviewStatus: item.review_status ? String(item.review_status) : undefined,
        parseStatus: item.parse_status ? String(item.parse_status) : undefined,
        parseMessage: item.parse_message ? String(item.parse_message) : undefined,
        ocrStatus: item.ocr_status ? String(item.ocr_status) : undefined,
        reviewReason: item.review_reason ? String(item.review_reason) : undefined,
    };
};

const materialRowsFromKeys = (
    materialsRequired: Record<string, unknown>,
    keys: string[],
    category: MaterialTemplateItem['category'],
    defaultRequired: boolean,
) => {
    const rows: MaterialTemplateItem[] = [];
    keys.forEach((key) => {
        const value = materialsRequired[key];
        if (!Array.isArray(value)) return;
        value.forEach((raw, idx) => {
            const item = toMaterialItem(raw, rows.length + idx, category, defaultRequired);
            if (item) rows.push(item);
        });
    });
    return rows;
};

const mapMaterialTemplates = (materialsRequired: Record<string, unknown> | null): MaterialTemplateItem[] => {
    const data = materialsRequired || {};
    const officialRequired = materialRowsFromKeys(
        data,
        ['official_required', 'officialRequired', 'required_materials', 'requiredMaterials'],
        'official_required',
        true,
    );
    const officialConditional = materialRowsFromKeys(
        data,
        ['official_conditional', 'officialConditional', 'conditional_required_materials', 'conditionalRequiredMaterials'],
        'official_conditional',
        false,
    );
    const officialOptional = materialRowsFromKeys(
        data,
        ['official_optional', 'officialOptional', 'conditional_materials', 'optional_materials', 'optionalMaterials'],
        'official_optional',
        false,
    );
    const officialSupplementary = materialRowsFromKeys(
        data,
        ['official_supplementary', 'officialSupplementary', 'official_assets', 'officialAssets'],
        'official_supplementary',
        false,
    );
    const aiSupplementary = materialRowsFromKeys(
        data,
        ['ai_supplementary', 'aiSupplementary', 'supplementary_materials', 'ai_suggestions'],
        'ai_supplementary',
        false,
    );
    const templateRows = materialRowsFromKeys(
        data,
        ['templates'],
        'application_template',
        true,
    );

    const rows = [
        ...officialRequired,
        ...officialConditional,
        ...officialOptional,
        ...officialSupplementary,
        ...aiSupplementary,
        ...templateRows,
    ];
    const seen = new Set<string>();
    return rows.filter((item) => {
        const key = `${item.category || ''}:${item.name}`;
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
    });
};

const fillableAttachmentRoles = new Set(['application_form', 'summary_table', 'commitment_letter']);

const classifyAttachmentRole = (item: Record<string, unknown>, title: string) => {
    const text = [
        title,
        item.file_name,
        item.url,
        item.local_path,
        item.converted_path,
    ].filter(Boolean).join(' ');
    if (/申报书|申请书|申报表|申请表|项目申报书|项目申请书|申报模板|申请模板/.test(text)) return 'application_form';
    if (/汇总表|明细表|统计表|台账|清单表/.test(text)) return 'summary_table';
    if (/承诺书|真实性承诺|信用承诺|声明/.test(text)) return 'commitment_letter';
    if (/材料清单|佐证材料|附件清单|目录/.test(text)) return 'material_checklist';
    if (/指南|操作指南|申报指南|办理指南|说明/.test(text)) return 'application_guide';
    if (/通知|办法|细则|规定|方案|意见|规范性文件|印发|原文/.test(text)) return 'policy_document';
    return 'other';
};

const mapPolicyAttachments = (applicationInfo: Record<string, unknown> | null) => {
    const rows = (applicationInfo?.attachments as unknown[]) || [];
    return rows
        .map((r, idx) => {
            const item = (r || {}) as Record<string, unknown>;
            const title = String(item.title || item.file_name || `附件${idx + 1}`);
            const attachmentRole = String(item.attachment_role || classifyAttachmentRole(item, title));
            return {
                title,
                url: item.url ? String(item.url) : undefined,
                fileName: item.file_name ? String(item.file_name) : undefined,
                localPath: item.local_path ? String(item.local_path) : undefined,
                attachmentRole,
                fillable: typeof item.fillable === 'boolean' ? item.fillable : fillableAttachmentRoles.has(attachmentRole),
                downloaded: typeof item.downloaded === 'boolean' ? item.downloaded : undefined,
                sizeBytes: typeof item.size_bytes === 'number' ? item.size_bytes : undefined,
                contentType: item.content_type ? String(item.content_type) : undefined,
                expectedExtension: item.expected_extension ? String(item.expected_extension) : undefined,
                actualFileType: item.actual_file_type === null || item.actual_file_type === undefined
                    ? undefined
                    : String(item.actual_file_type),
                formatStatus: item.format_status ? String(item.format_status) : undefined,
                formatValid: typeof item.format_valid === 'boolean' ? item.format_valid : undefined,
                needsConversion: typeof item.needs_conversion === 'boolean' ? item.needs_conversion : undefined,
                openHint: item.open_hint ? String(item.open_hint) : undefined,
                convertedPath: item.converted_path ? String(item.converted_path) : undefined,
                conversionStatus: item.conversion_status ? String(item.conversion_status) : undefined,
                conversionTargetExtension: item.conversion_target_extension
                    ? String(item.conversion_target_extension)
                    : undefined,
                conversionError: item.conversion_error === null || item.conversion_error === undefined
                    ? undefined
                    : String(item.conversion_error),
                convertedSizeBytes: typeof item.converted_size_bytes === 'number'
                    ? item.converted_size_bytes
                    : undefined,
            };
        })
        .filter((item) => item.title || item.url || item.localPath);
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
                    gap: kind === 'required' ? '待上传资格佐证' : null,
                    score: kind === 'bonus' ? '加分项' : undefined,
                    sourceType: kind === 'required' ? 'unstructured_seed' : undefined,
                    sourceOrHint: kind === 'required' ? '早期非结构化条件，建议用官方正文或附件重新核验' : undefined,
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
                gap: item.gap === null || item.gap === undefined ? (kind === 'required' ? '待上传资格佐证' : null) : String(item.gap),
                score: item.score ? String(item.score) : kind === 'bonus' ? '加分项' : undefined,
                sourceType: item.source_type ? String(item.source_type) : undefined,
                sourceText: item.source_text || item.source_quote || item.evidence
                    ? String(item.source_text || item.source_quote || item.evidence)
                    : undefined,
                sourceFile: item.source_file ? String(item.source_file) : undefined,
                sourceOrHint: item.source_hint || item.source_or_hint
                    ? String(item.source_hint || item.source_or_hint)
                    : undefined,
            };
        })
        .filter((item) => item.text.trim().length > 0);
};

const processOnlyConditionKeywords = [
    '网上填报',
    '在线填报',
    '企业服务云',
    '服务云',
    '申报入口',
    '上传电子材料',
    '上传材料',
    '打印',
    '申请表',
    '报送',
    '推荐',
    '审核',
    '申报流程',
    '登录',
    '平台',
];

const eligibilityConditionKeywords = [
    '登记注册',
    '注册',
    '独立法人',
    '法人资格',
    '中小企业',
    '划型标准',
    '经营异常',
    '严重失信',
    '禁止',
    '限制',
    '淘汰',
    '重大安全',
    '网络安全',
    '数据安全',
    '质量',
    '环境污染',
    '偷漏税',
    '违法违规',
    '认定标准',
    '评价认定标准',
    '营业收入',
    '增长率',
    '资质',
    '资格',
];

const isProcessOnlyCondition = (condition: PolicyDetail['conditions']['required'][number]): boolean => {
    const text = [condition.text, condition.sourceText, condition.sourceOrHint, condition.sourceFile]
        .filter(Boolean)
        .join(' ');
    const hasProcessCue = processOnlyConditionKeywords.some((keyword) => text.includes(keyword));
    const hasEligibilityCue = eligibilityConditionKeywords.some((keyword) => text.includes(keyword));
    return hasProcessCue && !hasEligibilityCue;
};

const compactPolicyText = (value: string): string => value.replace(/\s+/g, '');

const extractEligibilitySection = (originalText?: string | null): string => {
    if (!originalText) return '';
    const text = originalText.replace(/\r/g, '');
    const match = text.match(/一[、.．]\s*条件标准([\s\S]*?)(?:\n\s*二[、.．]|二[、.．]\s*组织实施|$)/);
    return match?.[1] || '';
};

const conditionFromOfficialText = (
    text: string,
    sourceText: string,
    gap: string,
): PolicyDetail['conditions']['required'][number] => ({
    text,
    met: false,
    passed: false,
    gap,
    sourceType: 'official_text',
    sourceText,
    sourceOrHint: '官方正文“一、条件标准”',
});

const extractOfficialEligibilityConditions = (originalText?: string | null): PolicyDetail['conditions']['required'] => {
    const section = extractEligibilitySection(originalText);
    if (!section) return [];

    const compact = compactPolicyText(section);
    const result: PolicyDetail['conditions']['required'] = [];
    const add = (condition: PolicyDetail['conditions']['required'][number]) => {
        if (!result.some((item) => item.text === condition.text)) result.push(condition);
    };

    if (compact.includes('上海市登记注册') && compact.includes('独立法人')) {
        add(conditionFromOfficialText(
            '在上海市登记注册，具有独立法人资格。',
            '（一）应在上海市登记注册、具有独立法人资格；',
            '待上传营业执照或企业登记信息佐证',
        ));
    }
    if (compact.includes('中小企业划型标准规定')) {
        add(conditionFromOfficialText(
            '符合《中小企业划型标准规定》。',
            '（二）符合《中小企业划型标准规定》；',
            '待上传中小企业规模类型自测凭证或财务、人数材料佐证',
        ));
    }
    if (compact.includes('经营异常名录') || compact.includes('严重失信主体名单')) {
        add(conditionFromOfficialText(
            '未被列入经营异常名录或严重失信主体名单。',
            '企业未被列入经营异常名录或严重失信主体名单',
            '待上传信用中国或企业信用信息公示系统查询结果佐证',
        ));
    }
    if (compact.includes('禁止') && compact.includes('限制') && compact.includes('淘汰')) {
        add(conditionFromOfficialText(
            '产品或服务不属于国家禁止、限制或淘汰类。',
            '提供的产品（服务）不属于国家禁止、限制或淘汰类',
            '可通过主营业务说明或合规经营承诺核验',
        ));
    }
    if (compact.includes('近三年') && compact.includes('重大安全') && compact.includes('偷漏税')) {
        add(conditionFromOfficialText(
            '近三年未发生重大安全、质量、环境污染事故以及偷漏税等违法违规行为。',
            '近三年未发生重大安全（含网络安全、数据安全）、质量、环境污染等事故以及偷漏税等违法违规行为',
            '可通过合规经营承诺核验；如官方另有要求再补充专项证明',
        ));
    }
    if (compact.includes('评价认定标准')) {
        add(conditionFromOfficialText(
            '满足所申报类型的企业评价认定标准。',
            '坚持企业自愿原则，满足所申报类型的企业评价认定标准。',
            '待根据官方认定标准和企业经营、研发、知识产权、市场等材料综合核验',
        ));
    }

    return result;
};

const buildEligibilityConditions = (
    row: PolicyDetailApi,
): PolicyDetail['conditions']['required'] => {
    const conditions = row.conditions || {};
    const officialConditions = extractOfficialEligibilityConditions(row.original_text);
    if (officialConditions.length) return officialConditions;

    const parsed = toConditionArray(conditions.required, conditions.hard_requirements, 'required')
        .filter((condition) => !isProcessOnlyCondition(condition));
    return parsed.length ? parsed : toConditionArray(conditions.required, conditions.hard_requirements, 'required');
};

const mapMatchStatusText = (status?: string): string => {
    if (status === 'matched') return '推荐申报';
    if (status === 'gap') return '存在缺口';
    if (status === 'not_matched') return '暂不推荐';
    return '匹配中';
};

const hasProjectLocationRegionGap = (
    match?: MatchResultApi,
    supportDetails?: Record<string, unknown> | null,
): boolean => {
    const gapTexts = (match?.gap_list?.gaps || []).flatMap((item) => [
        item.dimension,
        item.current_value,
        item.required_value,
        item.gap_desc,
        item.suggestion,
    ]);
    const text = [
        match?.gap_list?.summary,
        ...(match?.gap_list?.reasons || []),
        ...gapTexts,
        supportDetails?.match_reason,
    ].filter(Boolean).join('\n');
    return /地区需确认|项目所在地|项目建设地|建设地点|落地项目/.test(text);
};

const normalizeMatchScore = (
    rawScore: number,
    match?: MatchResultApi,
    supportDetails?: Record<string, unknown> | null,
): number => {
    const score = Number.isFinite(rawScore) ? Math.max(0, Math.min(100, Math.round(rawScore))) : 0;
    return hasProjectLocationRegionGap(match, supportDetails) ? Math.min(score, 79) : score;
};

const normalizeMatchStatus = (
    status?: string,
    match?: MatchResultApi,
    supportDetails?: Record<string, unknown> | null,
): string | undefined => {
    if (status === 'matched' && hasProjectLocationRegionGap(match, supportDetails)) return 'gap';
    return status;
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
    const rawMatchScore = typeof match?.match_score === 'number'
        ? Math.round(match.match_score)
        : Number((supportDetails.match_score as number) || 0);
    const matchScore = normalizeMatchScore(rawMatchScore, match, supportDetails);
    const matchStatus = normalizeMatchStatus(match?.match_status, match, supportDetails);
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
        matchText: mapMatchStatusText(matchStatus),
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
        const pendingCommitment = review.status === 'pending_commitment';
        const missing = Array.isArray(review.missing) ? review.missing.filter(Boolean).join('；') : '';
        const fromProfile = review.reviewer === 'enterprise_profile' || review.source === 'enterprise_profile';
        return {
            ...condition,
            met: passed,
            passed,
            gap: passed
                ? fromProfile
                    ? `企业画像已满足${review.reason ? `：${review.reason}` : ''}`
                    : `已上传材料核验通过${review.material_name ? `：${review.material_name}` : ''}`
                : pendingCommitment
                    ? (review.reason || missing || '默认正常，待真实性声明或合规经营承诺确认')
                : `核验未通过${missing ? `：${missing}` : review.reason ? `：${review.reason}` : ''}`,
            sourceType: fromProfile ? 'enterprise_profile' : condition.sourceType,
            sourceOrHint: fromProfile ? (review.reason || '来自企业画像和已沉淀材料') : condition.sourceOrHint,
            evidenceReview: review,
        };
    });
};

const applyMaterialReviews = (
    materials: MaterialTemplateItem[],
    _match?: MatchResultApi,
): MaterialTemplateItem[] => {
    // Official material readiness must come from uploaded material bindings
    // merged by the policy API. Qualification evidence reviews may prove the
    // enterprise is eligible, but they are not a substitute for required
    // application attachments such as the SME self-test PDF.
    return materials;
};

const mapPolicyDetail = (row: PolicyDetailApi, match?: MatchResultApi): PolicyDetail => {
    const supportDetails = row.support_details || {};
    const conditions = row.conditions || {};
    const prerequisites = row.prerequisites || {};
    const applicationInfo = row.application_info || {};
    const materialTemplates = applyMaterialReviews(mapMaterialTemplates(row.materials_required || null), match);
    const matchedBlockers = mapMatchBlockers(match);
    const matchedBlockerDetails = mapMatchBlockerDetails(match);
    const blockerDetails = matchedBlockerDetails.length ? matchedBlockerDetails : mapBlockerDetails(prerequisites);
    const rawMatchScore = typeof match?.match_score === 'number'
        ? Math.round(match.match_score)
        : Number((supportDetails.match_score as number) || 0);
    const matchScore = normalizeMatchScore(rawMatchScore, match, supportDetails);
    const requiredConditions = applyEvidenceReviews(
        buildEligibilityConditions(row),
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
        process: mapProcess(applicationInfo, row.original_text, row.apply_url),
        materialTemplates,
        officialUrl: row.official_url || undefined,
        applyUrl: row.apply_url || String(applicationInfo['申报入口'] || applicationInfo.apply_url || '') || undefined,
        attachments: mapPolicyAttachments(applicationInfo),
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

    getPolicyDetail: async (id: string, options?: { refreshMatch?: boolean }): Promise<PolicyDetail> => {
        const response = await apiClient.get<ApiResponse<PolicyDetailApi>>(`/api/v1/policies/${id}`);
        if (options?.refreshMatch === false) {
            return mapPolicyDetail(response.data.data);
        }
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
