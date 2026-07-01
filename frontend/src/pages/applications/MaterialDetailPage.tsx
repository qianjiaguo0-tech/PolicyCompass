import { useState, useEffect, type ReactNode } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import {
    ArrowLeft,
    FileText,
    CheckCircle2,
    AlertTriangle,
    AlertCircle,
    Lightbulb,
    Eye,
    Edit3,
    Upload,
    Download,
    Sparkles,
    ExternalLink,
    Star,
    RefreshCw,
    Users as UsersIcon,
    Building2,
    Bookmark,
} from 'lucide-react';
import type { MaterialDetailData, ChecklistItem, FilledFormField, FilledApplicationForm, GeneratedFormFile } from '../../types/application';
import type { AgentFieldEvidenceItem } from '../../services/agentService';
import { ApplicationService } from '../../services/applicationService';

type FieldFeedbackStatus = 'source_correct' | 'source_wrong' | 'not_required' | 'modified';
type FieldDiffKind = 'added' | 'changed' | 'removed';
type FieldDiffItem = {
    kind: FieldDiffKind;
    label: string;
    before?: FilledFormField;
    after?: FilledFormField;
};

function isAgentGeneratedFile(file?: GeneratedFormFile): boolean {
    const key = `${file?.name || ''} ${file?.fileId || ''}`;
    const variant = generatedFileVariant(file);
    return Boolean(variant) || key.includes('_agent_') || key.includes('_agent_filled');
}

function generatedFileVariant(file?: GeneratedFormFile): string {
    const explicit = String(file?.variant || '').toLowerCase();
    if (explicit) return explicit;
    const key = `${file?.name || ''} ${file?.fileId || ''}`.toLowerCase();
    if (key.includes('_agent_cloud')) return 'cloud';
    if (key.includes('_agent_report') || key.includes('_agent_filled_report') || (key.includes('_agent_') && file?.fileType === 'json')) return 'report';
    if (key.includes('_agent_submit')) return 'submit';
    if (key.includes('_agent_appendix')) return 'appendix';
    if (key.includes('_agent_review') || key.includes('_agent_filled')) return 'review';
    return '';
}

function generatedFileLabel(file: GeneratedFormFile): string {
    const variant = generatedFileVariant(file);
    if (variant === 'cloud') return '成品版申报表';
    if (variant === 'submit') return '可提交版申报表';
    if (variant === 'review') return '审查版申报表';
    if (variant === 'appendix') return '佐证附件包';
    if (variant === 'report') return '证据报告';
    return file.fileType === 'json' ? '填写报告' : '申报表文件';
}

function generatedFileDescription(file: GeneratedFormFile): string {
    const variant = generatedFileVariant(file);
    if (variant === 'cloud') return '按企业服务云导出版结构整理，包含正文和佐证材料清单';
    if (variant === 'submit') return '仅写入已确认的安全字段，适合作为提交前底稿';
    if (variant === 'review') return '包含待确认候选值，适合内部核查，不作为直接提交版本';
    if (variant === 'appendix') return '从申报表正文剥离出的图片、来源说明和复核提示，供人工核对';
    if (variant === 'report') return '字段来源、证据链和待确认清单';
    return file.fileType === 'json' ? '填写报告' : '官网申报表填写文件';
}

function generatedFileRank(file: GeneratedFormFile): number {
    const variant = generatedFileVariant(file);
    if (variant === 'cloud') return 0;
    if (variant === 'submit') return 1;
    if (variant === 'review') return 2;
    if (variant === 'appendix') return 3;
    if (variant === 'report') return 4;
    return 9;
}

function sortGeneratedFiles(files: GeneratedFormFile[]): GeneratedFormFile[] {
    return [...files].sort((a, b) => generatedFileRank(a) - generatedFileRank(b));
}

function isAgentFilledForm(form?: FilledApplicationForm): boolean {
    return Boolean(
        form?.agentMode && form.agentMode !== 'template_direct_fill'
        || form?.generatedFiles?.some(isAgentGeneratedFile),
    );
}

function formPriority(form: FilledApplicationForm, index: number): number {
    const agentBonus = isAgentFilledForm(form) ? 100000 : 0;
    const filledCount = Number(form.filledFieldsCount || 0);
    return agentBonus + filledCount * 100 + index;
}

function pickBestFilledForm(forms?: FilledApplicationForm[]): FilledApplicationForm | undefined {
    if (!forms?.length) return undefined;
    return forms.reduce((best, form, index) => {
        if (!best) return form;
        const bestIndex = forms.indexOf(best);
        return formPriority(form, index) >= formPriority(best, bestIndex) ? form : best;
    }, undefined as FilledApplicationForm | undefined);
}

function pickGeneratedFormFiles(
    generatedFiles?: GeneratedFormFile[],
    form?: FilledApplicationForm,
): GeneratedFormFile[] {
    const formFiles = form?.generatedFiles || [];
    const agentFormFiles = formFiles.filter(isAgentGeneratedFile);
    if (agentFormFiles.length) return sortGeneratedFiles(agentFormFiles);
    if (isAgentFilledForm(form) && formFiles.length) return sortGeneratedFiles(formFiles);

    const agentPackageFiles = (generatedFiles || []).filter(isAgentGeneratedFile);
    if (agentPackageFiles.length) return sortGeneratedFiles(agentPackageFiles);
    return sortGeneratedFiles(formFiles.length ? formFiles : generatedFiles || []);
}

export default function MaterialDetailPage() {
    const { id } = useParams<{ id: string }>();
    const navigate = useNavigate();
    const [data, setData] = useState<MaterialDetailData | null>(null);
    const [isLoading, setIsLoading] = useState(true);
    const [fieldFeedbackBusyKey, setFieldFeedbackBusyKey] = useState<string | null>(null);
    const [fieldFeedbackOverrides, setFieldFeedbackOverrides] = useState<Record<string, FieldFeedbackStatus>>({});
    const [openSourceTraceKey, setOpenSourceTraceKey] = useState<string | null>(null);
    const [sourceMaterialBusyId, setSourceMaterialBusyId] = useState<string | null>(null);

    useEffect(() => {
        const fetchData = async () => {
            setIsLoading(true);
            try {
                const detail = await ApplicationService.getMaterialDetail(id || '');
                setData(detail);
            } catch (error) {
                console.error("Failed to fetch material detail", error);
            } finally {
                setIsLoading(false);
            }
        };
        fetchData();
    }, [id]);

    if (isLoading) {
        return (
            <div className="w-full max-w-[1200px] mx-auto px-4 md:px-8 pb-16 animate-pulse space-y-6 pt-4">
                <div className="h-8 bg-slate-100 rounded-lg w-40"></div>
                <div className="h-12 bg-slate-100 rounded-xl w-2/3"></div>
                <div className="h-4 bg-slate-100 rounded-lg w-48"></div>
                <div className="h-64 bg-slate-100 rounded-xl w-full"></div>
                <div className="h-48 bg-slate-100 rounded-xl w-full"></div>
            </div>
        );
    }

    if (!data) {
        return (
            <div className="w-full max-w-[1200px] mx-auto px-4 md:px-8 pb-16 pt-4">
                <p className="text-slate-500">未找到该申报记录。</p>
            </div>
        );
    }

    const readyCount = data.checklist.filter(i => i.status === 'ready').length;
    const warningCount = data.checklist.filter(i => i.status === 'warning').length;
    const missingCount = data.checklist.filter(i => i.status === 'missing').length;
    const isReturnedCase = data.reviewResult === 'returned' && !!data.failureAnalysis;
    const criticalFields = data.failureAnalysis?.criticalFields || [];
    const latestFilledForm = pickBestFilledForm(data.filledForms);
    const filledForms = data.filledForms || [];
    const latestFilledFormIndex = latestFilledForm ? filledForms.indexOf(latestFilledForm) : -1;
    const previousFilledForm = latestFilledFormIndex > 0
        ? filledForms[latestFilledFormIndex - 1]
        : latestFilledFormIndex === -1 && filledForms.length > 1
            ? filledForms[filledForms.length - 2]
            : undefined;
    const officialFormFiles = pickGeneratedFormFiles(data.generatedFormFiles, latestFilledForm);
    const agentRows = latestFilledForm?.agents || [];
    const batchRows = latestFilledForm?.batchReports || [];
    const filledFieldRows = latestFilledForm?.filledFields || [];
    const evidenceFields = filledFieldRows
        .filter((field) => field.sourceType && field.sourceType !== 'none')
        .slice(0, 8);
    const pendingConfirmRows = latestFilledForm?.pendingFields || [];
    const missingPlaceholderRows = latestFilledForm?.placeholderFields || [];
    const placeholderRows = [
        ...pendingConfirmRows,
        ...missingPlaceholderRows,
    ];
    const imageRows = filledFieldRows.filter((field) => field.action === 'insert_image' || (field.insertedImagesCount || 0) > 0);
    const reportFile = officialFormFiles.find((file) => generatedFileVariant(file) === 'report');
    const cloudFile = officialFormFiles.find((file) => generatedFileVariant(file) === 'cloud');
    const submitFile = officialFormFiles.find((file) => generatedFileVariant(file) === 'submit');
    const reviewFile = officialFormFiles.find((file) => generatedFileVariant(file) === 'review');
    const fieldEvidenceItems = ((latestFilledForm?.fieldEvidenceMatrix as { items?: AgentFieldEvidenceItem[] } | undefined)?.items || []);

    const agentStatusClass = (status?: string) => {
        if (status === 'done') return 'bg-green-50 text-green-700 border-green-100';
        if (status === 'partial') return 'bg-amber-50 text-amber-700 border-amber-100';
        if (status === 'fallback' || status === 'timeout' || status === 'error') return 'bg-red-50 text-red-700 border-red-100';
        return 'bg-slate-50 text-slate-600 border-slate-100';
    };

    const agentStatusLabel = (status?: string) => {
        if (status === 'done') return '完成';
        if (status === 'partial') return '部分完成';
        if (status === 'fallback') return '降级';
        if (status === 'timeout') return '超时';
        if (status === 'error') return '失败';
        return status || '未知';
    };

    const sourceTypeLabel = (sourceType?: string) => {
        if (sourceType === 'uploaded_material') return '上传材料';
        if (sourceType === 'generated_from_materials') return '材料生成';
        if (sourceType === 'enterprise_profile') return '企业画像';
        if (sourceType === 'policy') return '政策原文';
        if (sourceType === 'none') return '无证据';
        return sourceType || '来源未知';
    };

    const fieldFeedbackKey = (field: FilledFormField, idx: number) => (
        field.targetId || field.fieldLabel || `field-${idx}`
    );

    const fieldIdentity = (field: FilledFormField) => (
        field.targetId || field.fieldLabel || ''
    );

    const comparableFields = (form?: FilledApplicationForm): FilledFormField[] => {
        if (!form) return [];
        const rows = [
            ...(form.filledFields || []),
            ...(form.pendingFields || []),
            ...(form.placeholderFields || []),
            ...(form.skippedFields || []),
        ];
        const seen = new Set<string>();
        return rows.filter((field, idx) => {
            const key = fieldIdentity(field) || `field-${idx}`;
            if (seen.has(key)) return false;
            seen.add(key);
            return true;
        });
    };

    const buildFormDiff = (previous?: FilledApplicationForm, current?: FilledApplicationForm): FieldDiffItem[] => {
        const beforeRows = comparableFields(previous);
        const afterRows = comparableFields(current);
        const before = new Map(beforeRows.map((field) => [fieldIdentity(field), field]));
        const after = new Map(afterRows.map((field) => [fieldIdentity(field), field]));
        const diffs: FieldDiffItem[] = [];

        after.forEach((field, key) => {
            const oldField = before.get(key);
            if (!oldField) {
                diffs.push({ kind: 'added', label: field.fieldLabel, after: field });
                return;
            }
            const changed = (oldField.value || '') !== (field.value || '')
                || (oldField.sourceName || '') !== (field.sourceName || '')
                || (oldField.feedbackStatus || '') !== (field.feedbackStatus || '');
            if (changed) {
                diffs.push({ kind: 'changed', label: field.fieldLabel, before: oldField, after: field });
            }
        });

        before.forEach((field, key) => {
            if (!after.has(key)) {
                diffs.push({ kind: 'removed', label: field.fieldLabel, before: field });
            }
        });

        return diffs;
    };

    const generationDiff = previousFilledForm && latestFilledForm
        ? buildFormDiff(previousFilledForm, latestFilledForm)
        : [];

    const diffKindLabel = (kind: FieldDiffKind) => {
        if (kind === 'added') return '新增';
        if (kind === 'changed') return '变化';
        return '移除';
    };

    const diffKindClass = (kind: FieldDiffKind) => {
        if (kind === 'added') return 'border-green-100 bg-green-50 text-green-700';
        if (kind === 'changed') return 'border-blue-100 bg-blue-50 text-blue-700';
        return 'border-slate-100 bg-slate-50 text-slate-600';
    };

    const diffFieldSummary = (field?: FilledFormField) => {
        if (!field) return '空';
        const value = field.value || '空';
        const source = field.sourceName ? `｜${field.sourceName}` : '';
        return `${value}${source}`;
    };

    const fieldFeedbackLabel = (status?: FieldFeedbackStatus) => {
        if (status === 'source_correct') return '已确认采用';
        if (status === 'modified') return '已记录修改';
        if (status === 'source_wrong') return '已标记来源不对';
        if (status === 'not_required') return '已标记无需填写';
        return '';
    };

    const persistedFieldFeedbackStatus = (field: FilledFormField): FieldFeedbackStatus | undefined => {
        const status = field.feedbackStatus as FieldFeedbackStatus | undefined;
        if (status === 'source_correct' && field.feedbackNote?.includes('用户修改后采用')) {
            return 'modified';
        }
        return status;
    };

    const refreshDetail = async () => {
        if (!id) return;
        const detail = await ApplicationService.getMaterialDetail(id);
        setData(detail);
    };

    const findEvidenceItemForField = (field: FilledFormField): AgentFieldEvidenceItem | undefined => {
        const targetId = field.targetId || '';
        return fieldEvidenceItems.find((item) => (
            (targetId && item.target_id === targetId) || item.field_label === field.fieldLabel
        ));
    };

    const handleOpenSourceMaterial = async (materialId: string) => {
        const viewer = window.open('', '_blank');
        setSourceMaterialBusyId(materialId);
        try {
            const { blob } = await ApplicationService.getMaterialFileBlob(materialId);
            const url = window.URL.createObjectURL(blob);
            if (viewer) {
                viewer.location.href = url;
            } else {
                window.open(url, '_blank');
            }
            window.setTimeout(() => window.URL.revokeObjectURL(url), 60000);
        } catch (err: any) {
            if (viewer) viewer.close();
            const apiDetail = err?.response?.data?.detail;
            const detail = typeof apiDetail === 'string'
                ? apiDetail
                : apiDetail?.message || err?.message || '材料原件打开失败';
            window.alert(detail);
        } finally {
            setSourceMaterialBusyId(null);
        }
    };

    const handleFieldFeedback = async (
        field: FilledFormField,
        idx: number,
        status: Extract<FieldFeedbackStatus, 'source_correct' | 'not_required'>,
        mode: 'confirm' | 'modify' | 'skip',
    ) => {
        if (!data.applicationId) return;
        const key = fieldFeedbackKey(field, idx);
        let note = mode === 'skip' ? '用户标记该字段无需填写。' : '用户确认采用该候选字段值。';
        let localStatus: FieldFeedbackStatus = status;

        if (mode === 'modify') {
            const nextValue = window.prompt('请输入修改后采用的字段值：', field.value || '');
            if (nextValue === null) return;
            const trimmedValue = nextValue.trim();
            if (!trimmedValue) {
                window.alert('修改值不能为空。');
                return;
            }
            note = `用户修改后采用：${trimmedValue}`;
            localStatus = 'modified';
        }

        setFieldFeedbackBusyKey(key);
        try {
            await ApplicationService.submitFieldEvidenceFeedback(data.applicationId, {
                fieldLabel: field.fieldLabel,
                targetId: field.targetId,
                status,
                note,
                sourceName: mode === 'modify' ? '用户手动确认' : field.sourceName,
                evidence: mode === 'modify' ? note : field.evidence,
            });
            setFieldFeedbackOverrides((prev) => ({
                ...prev,
                [key]: localStatus,
                ...(field.targetId ? { [field.targetId]: localStatus } : {}),
                ...(field.fieldLabel ? { [field.fieldLabel]: localStatus } : {}),
            }));
            await refreshDetail();
        } catch (err: any) {
            const apiDetail = err?.response?.data?.detail;
            const detail = typeof apiDetail === 'string'
                ? apiDetail
                : apiDetail?.message || err?.message || '字段反馈保存失败';
            window.alert(detail);
        } finally {
            setFieldFeedbackBusyKey(null);
        }
    };

    const renderFieldTrace = (field: FilledFormField, idx: number, interactive = false) => {
        const key = fieldFeedbackKey(field, idx);
        const evidenceItem = findEvidenceItemForField(field);
        const sourceMaterialId = field.sourceMaterialId || evidenceItem?.source_material_id || '';
        const sourceMaterialFileName = field.sourceMaterialFileName || evidenceItem?.source_material_file_name || '';
        const sourceTraceOpen = openSourceTraceKey === key;
        const hasSourceTrace = Boolean(
            field.sourceName
            || field.evidence
            || field.feedbackNote
            || field.reviewReason
            || sourceMaterialId
            || sourceMaterialFileName
            || evidenceItem?.action
        );
        const feedbackStatus = fieldFeedbackOverrides[key]
            || fieldFeedbackOverrides[field.targetId || '']
            || fieldFeedbackOverrides[field.fieldLabel || '']
            || persistedFieldFeedbackStatus(field);
        const isSaving = fieldFeedbackBusyKey === key;

        return (
            <div key={`${field.targetId || field.fieldLabel}-${idx}`} className="rounded-lg border border-slate-100 bg-white p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="min-w-0 text-xs font-bold text-slate-800">{field.fieldLabel}</div>
                    <div className="flex items-center gap-2">
                        {fieldFeedbackLabel(feedbackStatus) && (
                            <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-bold text-emerald-700">
                                {fieldFeedbackLabel(feedbackStatus)}
                            </span>
                        )}
                        {typeof field.confidence === 'number' && (
                            <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-bold text-slate-600">
                                置信度 {Math.round(field.confidence * 100)}%
                            </span>
                        )}
                        <span className="rounded-full bg-blue-50 px-2 py-0.5 text-[11px] font-bold text-blue-700">
                            {sourceTypeLabel(field.sourceType)}
                        </span>
                    </div>
                </div>
                {field.value && (
                    <div className="mt-2 line-clamp-2 text-xs text-slate-700">
                        {field.action === 'insert_image' ? '插入图片：' : '填写值：'}{field.value}
                    </div>
                )}
                {field.sourceName && (
                    <div className="mt-1 line-clamp-1 text-[11px] text-slate-500">来源：{field.sourceName}</div>
                )}
                {field.evidence && (
                    <div className="mt-1 line-clamp-2 text-[11px] text-slate-500">证据：{field.evidence}</div>
                )}
                {field.reviewReason && (
                    <div className="mt-1 line-clamp-2 text-[11px] font-semibold text-amber-700">待确认：{field.reviewReason}</div>
                )}
                {field.feedbackNote && (
                    <div className="mt-1 line-clamp-2 text-[11px] font-semibold text-emerald-700">用户反馈：{field.feedbackNote}</div>
                )}
                {hasSourceTrace && (
                    <button
                        type="button"
                        onClick={() => setOpenSourceTraceKey(sourceTraceOpen ? null : key)}
                        className="mt-2 inline-flex items-center gap-1 rounded-lg border border-blue-100 bg-blue-50 px-2.5 py-1 text-[11px] font-black text-blue-700 hover:bg-blue-100"
                    >
                        <Eye className="h-3 w-3" />
                        {sourceTraceOpen ? '收起来源' : '查看来源'}
                    </button>
                )}
                {sourceTraceOpen && (
                    <div className="mt-3 rounded-lg border border-blue-100 bg-blue-50/70 p-3 text-[11px] leading-relaxed text-slate-700">
                        <div className="font-black text-blue-800">字段来源反查</div>
                        <div className="mt-2 grid gap-2">
                            <div><span className="font-bold text-slate-500">来源类型：</span>{sourceTypeLabel(field.sourceType || evidenceItem?.source_type || 'none')}</div>
                            {(field.sourceName || evidenceItem?.source_name) && (
                                <div><span className="font-bold text-slate-500">来源名称：</span>{field.sourceName || evidenceItem?.source_name}</div>
                            )}
                            {sourceMaterialFileName && (
                                <div><span className="font-bold text-slate-500">候选材料：</span>{sourceMaterialFileName}</div>
                            )}
                            {sourceMaterialId && (
                                <div className="flex flex-wrap items-center gap-2">
                                    <span><span className="font-bold text-slate-500">材料 ID：</span>{sourceMaterialId}</span>
                                    <button
                                        type="button"
                                        onClick={() => handleOpenSourceMaterial(sourceMaterialId)}
                                        disabled={sourceMaterialBusyId === sourceMaterialId}
                                        className="rounded-md border border-blue-200 bg-white px-2 py-0.5 font-black text-blue-700 hover:bg-blue-50 disabled:cursor-not-allowed disabled:opacity-60"
                                    >
                                        {sourceMaterialBusyId === sourceMaterialId ? '打开中...' : '打开原件'}
                                    </button>
                                </div>
                            )}
                            {(field.evidence || evidenceItem?.evidence) && (
                                <div><span className="font-bold text-slate-500">证据摘录：</span>{field.evidence || evidenceItem?.evidence}</div>
                            )}
                            {evidenceItem?.source_evidence_terms?.length ? (
                                <div><span className="font-bold text-slate-500">命中词：</span>{evidenceItem.source_evidence_terms.join('、')}</div>
                            ) : null}
                            {(field.reviewReason || evidenceItem?.action) && (
                                <div><span className="font-bold text-slate-500">处理建议：</span>{field.reviewReason || evidenceItem?.action}</div>
                            )}
                            {field.feedbackNote && (
                                <div><span className="font-bold text-slate-500">用户反馈：</span>{field.feedbackNote}</div>
                            )}
                        </div>
                    </div>
                )}
                {interactive && (
                    <div className="mt-3 flex flex-wrap gap-2">
                        <button
                            type="button"
                            onClick={() => handleFieldFeedback(field, idx, 'source_correct', 'confirm')}
                            disabled={isSaving}
                            className="rounded-lg border border-emerald-200 bg-white px-3 py-1.5 text-[11px] font-black text-emerald-700 hover:bg-emerald-50 disabled:cursor-not-allowed disabled:opacity-60"
                        >
                            确认采用
                        </button>
                        <button
                            type="button"
                            onClick={() => handleFieldFeedback(field, idx, 'source_correct', 'modify')}
                            disabled={isSaving}
                            className="rounded-lg border border-blue-200 bg-white px-3 py-1.5 text-[11px] font-black text-blue-700 hover:bg-blue-50 disabled:cursor-not-allowed disabled:opacity-60"
                        >
                            修改后采用
                        </button>
                        <button
                            type="button"
                            onClick={() => handleFieldFeedback(field, idx, 'not_required', 'skip')}
                            disabled={isSaving}
                            className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-[11px] font-black text-slate-600 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60"
                        >
                            无需填写
                        </button>
                    </div>
                )}
            </div>
        );
    };

    const escapeRegExp = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const renderHighlightedText = (text: string, keywords: string[]): ReactNode => {
        if (!text || !keywords.length) return text;
        const sorted = [...keywords].filter(Boolean).sort((a, b) => b.length - a.length);
        if (!sorted.length) return text;
        const pattern = new RegExp(`(${sorted.map(escapeRegExp).join('|')})`, 'g');
        return text.split(pattern).map((part, idx) => (
            sorted.includes(part)
                ? <span key={`${part}-${idx}`} className="text-red-700 font-bold">{part}</span>
                : <span key={`txt-${idx}`}>{part}</span>
        ));
    };

    return (
        <div className="w-full max-w-[1200px] mx-auto px-4 md:px-8 pb-16 animate-fade-in space-y-6">

            {/* Back button */}
            <button
                onClick={() => navigate('/applications')}
                className="flex items-center gap-2 text-sm text-slate-500 hover:text-slate-800 transition-colors font-medium mb-2"
            >
                <ArrowLeft className="w-4 h-4" />
                返回申报中心
            </button>

            {/* Header */}
            <div className="space-y-2">
                <h1 className="text-2xl md:text-3xl font-bold text-slate-800">生成申报材料</h1>
                <div className="flex items-center gap-3 text-sm text-slate-500">
                    <span className="font-semibold text-slate-700">{data.policyTitle}</span>
                    <span className="text-slate-300">|</span>
                    <div className="flex items-center gap-1">
                        <Building2 className="w-3.5 h-3.5 opacity-60" />
                        <span>{data.agency}</span>
                    </div>
                </div>
            </div>

            {/* Completeness Progress */}
            <div className="bg-white rounded-xl border border-slate-200 shadow-sm p-5">
                <div className="flex items-center justify-between mb-3">
                    <div className="text-sm font-bold text-slate-700">材料完整度</div>
                    <div className="text-sm font-bold" style={{ color: data.completeness >= 80 ? '#38a169' : data.completeness >= 50 ? '#d69e2e' : '#e53e3e' }}>
                        {data.completeness}%
                    </div>
                </div>
                <div className="h-3 bg-slate-100 rounded-full overflow-hidden">
                    <div
                        className="h-full rounded-full transition-all duration-700"
                        style={{
                            width: `${data.completeness}%`,
                            backgroundColor: data.completeness >= 80 ? '#38a169' : data.completeness >= 50 ? '#d69e2e' : '#e53e3e',
                        }}
                    ></div>
                </div>
                <div className="flex items-center gap-6 mt-3 text-xs text-slate-500">
                    <span className="flex items-center gap-1.5">
                        <CheckCircle2 className="w-3.5 h-3.5 text-green-500" />
                        已就绪 {readyCount} 项
                    </span>
                    <span className="flex items-center gap-1.5">
                        <AlertTriangle className="w-3.5 h-3.5 text-amber-500" />
                        待补充 {warningCount} 项
                    </span>
                    <span className="flex items-center gap-1.5">
                        <AlertCircle className="w-3.5 h-3.5 text-red-500" />
                        缺失 {missingCount} 项
                    </span>
                </div>
            </div>

            {/* ===== 退回失败分析 ===== */}
            {isReturnedCase && (
                <div className="bg-red-50 border border-red-200 rounded-xl p-5">
                    <h3 className="text-sm font-bold text-red-800 flex items-center gap-2 mb-2">
                        <AlertCircle className="w-4 h-4" />
                        退回失败原因分析
                    </h3>
                    <p className="text-sm text-red-700 leading-relaxed mb-3">
                        {renderHighlightedText(data.failureAnalysis?.summary || '', criticalFields)}
                    </p>
                    <div className="space-y-2 mb-3">
                        {data.failureAnalysis?.keyPoints.map((point, idx) => (
                            <p key={idx} className="text-sm text-red-700 leading-relaxed">
                                {idx + 1}. {renderHighlightedText(point, criticalFields)}
                            </p>
                        ))}
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                        <span className="text-xs font-semibold text-red-700">关键风险字段：</span>
                        {data.failureAnalysis?.criticalFields.map((field, idx) => (
                            <span
                                key={idx}
                                className="text-xs font-bold px-2 py-0.5 rounded bg-red-100 text-red-700 border border-red-200"
                            >
                                {field}
                            </span>
                        ))}
                    </div>
                </div>
            )}

            {/* ===== 材料清单 ===== */}
            <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
                <div className="px-5 pt-5 pb-3 border-b border-slate-100">
                    <h2 className="text-sm font-bold text-slate-700 flex items-center gap-2">
                        <FileText className="w-4 h-4 text-blue-500" />
                        所需材料清单
                    </h2>
                </div>

                <div className="divide-y divide-slate-100">
                    {data.checklist.map((item: ChecklistItem, idx: number) => (
                        <div key={idx} className="px-5 py-3.5 flex items-start gap-4 hover:bg-slate-50/50 transition-colors">
                            {/* Index */}
                            <span className="text-xs font-bold text-slate-400 mt-0.5 w-6 text-center shrink-0">{idx + 1}</span>

                            {/* Status Icon */}
                            <div className="shrink-0 mt-0.5">
                                {item.status === 'ready' && <CheckCircle2 className="w-4.5 h-4.5 text-green-500" />}
                                {item.status === 'warning' && <AlertTriangle className="w-4.5 h-4.5 text-amber-500" />}
                                {item.status === 'missing' && <AlertCircle className="w-4.5 h-4.5 text-red-500" />}
                            </div>

                            {/* Name & Source */}
                            <div className="flex-1 min-w-0">
                                <div className={`text-sm font-semibold ${item.status === 'missing' ? 'text-red-700' : item.status === 'warning' ? 'text-amber-700' : 'text-slate-800'
                                    }`}>
                                    {item.name}
                                </div>
                                {item.source && (
                                    <div className="text-xs text-slate-400 mt-1">└─ {item.source}</div>
                                )}
                                {item.note && (
                                    <div className="text-xs mt-1" style={{ color: item.status === 'missing' ? '#c53030' : '#b7791f' }}>
                                        └─ {item.note}
                                    </div>
                                )}
                            </div>

                            {/* Status Label */}
                            <span className={`text-[11px] font-bold px-2 py-0.5 rounded shrink-0 ${item.status === 'ready' ? 'text-green-700 bg-green-50' :
                                item.status === 'warning' ? 'text-amber-700 bg-amber-50' :
                                    'text-red-700 bg-red-50'
                                }`}>
                                {item.status === 'ready' ? '已就绪' : item.status === 'warning' ? '待补充' : '缺失'}
                            </span>

                            {/* Action buttons */}
                            <div className="flex items-center gap-1 shrink-0">
                                {item.status === 'ready' && (
                                    <>
                                        <button className="p-1.5 text-slate-400 hover:text-blue-600 rounded hover:bg-blue-50 transition-colors" title="预览">
                                            <Eye className="w-3.5 h-3.5" />
                                        </button>
                                        <button className="p-1.5 text-slate-400 hover:text-slate-600 rounded hover:bg-slate-100 transition-colors" title="编辑">
                                            <Edit3 className="w-3.5 h-3.5" />
                                        </button>
                                    </>
                                )}
                                {(item.status === 'warning' || item.status === 'missing') && (
                                    <button className="flex items-center gap-1 px-3 py-1.5 text-xs font-semibold text-blue-600 bg-blue-50 hover:bg-blue-100 rounded-lg transition-colors">
                                        <Upload className="w-3 h-3" />
                                        上传
                                    </button>
                                )}
                            </div>
                        </div>
                    ))}
                </div>
            </div>

            {/* ===== 智能建议 ===== */}
            {data.smartSuggestions.length > 0 && (
                <div className="bg-blue-50 border border-blue-200 rounded-xl p-5">
                    <h3 className="text-sm font-bold text-blue-800 flex items-center gap-2 mb-3">
                        <Lightbulb className="w-4 h-4 text-blue-500" />
                        智能建议
                    </h3>
                    <ul className="space-y-2">
                        {data.smartSuggestions.map((sug, i) => (
                            <li key={i} className="flex items-start gap-2 text-sm text-blue-700">
                                <span className="text-blue-400 mt-0.5">•</span>
                                <span>{sug}</span>
                            </li>
                        ))}
                    </ul>
                </div>
            )}

            {officialFormFiles.length > 0 && (
                <div className="bg-white rounded-xl border border-blue-200 shadow-sm overflow-hidden">
                    <div className="px-5 pt-5 pb-3 border-b border-slate-100 flex items-center justify-between gap-3">
                        <div>
                            <h2 className="text-sm font-bold text-slate-800 flex items-center gap-2">
                                <FileText className="w-4 h-4 text-blue-600" />
                                官网申报表
                                {(data.testDraft || latestFilledForm?.testDraft) && (
                                    <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-bold text-amber-700">
                                        测试草稿
                                    </span>
                                )}
                            </h2>
                            {latestFilledForm && (
                                <p className="mt-1 text-xs text-slate-500">
                                    {latestFilledForm.templateTitle}
                                    <span className="mx-2 text-slate-300">|</span>
                                    已填 {latestFilledForm.filledFieldsCount} 项，待补/待确认 {latestFilledForm.pendingFieldsCount} 项
                                </p>
                            )}
                        </div>
                    </div>
                    <div className="p-5 space-y-3">
                        {latestFilledForm?.message && (
                            <div className="rounded-lg border border-blue-100 bg-blue-50 px-4 py-3 text-sm text-blue-700">
                                {latestFilledForm.message}
                            </div>
                        )}
                        {latestFilledForm && (
                            <div className="grid gap-3 md:grid-cols-4">
                                <div className="rounded-xl border border-green-100 bg-green-50 p-4">
                                    <div className="text-xs font-bold text-green-700">已定位来源</div>
                                    <div className="mt-1 text-2xl font-black text-green-800">{evidenceFields.length}</div>
                                    <div className="mt-1 text-[11px] text-green-700">可反查材料或企业画像</div>
                                </div>
                                <div className="rounded-xl border border-amber-100 bg-amber-50 p-4">
                                    <div className="text-xs font-bold text-amber-700">待用户确认</div>
                                    <div className="mt-1 text-2xl font-black text-amber-800">{pendingConfirmRows.length}</div>
                                    <div className="mt-1 text-[11px] text-amber-700">低置信度或候选值字段</div>
                                </div>
                                <div className="rounded-xl border border-blue-100 bg-blue-50 p-4">
                                    <div className="text-xs font-bold text-blue-700">成品版申报表</div>
                                    <div className="mt-1 text-sm font-black text-blue-800">{cloudFile ? '已生成' : submitFile ? '有底稿' : '待生成'}</div>
                                    <div className="mt-1 text-[11px] text-blue-700">按企业服务云导出结构整理</div>
                                </div>
                                <div className="rounded-xl border border-purple-100 bg-purple-50 p-4">
                                    <div className="text-xs font-bold text-purple-700">核查版/报告</div>
                                    <div className="mt-1 text-sm font-black text-purple-800">{reviewFile || reportFile ? '可下载' : '待生成'}</div>
                                    <div className="mt-1 text-[11px] text-purple-700">用于逐项核查来源</div>
                                </div>
                            </div>
                        )}
                        {officialFormFiles.map((file) => (
                            <div key={file.fileId} className="flex flex-col gap-3 rounded-xl border border-slate-100 bg-slate-50 p-4 sm:flex-row sm:items-center sm:justify-between">
                                <div className="min-w-0">
                                    <div className="truncate text-sm font-bold text-slate-800">{file.name}</div>
                                    <div className="mt-1 text-xs text-slate-500">
                                        {generatedFileDescription(file)}
                                    </div>
                                </div>
                                <button
                                    onClick={() => ApplicationService.downloadGeneratedFile({
                                        name: file.name,
                                        file_id: file.fileId,
                                        file_type: file.fileType,
                                        download_url: file.downloadUrl,
                                        local_path: file.localPath,
                                        variant: file.variant,
                                    })}
                                    className="flex items-center justify-center gap-1.5 rounded-lg bg-blue-600 px-3 py-2 text-xs font-bold text-white transition-colors hover:bg-blue-700"
                                >
                                    <Download className="w-3.5 h-3.5" />
                                    下载{generatedFileLabel(file)}
                                </button>
                            </div>
                        ))}

                        {latestFilledForm && (
                            <div className="space-y-4 pt-2">
                                <div className="rounded-xl border border-slate-100 bg-slate-50 p-4">
                                    <div className="flex flex-wrap items-center justify-between gap-3">
                                        <div>
                                            <h3 className="text-sm font-bold text-slate-800 flex items-center gap-2">
                                                <Sparkles className="w-4 h-4 text-purple-500" />
                                                多智能体执行过程
                                            </h3>
                                            <p className="mt-1 text-xs text-slate-500">
                                                模式：{latestFilledForm.agentMode || '未记录'}
                                                {typeof latestFilledForm.confidence === 'number' && (
                                                    <span className="ml-2">平均置信度：{Math.round(latestFilledForm.confidence * 100)}%</span>
                                                )}
                                            </p>
                                        </div>
                                        <div className="flex flex-wrap gap-2 text-[11px] font-bold">
                                            <span className="rounded-full bg-green-50 px-2 py-1 text-green-700">有证据字段 {evidenceFields.length}</span>
                                            <span className="rounded-full bg-blue-50 px-2 py-1 text-blue-700">图片字段 {imageRows.length}</span>
                                            <span className="rounded-full bg-amber-50 px-2 py-1 text-amber-700">待确认 {pendingConfirmRows.length}</span>
                                            <span className="rounded-full bg-orange-50 px-2 py-1 text-orange-700">待补 {missingPlaceholderRows.length}</span>
                                        </div>
                                    </div>

                                    {latestFilledForm.llmError && (
                                        <div className="mt-3 rounded-lg border border-amber-100 bg-amber-50 px-3 py-2 text-xs font-semibold text-amber-700">
                                            {latestFilledForm.llmError}
                                        </div>
                                    )}

                                    {agentRows.length > 0 && (
                                        <div className="mt-4 grid gap-3 md:grid-cols-2">
                                            {agentRows.map((agent, idx) => (
                                                <div key={`${agent.name}-${idx}`} className="rounded-lg border border-white bg-white p-3 shadow-sm">
                                                    <div className="flex items-center justify-between gap-2">
                                                        <span className="text-xs font-bold text-slate-800">{agent.name}</span>
                                                        <span className={`rounded-full border px-2 py-0.5 text-[11px] font-bold ${agentStatusClass(agent.status)}`}>
                                                            {agentStatusLabel(agent.status)}
                                                        </span>
                                                    </div>
                                                    {agent.summary && (
                                                        <div className="mt-2 line-clamp-2 text-xs text-slate-500">{agent.summary}</div>
                                                    )}
                                                </div>
                                            ))}
                                        </div>
                                    )}
                                </div>

                                {previousFilledForm && (
                                    <div className="rounded-xl border border-blue-100 bg-blue-50/40 p-4">
                                        <div className="flex flex-wrap items-start justify-between gap-3">
                                            <div>
                                                <h3 className="text-sm font-bold text-blue-900">本次生成变化</h3>
                                                <p className="mt-1 text-xs font-semibold leading-relaxed text-blue-700">
                                                    对比上一版智能填表结果，帮助你确认哪些字段被新增、覆盖或移除。
                                                </p>
                                            </div>
                                            <div className="flex flex-wrap gap-2 text-[11px] font-black">
                                                <span className="rounded-full bg-green-50 px-2 py-1 text-green-700">
                                                    新增 {generationDiff.filter((item) => item.kind === 'added').length}
                                                </span>
                                                <span className="rounded-full bg-blue-50 px-2 py-1 text-blue-700">
                                                    变化 {generationDiff.filter((item) => item.kind === 'changed').length}
                                                </span>
                                                <span className="rounded-full bg-slate-100 px-2 py-1 text-slate-700">
                                                    移除 {generationDiff.filter((item) => item.kind === 'removed').length}
                                                </span>
                                            </div>
                                        </div>
                                        <div className="mt-3 space-y-2">
                                            {generationDiff.length > 0 ? (
                                                generationDiff.slice(0, 8).map((item, idx) => (
                                                    <div key={`${item.kind}-${item.label}-${idx}`} className="rounded-lg border border-white bg-white p-3">
                                                        <div className="flex flex-wrap items-center justify-between gap-2">
                                                            <div className="text-xs font-black text-slate-900">{item.label}</div>
                                                            <span className={`rounded-full border px-2 py-0.5 text-[11px] font-black ${diffKindClass(item.kind)}`}>
                                                                {diffKindLabel(item.kind)}
                                                            </span>
                                                        </div>
                                                        {item.kind === 'changed' ? (
                                                            <div className="mt-2 grid gap-2 text-[11px] leading-relaxed md:grid-cols-2">
                                                                <div className="rounded-md bg-slate-50 px-2 py-1 text-slate-600">
                                                                    <span className="font-bold">上一版：</span>{diffFieldSummary(item.before)}
                                                                </div>
                                                                <div className="rounded-md bg-blue-50 px-2 py-1 text-blue-700">
                                                                    <span className="font-bold">本次：</span>{diffFieldSummary(item.after)}
                                                                </div>
                                                            </div>
                                                        ) : (
                                                            <div className="mt-2 text-[11px] leading-relaxed text-slate-600">
                                                                {item.kind === 'added'
                                                                    ? `本次新增：${diffFieldSummary(item.after)}`
                                                                    : `上一版存在，本次未写入：${diffFieldSummary(item.before)}`}
                                                            </div>
                                                        )}
                                                    </div>
                                                ))
                                            ) : (
                                                <div className="rounded-lg bg-white px-3 py-2 text-xs font-semibold text-slate-500">
                                                    本次与上一版字段结果一致。
                                                </div>
                                            )}
                                            {generationDiff.length > 8 && (
                                                <div className="text-xs font-semibold text-blue-700">
                                                    还有 {generationDiff.length - 8} 项变化，请下载证据报告查看完整明细。
                                                </div>
                                            )}
                                        </div>
                                    </div>
                                )}

                                {batchRows.length > 0 && (
                                    <div className="rounded-xl border border-slate-100 bg-white p-4">
                                        <h3 className="text-sm font-bold text-slate-800">章节批次结果</h3>
                                        <div className="mt-3 grid gap-2 md:grid-cols-2">
                                            {batchRows.slice(0, 8).map((batch, idx) => (
                                                <div key={`${batch.batchName}-${idx}`} className="rounded-lg border border-slate-100 bg-slate-50 p-3">
                                                    <div className="flex items-center justify-between gap-2">
                                                        <span className="text-xs font-bold text-slate-800">{batch.batchName}</span>
                                                        <span className={`rounded-full border px-2 py-0.5 text-[11px] font-bold ${agentStatusClass(batch.status)}`}>
                                                            {agentStatusLabel(batch.status)}
                                                        </span>
                                                    </div>
                                                    <div className="mt-1 text-[11px] text-slate-500">
                                                        字段 {batch.fieldCount ?? 0} 项{batch.summary ? `｜${batch.summary}` : ''}
                                                    </div>
                                                    {!!batch.risks?.length && (
                                                        <div className="mt-1 line-clamp-1 text-[11px] font-semibold text-amber-700">
                                                            {batch.risks[0]}
                                                        </div>
                                                    )}
                                                </div>
                                            ))}
                                        </div>
                                    </div>
                                )}

                                {(evidenceFields.length > 0 || placeholderRows.length > 0) && (
                                    <div className="grid gap-4 lg:grid-cols-2">
                                        <div className="rounded-xl border border-green-100 bg-green-50/40 p-4">
                                            <h3 className="text-sm font-bold text-green-800">已填字段与证据</h3>
                                            <div className="mt-3 space-y-2">
                                                {evidenceFields.length > 0
                                                    ? evidenceFields.map((field, idx) => renderFieldTrace(field, idx))
                                                    : <div className="text-xs text-slate-500">暂无来自材料或画像的字段证据。</div>}
                                            </div>
                                        </div>
                                        <div className="rounded-xl border border-amber-100 bg-amber-50/40 p-4">
                                            <h3 className="text-sm font-bold text-amber-800">待补充/待确认</h3>
                                            <p className="mt-1 text-[11px] font-semibold leading-relaxed text-amber-700">
                                                点击确认后会写入字段反馈，重新智能填表时会优先参考你的判断。
                                            </p>
                                            <div className="mt-3 space-y-2">
                                                {placeholderRows.slice(0, 8).map((field, idx) => renderFieldTrace(field, idx, true))}
                                                {placeholderRows.length > 8 && (
                                                    <div className="text-xs font-semibold text-amber-700">
                                                        还有 {placeholderRows.length - 8} 项待补充，请下载报告查看完整列表。
                                                    </div>
                                                )}
                                                {!placeholderRows.length && (
                                                    <div className="text-xs text-slate-500">暂无待补充字段。</div>
                                                )}
                                            </div>
                                        </div>
                                    </div>
                                )}
                            </div>
                        )}
                    </div>
                </div>
            )}

            {data.generatedDocuments && data.generatedDocuments.length > 0 && (
                <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
                    <div className="px-5 pt-5 pb-3 border-b border-slate-100 flex items-center justify-between">
                        <h2 className="text-sm font-bold text-slate-700 flex items-center gap-2">
                            <Sparkles className="w-4 h-4 text-blue-500" />
                            AI 生成申报材料
                        </h2>
                        <button
                            onClick={() => {
                                if (data.applicationId) {
                                    ApplicationService.exportDocx(data.applicationId);
                                }
                            }}
                            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 transition-colors"
                        >
                            <Download className="w-3.5 h-3.5" />
                            导出全部 Word
                        </button>
                    </div>
                    <div className="p-5 space-y-4">
                        {data.generatedDocuments.map((doc, idx) => (
                            <div key={`${doc.name}-${idx}`} className="rounded-xl border border-slate-100 bg-slate-50 p-4">
                                <div className="flex items-center justify-between gap-3 mb-3">
                                    <h3 className="text-sm font-bold text-slate-800">{doc.name}</h3>
                                </div>
                                <pre className="whitespace-pre-wrap text-sm leading-7 text-slate-700 font-sans max-h-72 overflow-auto">
                                    {doc.content}
                                </pre>
                            </div>
                        ))}
                    </div>
                </div>
            )}

            {/* ===== 操作按钮 (未定稿时) ===== */}
            {!data.isFinalized && (
                <div className="flex items-center gap-3">
                    <button className="flex items-center gap-2 px-5 py-2.5 rounded-xl text-sm font-bold text-white bg-blue-600 hover:bg-blue-700 shadow-sm transition-colors">
                        <Sparkles className="w-4 h-4" />
                        生成申报材料包
                    </button>
                    <button className="flex items-center gap-2 px-5 py-2.5 rounded-xl text-sm font-bold text-purple-700 bg-purple-50 border border-purple-200 hover:bg-purple-100 transition-colors">
                        <Sparkles className="w-4 h-4" />
                        提交 AI 预审
                    </button>
                </div>
            )}

            {/* ===== AI 预审报告 ===== */}
            {data.preReviewReport && data.preReviewScore !== undefined && (
                <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
                    <div className="px-5 pt-5 pb-3 border-b border-slate-100 flex items-center justify-between">
                        <h2 className="text-sm font-bold text-slate-700 flex items-center gap-2">
                            <Sparkles className="w-4 h-4 text-purple-500" />
                            AI 预审报告
                        </h2>
                        <div className="flex items-center gap-2">
                            <span className="text-xs text-slate-400">预审评分</span>
                            <span className="text-2xl font-black" style={{
                                color: data.preReviewScore >= 85 ? '#38a169' : data.preReviewScore >= 70 ? '#d69e2e' : '#e53e3e',
                            }}>
                                {data.preReviewScore}<span className="text-sm font-bold">分</span>
                            </span>
                        </div>
                    </div>

                    <div className="p-5 space-y-5">
                        {/* Errors */}
                        {data.preReviewReport.errors.length > 0 && (
                            <div>
                                <div className="text-xs font-bold text-red-600 mb-2 flex items-center gap-1.5">
                                    <AlertCircle className="w-3.5 h-3.5" />
                                    错误（需修正）
                                </div>
                                <div className="space-y-2">
                                    {data.preReviewReport.errors.map((err, i) => (
                                        <div key={i} className="bg-red-50 border border-red-100 rounded-lg p-3.5 flex items-start justify-between gap-4">
                                            <span className="text-sm text-red-700">{i + 1}. {err}</span>
                                            <button className="shrink-0 text-xs font-semibold text-red-600 bg-white border border-red-200 px-3 py-1 rounded-lg hover:bg-red-50 transition-colors">
                                                一键修正
                                            </button>
                                        </div>
                                    ))}
                                </div>
                            </div>
                        )}

                        {/* Warnings */}
                        {data.preReviewReport.warnings.length > 0 && (
                            <div>
                                <div className="text-xs font-bold text-amber-600 mb-2 flex items-center gap-1.5">
                                    <AlertTriangle className="w-3.5 h-3.5" />
                                    警告（建议优化）
                                </div>
                                <div className="space-y-2">
                                    {data.preReviewReport.warnings.map((warn, i) => (
                                        <div key={i} className="bg-amber-50 border border-amber-100 rounded-lg p-3.5">
                                            <span className="text-sm text-amber-700">{i + 1}. {warn}</span>
                                        </div>
                                    ))}
                                </div>
                            </div>
                        )}

                        {/* Suggestions */}
                        {data.preReviewReport.suggestions.length > 0 && (
                            <div>
                                <div className="text-xs font-bold text-blue-600 mb-2 flex items-center gap-1.5">
                                    <Lightbulb className="w-3.5 h-3.5" />
                                    建议（可提升通过率）
                                </div>
                                <div className="space-y-2">
                                    {data.preReviewReport.suggestions.map((sug, i) => (
                                        <div key={i} className="bg-blue-50 border border-blue-100 rounded-lg p-3.5">
                                            <span className="text-sm text-blue-700">{i + 1}. {sug}</span>
                                        </div>
                                    ))}
                                </div>
                            </div>
                        )}

                        {/* Actions */}
                        {!data.isFinalized && (
                            <div className="flex items-center gap-3 pt-3 border-t border-slate-100">
                                <button className="flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 shadow-sm transition-colors">
                                    <Edit3 className="w-3.5 h-3.5" />
                                    在线编辑修改
                                </button>
                                <button className="flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-bold text-slate-700 bg-white border border-slate-200 hover:bg-slate-50 transition-colors">
                                    <RefreshCw className="w-3.5 h-3.5" />
                                    重新 AI 预审
                                </button>
                                <button className="flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-bold text-purple-700 bg-purple-50 border border-purple-200 hover:bg-purple-100 transition-colors">
                                    <UsersIcon className="w-3.5 h-3.5" />
                                    提交人工专家预审
                                </button>
                            </div>
                        )}
                    </div>
                </div>
            )}

            {/* ===== 材料已定稿 ===== */}
            {data.isFinalized && (
                <div className="bg-green-50 border border-green-200 rounded-xl overflow-hidden">
                    <div className="p-5">
                        <div className="flex items-center justify-between mb-4">
                            <h2 className="text-lg font-bold text-green-800 flex items-center gap-2">
                                <CheckCircle2 className="w-5 h-5" />
                                材料已定稿
                            </h2>
                            {data.finalScore !== undefined && (
                                <div className="text-right">
                                    <div className="text-xs text-green-600">最终预审评分</div>
                                    <div className="text-2xl font-black text-green-700">
                                        {data.finalScore}<span className="text-sm">分</span>
                                    </div>
                                </div>
                            )}
                        </div>

                        <p className="text-sm text-green-700 mb-4">所有错误已修正，材料质量良好。</p>

                        {data.redirectUrl && (
                            <div className="bg-white rounded-lg border border-green-200 p-4 mb-4">
                                <p className="text-sm text-green-800 mb-1">请前往官方申报平台完成申报：</p>
                                <div className="flex items-center gap-2 text-blue-600">
                                    <ExternalLink className="w-4 h-4" />
                                    <a href={data.redirectUrl} target="_blank" rel="noreferrer" className="text-sm font-semibold underline hover:text-blue-800 transition-colors">
                                        {data.redirectLabel || data.redirectUrl}
                                    </a>
                                </div>
                            </div>
                        )}

                        <div className="flex items-center gap-3 mb-4">
                            <button className="flex items-center gap-2 px-5 py-2.5 rounded-xl text-sm font-bold text-white bg-blue-600 hover:bg-blue-700 shadow-sm transition-colors">
                                <Download className="w-4 h-4" />
                                下载材料包（ZIP）
                            </button>
                            {data.redirectUrl && (
                                <button
                                    onClick={() => window.open(data.redirectUrl, '_blank')}
                                    className="flex items-center gap-2 px-5 py-2.5 rounded-xl text-sm font-bold text-green-700 bg-white border border-green-300 hover:bg-green-50 shadow-sm transition-colors"
                                >
                                    <ExternalLink className="w-4 h-4" />
                                    前往申报平台 ↗
                                </button>
                            )}
                        </div>

                        {/* Incentive */}
                        <div className="flex items-center gap-2 bg-amber-50 border border-amber-200 rounded-lg p-3">
                            <Star className="w-4 h-4 text-amber-500 fill-amber-500 shrink-0" />
                            <span className="text-xs text-amber-700 font-medium">
                                前往申报平台后，请及时反馈审核结果，可获得 <strong>50 积分</strong> 奖励
                            </span>
                        </div>
                    </div>
                </div>
            )}

            {/* Bookmark */}
            <div className="flex justify-center pt-4">
                <button className="flex items-center gap-2 text-sm text-slate-400 hover:text-blue-600 transition-colors">
                    <Bookmark className="w-4 h-4" />
                    收藏政策
                </button>
            </div>
        </div>
    );
}
