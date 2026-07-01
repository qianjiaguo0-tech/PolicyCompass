import { useRef, useState, useEffect } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import {
    ChevronLeft,
    Sparkles,
    Calendar,
    Building2,
    Clock,
    AlertCircle,
    Target,
    CheckCircle2,
    XCircle,
    Ban,
    ArrowDownToLine,
    Star,
    ArrowRight,
    ArrowDown,
    Upload,
    ExternalLink,
    FileText,
    Download,
    Wand2
} from 'lucide-react';

import { PolicyService } from '../../services/policyService';
import {
    ApplicationService,
    type ApplicationFormAnalyzeResult,
    type ApplicationFormFillResult,
    type BatchMaterialRouteCandidate,
    type BatchMaterialRouteItem,
    type BatchMaterialRouteResult,
    type GeneratedApplicationFile,
} from '../../services/applicationService';
import type { MaterialTemplateItem, PolicyAttachment, PolicyDetail } from '../../types/policy';
import type { MaterialDetailData, MaterialItem } from '../../types/application';

const PROCESSING_REVIEW_STATUSES = new Set(['reviewing', 'ocr_processing']);
const isProcessingReviewStatus = (status?: string | null) => !!status && PROCESSING_REVIEW_STATUSES.has(status);
const REVIEW_POLL_INTERVAL_MS = 5000;

const getStringField = (value: Record<string, unknown> | undefined, key: string) => {
    const field = value?.[key];
    return typeof field === 'string' ? field : undefined;
};

const formatAttachmentSize = (bytes?: number) => {
    if (!bytes || bytes <= 0) return '';
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
};

const getAttachmentExtension = (attachment: PolicyAttachment) => {
    const value = attachment.fileName || attachment.localPath || attachment.url || attachment.title || '';
    const match = String(value).toLowerCase().match(/\.([a-z0-9]+)(?:\?|#|$)/);
    return match?.[1] || '';
};

const attachmentStatusMeta = (attachment: PolicyAttachment) => {
    const extension = getAttachmentExtension(attachment);

    if (attachment.downloaded === false || attachment.formatStatus === 'download_failed') {
        return {
            label: '下载失败',
            className: 'bg-red-50 text-red-600',
            Icon: AlertCircle,
        };
    }

    if (attachment.formatStatus === 'html_response' || attachment.formatStatus === 'empty_file') {
        return {
            label: '异常内容',
            className: 'bg-red-50 text-red-600',
            Icon: AlertCircle,
        };
    }

    if (attachment.needsConversion || attachment.formatStatus === 'legacy_office') {
        return {
            label: '老版 Office',
            className: 'bg-amber-50 text-amber-700',
            Icon: AlertCircle,
        };
    }

    if (!attachment.formatStatus && ['doc', 'xls', 'wps', 'et'].includes(extension)) {
        return {
            label: '老版 Office',
            className: 'bg-amber-50 text-amber-700',
            Icon: AlertCircle,
        };
    }

    if (attachment.formatStatus === 'extension_mismatch' || attachment.formatStatus === 'unknown') {
        return {
            label: '待复核',
            className: 'bg-amber-50 text-amber-700',
            Icon: AlertCircle,
        };
    }

    if (attachment.formatValid) {
        return {
            label: '格式正常',
            className: 'bg-green-50 text-green-600',
            Icon: CheckCircle2,
        };
    }

    if (attachment.downloaded) {
        return {
            label: '已下载',
            className: 'bg-slate-100 text-slate-600',
            Icon: CheckCircle2,
        };
    }

    return {
        label: '官网附件',
        className: 'bg-slate-100 text-slate-600',
        Icon: FileText,
    };
};

const attachmentConversionMeta = (attachment: PolicyAttachment) => {
    if (attachment.conversionStatus === 'converted' || attachment.conversionStatus === 'already_converted') {
        return {
            label: attachment.conversionStatus === 'already_converted' ? '已转换' : '转换完成',
            className: 'bg-green-50 text-green-600',
            Icon: CheckCircle2,
        };
    }

    if (attachment.conversionStatus === 'failed') {
        return {
            label: '转换失败',
            className: 'bg-red-50 text-red-600',
            Icon: AlertCircle,
        };
    }

    if (attachment.conversionStatus === 'skipped_no_converter') {
        return {
            label: '缺转换器',
            className: 'bg-amber-50 text-amber-700',
            Icon: AlertCircle,
        };
    }

    if (attachment.conversionStatus === 'dry_run') {
        return {
            label: '转换预演',
            className: 'bg-slate-100 text-slate-600',
            Icon: FileText,
        };
    }

    if (attachment.needsConversion || ['doc', 'xls', 'wps', 'et'].includes(getAttachmentExtension(attachment))) {
        return {
            label: '待转换',
            className: 'bg-amber-50 text-amber-700',
            Icon: AlertCircle,
        };
    }

    return null;
};

const attachmentRoleLabel = (role?: string) => {
    const labels: Record<string, string> = {
        application_form: '申报表格',
        summary_table: '汇总表',
        commitment_letter: '承诺书',
        material_checklist: '材料清单',
        application_guide: '申报指南',
        policy_document: '政策原文',
        other: '其他附件',
    };
    return labels[role || 'other'] || '其他附件';
};

const getAttachmentKey = (attachment: PolicyAttachment, idx: number) => (
    attachment.url || attachment.localPath || attachment.fileName || attachment.title || `attachment-${idx}`
);

const formatJsonPreview = (value?: unknown) => {
    if (!value || typeof value !== 'object') return '';
    try {
        return JSON.stringify(value, null, 2);
    } catch {
        return '';
    }
};

type GeneratedFileLike = {
    name: string;
    file_id?: string;
    fileId?: string;
    file_type?: string;
    fileType?: string;
    download_url?: string;
    downloadUrl?: string;
    local_path?: string | null;
    localPath?: string | null;
    variant?: string | null;
};

const generatedFileVariant = (file?: GeneratedFileLike): string => {
    const explicit = String(file?.variant || '').toLowerCase();
    if (explicit) return explicit;
    const key = `${file?.name || ''} ${file?.file_id || file?.fileId || ''}`.toLowerCase();
    const fileType = String(file?.file_type || file?.fileType || '').toLowerCase();
    if (key.includes('_agent_cloud')) return 'cloud';
    if (key.includes('_agent_report') || key.includes('_agent_filled_report') || (key.includes('_agent_') && fileType === 'json')) return 'report';
    if (key.includes('_agent_submit')) return 'submit';
    if (key.includes('_agent_appendix')) return 'appendix';
    if (key.includes('_agent_review') || key.includes('_agent_filled')) return 'review';
    return '';
};

const generatedFileLabel = (file: GeneratedFileLike): string => {
    const variant = generatedFileVariant(file);
    const fileType = String(file.file_type || file.fileType || '').toLowerCase();
    if (variant === 'cloud') return '成品版申报表';
    if (variant === 'submit') return '可提交版申报表';
    if (variant === 'review') return '审查版申报表';
    if (variant === 'appendix') return '佐证附件包';
    if (variant === 'report') return '填报证据报告';
    return fileType === 'json' ? '填报报告' : '申报表文件';
};

const generatedFileDescription = (file: GeneratedFileLike): string => {
    const variant = generatedFileVariant(file);
    const fileType = String(file.file_type || file.fileType || '').toLowerCase();
    if (variant === 'cloud') return '按企业服务云导出版结构整理，包含正文和佐证材料清单，优先下载核查。';
    if (variant === 'submit') return '只写入有明确来源、可直接采信的字段，适合作为提交前底稿。';
    if (variant === 'review') return '包含待确认候选值和复核提示，适合内部核查，不作为直接提交版本。';
    if (variant === 'appendix') return '从申报表正文剥离出的图片、来源说明和复核提示，供人工核对。';
    if (variant === 'report') return '逐项列出字段来源、证据、缺口和待确认原因。';
    return fileType === 'json' ? '填报过程与字段来源报告。' : '生成的申报表文件。';
};

const generatedFileRank = (file: GeneratedFileLike): number => {
    const variant = generatedFileVariant(file);
    if (variant === 'cloud') return 0;
    if (variant === 'submit') return 1;
    if (variant === 'review') return 2;
    if (variant === 'appendix') return 3;
    if (variant === 'report') return 4;
    return 9;
};

const sortGeneratedFiles = (files: GeneratedFileLike[]): GeneratedFileLike[] => (
    [...files].sort((a, b) => generatedFileRank(a) - generatedFileRank(b))
);

const toGeneratedApplicationFile = (file: GeneratedFileLike): GeneratedApplicationFile => ({
    name: file.name,
    file_id: String(file.file_id || file.fileId || file.name),
    file_type: String(file.file_type || file.fileType || '').toLowerCase(),
    download_url: String(file.download_url || file.downloadUrl || ''),
    local_path: file.local_path ?? file.localPath,
    variant: file.variant,
});

const rawFieldLabel = (row: Record<string, unknown>, fallback: string): string => (
    String(row.field_label || row.raw_label || row.target_label || row.label || fallback)
);

type LocalOfficialMaterialUpload = {
    materialId: string;
    fileName: string;
    materialIds?: string[];
    fileNames?: string[];
    uploadedCount?: number;
    reviewStatus?: string;
    parseStatus?: string;
    parseMessage?: string;
    ocrStatus?: string;
    reviewReason?: string;
};

const formatUploadedFileSummary = (fileNames?: string[], fallback?: string) => {
    const names = (fileNames || []).filter(Boolean);
    if (names.length > 1) return `${names[0]} 等 ${names.length} 个文件`;
    return names[0] || fallback || '';
};

const selectRepresentativeMaterial = (materials: MaterialItem[]) => (
    materials.find((item) => isProcessingReviewStatus(item.reviewStatus))
    || materials.find((item) => item.reviewStatus === 'passed')
    || materials[0]
);

const localUploadFromMaterials = (materials: MaterialItem[], fallbackName = ''): LocalOfficialMaterialUpload => {
    const primary = selectRepresentativeMaterial(materials);
    const fileNames = materials.map((item) => item.name).filter(Boolean);
    const extracted = primary?.extractedData || {};
    const detail = primary?.reviewDetail || {};
    return {
        materialId: primary?.id || '',
        fileName: formatUploadedFileSummary(fileNames, fallbackName || primary?.name),
        materialIds: materials.map((item) => item.id).filter(Boolean),
        fileNames,
        uploadedCount: materials.length,
        reviewStatus: primary?.reviewStatus,
        parseStatus: typeof extracted.parse_status === 'string' ? extracted.parse_status : undefined,
        parseMessage: typeof extracted.parse_message === 'string' ? extracted.parse_message : undefined,
        ocrStatus: typeof extracted.ocr_status === 'string' ? extracted.ocr_status : undefined,
        reviewReason: typeof detail.reason === 'string' ? detail.reason : undefined,
    };
};

export default function PolicyDetailPage() {
    const { id } = useParams();
    const navigate = useNavigate();
    const [policy, setPolicy] = useState<PolicyDetail | null>(null);
    const [generatedApplicationId, setGeneratedApplicationId] = useState<string | null>(null);
    const [generatedApplicationDetail, setGeneratedApplicationDetail] = useState<MaterialDetailData | null>(null);
    const [isLoading, setIsLoading] = useState(true);
    const [isGeneratingMaterial, setIsGeneratingMaterial] = useState(false);
    const [uploadingConditionIndex, setUploadingConditionIndex] = useState<number | null>(null);
    const [uploadingMaterialTarget, setUploadingMaterialTarget] = useState<MaterialTemplateItem | null>(null);
    const [isBatchUploadingMaterials, setIsBatchUploadingMaterials] = useState(false);
    const [batchMaterialRouteResult, setBatchMaterialRouteResult] = useState<BatchMaterialRouteResult | null>(null);
    const [reviewingConditions, setReviewingConditions] = useState<Record<number, { materialId: string; status: string }>>({});
    const [reviewingMaterials, setReviewingMaterials] = useState<Record<string, { materialId: string; status: string }>>({});
    const [uploadedOfficialMaterials, setUploadedOfficialMaterials] = useState<Record<string, LocalOfficialMaterialUpload>>({});
    const [fillingAttachmentKey, setFillingAttachmentKey] = useState<string | null>(null);
    const [downloadingAttachmentKey, setDownloadingAttachmentKey] = useState<string | null>(null);
    const [analyzingAttachmentKey, setAnalyzingAttachmentKey] = useState<string | null>(null);
    const [filledFormResults, setFilledFormResults] = useState<Record<string, ApplicationFormFillResult>>({});
    const [formAnalysisResults, setFormAnalysisResults] = useState<Record<string, ApplicationFormAnalyzeResult>>({});
    const [viewingMaterial, setViewingMaterial] = useState<MaterialItem | null>(null);
    const [viewingMaterialFileUrl, setViewingMaterialFileUrl] = useState<string | null>(null);
    const [viewingMaterialFileContentType, setViewingMaterialFileContentType] = useState('');
    const [viewingMaterialLoadingId, setViewingMaterialLoadingId] = useState<string | null>(null);
    const fileInputRef = useRef<HTMLInputElement | null>(null);
    const batchFileInputRef = useRef<HTMLInputElement | null>(null);
    const activeOfficialPollsRef = useRef<Set<string>>(new Set());
    const viewingMaterialFileUrlRef = useRef<string | null>(null);

    const setOriginalMaterialFile = (url: string | null, contentType = '') => {
        if (viewingMaterialFileUrlRef.current) {
            URL.revokeObjectURL(viewingMaterialFileUrlRef.current);
        }
        viewingMaterialFileUrlRef.current = url;
        setViewingMaterialFileUrl(url);
        setViewingMaterialFileContentType(contentType);
    };

    const closeViewingMaterial = () => {
        setViewingMaterial(null);
        setOriginalMaterialFile(null);
    };

    useEffect(() => () => {
        if (viewingMaterialFileUrlRef.current) {
            URL.revokeObjectURL(viewingMaterialFileUrlRef.current);
        }
    }, []);

    const reloadPolicy = async (options?: { refreshMatch?: boolean }) => {
        const data = await PolicyService.getPolicyDetail(id || 'p1', options);
        setPolicy(data);
    };

    const reloadGeneratedApplication = async (policyId: string) => {
        try {
            const generatedApp = await ApplicationService.getGeneratedApplicationForPolicy(policyId);
            const appId = generatedApp?.id || null;
            setGeneratedApplicationId(appId);
            if (appId) {
                try {
                    const detail = await ApplicationService.getMaterialDetail(appId);
                    setGeneratedApplicationDetail(detail);
                } catch (detailError) {
                    console.error('Failed to load generated application detail:', detailError);
                    setGeneratedApplicationDetail(null);
                }
            } else {
                setGeneratedApplicationDetail(null);
            }
        } catch (error) {
            console.error('Failed to load generated application:', error);
            setGeneratedApplicationId(null);
            setGeneratedApplicationDetail(null);
        }
    };

    useEffect(() => {
        const fetchPolicy = async () => {
            try {
                // If ID is completely missing, defaults to p1 inside the service layer
                await reloadPolicy();
                await reloadGeneratedApplication(id || 'p1');
            } catch (error) {
                console.error("Failed to load policy:", error);
            } finally {
                setIsLoading(false);
            }
        };

        fetchPolicy();
    }, [id]);

    useEffect(() => {
        if (!policy) return;
        const activeMaterials = (policy.materialTemplates || []).filter(
            item => item.uploadedMaterialId
                && isProcessingReviewStatus(item.reviewStatus),
        );
        if (!activeMaterials.length) return;

        activeMaterials.forEach((item) => {
            const materialId = item.uploadedMaterialId as string;
            const pollKey = `${item.id}:${materialId}`;
            if (activeOfficialPollsRef.current.has(pollKey)) return;
            activeOfficialPollsRef.current.add(pollKey);
            setReviewingMaterials(prev => ({
                ...prev,
                [item.id]: { materialId, status: item.reviewStatus || 'ocr_processing' },
            }));

            const run = async () => {
                try {
                    for (let i = 0; i < 180; i++) {
                        await new Promise(resolve => setTimeout(resolve, REVIEW_POLL_INTERVAL_MS));
                        const status = await ApplicationService.getMaterialReviewStatus(materialId);
                        if (isProcessingReviewStatus(status.reviewStatus)) {
                            setReviewingMaterials(prev => ({
                                ...prev,
                                [item.id]: { materialId, status: status.reviewStatus },
                            }));
                            continue;
                        }

                        const detail = status.reviewDetail as Record<string, unknown> | undefined;
                        const extracted = status.extractedData;
                        applyOfficialMaterialUpload(item.id, {
                            materialId,
                            fileName: status.fileName,
                            reviewStatus: status.reviewStatus,
                            parseStatus: getStringField(detail, 'parse_status') || getStringField(extracted, 'parse_status'),
                            parseMessage: getStringField(detail, 'parse_message') || getStringField(extracted, 'parse_message'),
                            ocrStatus: getStringField(detail, 'ocr_status') || getStringField(extracted, 'ocr_status'),
                            reviewReason: getStringField(detail, 'reason') || getStringField(extracted, 'parse_message'),
                        });
                        setReviewingMaterials(prev => {
                            const next = { ...prev };
                            delete next[item.id];
                            return next;
                        });
                        await reloadPolicy({ refreshMatch: true });
                        clearOfficialMaterialUploadOverride(item.id);
                        return;
                    }
                    const timeoutMessage = 'OCR处理超时，后台任务可能被服务重载中断，请点击重新核验。';
                    applyOfficialMaterialUpload(item.id, {
                        materialId,
                        fileName: item.uploadedFileName || item.name,
                        reviewStatus: 'failed',
                        parseStatus: 'needs_ocr',
                        parseMessage: timeoutMessage,
                        ocrStatus: 'failed',
                        reviewReason: timeoutMessage,
                    });
                    setReviewingMaterials(prev => {
                        const next = { ...prev };
                        delete next[item.id];
                        return next;
                    });
                } catch {
                    // Leave current policy state visible; user can refresh or retry from the material row.
                } finally {
                    activeOfficialPollsRef.current.delete(pollKey);
                }
            };

            run();
        });
    }, [policy]);

    if (isLoading) {
        return (
            <div className="space-y-6 max-w-5xl mx-auto pb-12 animate-pulse mt-8">
                {/* Header Skeleton */}
                <div className="bg-white rounded-2xl border border-slate-100 p-8">
                    <div className="h-6 w-1/4 bg-slate-200 rounded mb-4"></div>
                    <div className="h-10 w-3/4 bg-slate-200 rounded mb-6"></div>
                    <div className="flex gap-8">
                        <div className="h-4 w-32 bg-slate-100 rounded"></div>
                        <div className="h-4 w-40 bg-slate-100 rounded"></div>
                    </div>
                </div>
                {/* Body skeleton */}
                <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
                    <div className="lg:col-span-2 space-y-6">
                        <div className="bg-slate-50 h-64 rounded-2xl border border-slate-100"></div>
                        <div className="bg-slate-50 h-96 rounded-2xl border border-slate-100"></div>
                    </div>
                    <div className="space-y-6">
                        <div className="bg-slate-50 h-80 rounded-2xl border border-slate-100"></div>
                    </div>
                </div>
            </div>
        );
    }

    if (!policy) {
        return (
            <div className="flex flex-col items-center justify-center py-20 text-slate-500">
                <AlertCircle className="w-12 h-12 mb-4 text-slate-300" />
                <h2 className="text-xl font-bold mb-2">未找到该政策</h2>
                <p>该政策可能已被移除或地址错误</p>
                <button onClick={() => navigate(-1)} className="mt-6 px-6 py-2 bg-brand-tech text-white rounded-lg font-medium shadow-md hover:bg-brand-tech/90 transition-colors">
                    返回列表
                </button>
            </div>
        );
    }

    const openBlockerDetails = (focusId?: string) => {
        const suffix = focusId ? `?focus=${encodeURIComponent(focusId)}` : '';
        navigate(`/policy/${policy.id}/blockers${suffix}`);
    };
    const materialTemplates = policy.materialTemplates || [];
    const officialRequiredMaterials = materialTemplates.filter((m) => m.category === 'official_required');
    const officialConditionalMaterials = materialTemplates.filter((m) => m.category === 'official_conditional');
    const officialOptionalMaterials = materialTemplates.filter((m) => m.category === 'official_optional');
    const officialSupplementaryMaterials = materialTemplates.filter((m) => m.category === 'official_supplementary');
    const aiSupplementaryMaterials = materialTemplates.filter((m) => m.category === 'ai_supplementary');
    const getOfficialMaterialUpload = (item: MaterialTemplateItem): LocalOfficialMaterialUpload | undefined => {
        const localUpload = uploadedOfficialMaterials[item.id];
        if (localUpload) return localUpload;
        if (!item.uploadedFileName) return undefined;
        return {
            materialId: item.uploadedMaterialId || '',
            fileName: item.uploadedFileName,
            materialIds: item.uploadedMaterialIds,
            fileNames: item.uploadedFileNames,
            uploadedCount: item.uploadedFileCount,
            reviewStatus: item.reviewStatus,
            parseStatus: item.parseStatus,
            parseMessage: item.parseMessage,
            ocrStatus: item.ocrStatus,
            reviewReason: item.reviewReason,
        };
    };
    const applyOfficialMaterialUpload = (itemId: string, upload: LocalOfficialMaterialUpload) => {
        setUploadedOfficialMaterials(prev => ({
            ...prev,
            [itemId]: upload,
        }));
        setPolicy(current => {
            if (!current) return current;
            return {
                ...current,
                materialTemplates: (current.materialTemplates || []).map(item => item.id === itemId
                    ? {
                        ...item,
                        uploadedMaterialId: upload.materialId || item.uploadedMaterialId,
                        uploadedFileName: upload.fileName || item.uploadedFileName,
                        uploadedMaterialIds: upload.materialIds || item.uploadedMaterialIds,
                        uploadedFileNames: upload.fileNames || item.uploadedFileNames,
                        uploadedFileCount: upload.uploadedCount || item.uploadedFileCount,
                        reviewStatus: upload.reviewStatus,
                        parseStatus: upload.parseStatus,
                        parseMessage: upload.parseMessage,
                        ocrStatus: upload.ocrStatus,
                        reviewReason: upload.reviewReason,
                    }
                    : item),
            };
        });
    };
    const clearOfficialMaterialUploadOverride = (itemId: string) => {
        setUploadedOfficialMaterials(prev => {
            const next = { ...prev };
            delete next[itemId];
            return next;
        });
    };
    const primaryBlocker = policy.blockers[0];
    const missingRequiredEvidence = policy.conditions.required.filter((cond: any) => !cond.met);
    const isOfficialMaterialReady = (item: MaterialTemplateItem) => (
        item.status === 'ready' || getOfficialMaterialUpload(item)?.reviewStatus === 'passed'
    );
    const missingOfficialMaterials = officialRequiredMaterials.filter((m) => m.required !== false && !isOfficialMaterialReady(m));
    const generationBlockers = officialRequiredMaterials.length > 0 ? missingOfficialMaterials : missingRequiredEvidence;
    const generationBlockerNames = generationBlockers.map((item: any) => item.name || item.text || String(item));
    const canGenerateMaterial = generationBlockers.length === 0;
    const isTestGenerate = !canGenerateMaterial;
    const primaryBlockerText = missingOfficialMaterials.length
        ? `还有 ${missingOfficialMaterials.length} 项官方必交材料待补齐`
        : missingRequiredEvidence.length
        ? `还有 ${missingRequiredEvidence.length} 项申报条件待核验`
        : primaryBlocker?.text || primaryBlocker?.message || '暂无待解决卡点';
    const openMaterialUpload = (event: React.MouseEvent, index: number) => {
        event.stopPropagation();
        setUploadingConditionIndex(index);
        setUploadingMaterialTarget(null);
        fileInputRef.current?.click();
    };
    const openOfficialMaterialUpload = (event: React.MouseEvent, item: MaterialTemplateItem) => {
        event.stopPropagation();
        openOfficialMaterialSupplement(item);
    };
    const openOfficialMaterialSupplement = (item: MaterialTemplateItem) => {
        setUploadingConditionIndex(null);
        setUploadingMaterialTarget(item);
        fileInputRef.current?.click();
    };
    const openBatchRouteSupplementUpload = (item: BatchMaterialRouteItem) => {
        const template = materialTemplates.find((row) => row.id === item.materialTemplateId);
        if (!template) {
            window.alert('没有找到这个材料项，请先刷新页面后再补充上传。');
            return;
        }
        openOfficialMaterialSupplement(template);
    };
    const openBatchMaterialUpload = () => {
        if (!policy) return;
        batchFileInputRef.current?.click();
    };

    const applyBatchMatchedItems = (result: BatchMaterialRouteResult) => {
        result.items
            .filter((item) => item.routeStatus === 'matched' && item.materialTemplateId)
            .forEach((item) => {
                const templateId = item.materialTemplateId as string;
                applyOfficialMaterialUpload(templateId, {
                    materialId: item.materialId,
                    fileName: item.fileName,
                    materialIds: [item.materialId],
                    fileNames: [item.fileName],
                    uploadedCount: 1,
                    reviewStatus: item.reviewStatus,
                    reviewReason: item.reason,
                });
                if (isProcessingReviewStatus(item.reviewStatus)) {
                    setReviewingMaterials(prev => ({
                        ...prev,
                        [templateId]: { materialId: item.materialId, status: item.reviewStatus || 'reviewing' },
                    }));
                    pollOfficialMaterialReviewStatus(item.materialId, templateId);
                }
            });
    };

    const refreshBatchRouteCounts = (result: BatchMaterialRouteResult, items: BatchMaterialRouteItem[]): BatchMaterialRouteResult => ({
        ...result,
        items,
        autoMatchedCount: items.filter((item) => item.routeStatus === 'matched').length,
        needsConfirmCount: items.filter((item) => item.routeStatus === 'needs_confirm').length,
        unmatchedCount: items.filter((item) => item.routeStatus === 'unmatched').length,
    });

    const handleBatchMaterialFileChange = async (event: React.ChangeEvent<HTMLInputElement>) => {
        const files = Array.from(event.target.files || []);
        event.target.value = '';
        if (!files.length || !policy) return;
        setIsBatchUploadingMaterials(true);
        setBatchMaterialRouteResult(null);
        try {
            const result = await ApplicationService.batchAutoRoutePolicyMaterials(files, policy.id);
            setBatchMaterialRouteResult(result);
            applyBatchMatchedItems(result);
            await reloadPolicy({ refreshMatch: true });
        } catch (error: any) {
            const detail = error?.response?.data?.detail;
            window.alert(`批量上传识别失败：${typeof detail === 'string' ? detail : detail?.message || error?.message || '未知错误'}`);
        } finally {
            setIsBatchUploadingMaterials(false);
        }
    };

    const handleConfirmBatchMaterialRoute = async (
        item: BatchMaterialRouteItem,
        candidate: BatchMaterialRouteCandidate,
    ) => {
        if (!policy || !candidate.materialTemplateId) return;
        setReviewingMaterials(prev => ({
            ...prev,
            [candidate.materialTemplateId]: { materialId: item.materialId, status: 'reviewing' },
        }));
        try {
            const material = await ApplicationService.reReviewMaterial(item.materialId, policy.id, candidate.materialTemplateName, undefined, {
                materialTemplateId: candidate.materialTemplateId,
                materialTemplateName: candidate.materialTemplateName,
                materialTemplateCategory: candidate.materialTemplateCategory,
            });
            applyOfficialMaterialUpload(candidate.materialTemplateId, localUploadFromMaterials([material], candidate.materialTemplateName));
            setBatchMaterialRouteResult(prev => {
                if (!prev) return prev;
                const nextItems = prev.items.map((row) => row.materialId === item.materialId
                    ? {
                        ...row,
                        routeStatus: 'matched',
                        reviewStatus: material.reviewStatus,
                        materialTemplateId: candidate.materialTemplateId,
                        materialTemplateName: candidate.materialTemplateName,
                        materialTemplateCategory: candidate.materialTemplateCategory,
                        confidence: candidate.confidence,
                        reason: candidate.reason || row.reason,
                    }
                    : row);
                return refreshBatchRouteCounts(prev, nextItems);
            });
            if (isProcessingReviewStatus(material.reviewStatus)) {
                setReviewingMaterials(prev => ({
                    ...prev,
                    [candidate.materialTemplateId]: { materialId: material.id, status: material.reviewStatus || 'reviewing' },
                }));
                pollOfficialMaterialReviewStatus(material.id, candidate.materialTemplateId);
            } else {
                setReviewingMaterials(prev => {
                    const next = { ...prev };
                    delete next[candidate.materialTemplateId];
                    return next;
                });
                await reloadPolicy({ refreshMatch: true });
                clearOfficialMaterialUploadOverride(candidate.materialTemplateId);
            }
        } catch (error: any) {
            setReviewingMaterials(prev => {
                const next = { ...prev };
                delete next[candidate.materialTemplateId];
                return next;
            });
            const detail = error?.response?.data?.detail;
            window.alert(`确认归入失败：${typeof detail === 'string' ? detail : detail?.message || error?.message || '未知错误'}`);
        }
    };
    const pollReviewStatus = async (materialId: string, conditionIndex: number, maxRetries = 180) => {
        for (let i = 0; i < maxRetries; i++) {
            await new Promise(resolve => setTimeout(resolve, REVIEW_POLL_INTERVAL_MS));
            try {
                const status = await ApplicationService.getMaterialReviewStatus(materialId);
                if (isProcessingReviewStatus(status.reviewStatus)) {
                    setReviewingConditions(prev => ({
                        ...prev,
                        [conditionIndex]: { materialId, status: status.reviewStatus },
                    }));
                    continue;
                }

                const detail = status.reviewDetail as any;
                if (status.reviewStatus === 'passed') {
                    setPolicy((current) => {
                        if (!current) return current;
                        return {
                            ...current,
                            conditions: {
                                ...current.conditions,
                                required: current.conditions.required.map((item, idx) => idx === conditionIndex
                                    ? {
                                        ...item,
                                        met: true,
                                        passed: true,
                                        gap: `已上传材料核验通过${detail?.material_name ? `：${detail.material_name}` : ''}`,
                                        evidenceReview: detail,
                                    }
                                    : item),
                            },
                        };
                    });
                } else if (status.reviewStatus === 'failed') {
                    const reason = detail?.reason || '材料证据不足';
                    const missing = Array.isArray(detail?.missing) && detail.missing.length
                        ? `\n缺失项：${detail.missing.join('、')}`
                        : '';
                    window.alert(`材料核验未通过\n\n原因：${reason}${missing}`);
                }
                setReviewingConditions(prev => {
                    const next = { ...prev };
                    delete next[conditionIndex];
                    return next;
                });
                await reloadPolicy();
                return;
            } catch {
                // ignore polling errors, retry
            }
        }
        setReviewingConditions(prev => {
            const next = { ...prev };
            delete next[conditionIndex];
            return next;
        });
        window.alert('材料核验超时，请稍后在素材管理中查看核验结果。');
    };

    const pollOfficialMaterialReviewStatus = async (materialId: string, itemId: string, maxRetries = 180) => {
        for (let i = 0; i < maxRetries; i++) {
            await new Promise(resolve => setTimeout(resolve, REVIEW_POLL_INTERVAL_MS));
            try {
                const status = await ApplicationService.getMaterialReviewStatus(materialId);
                if (isProcessingReviewStatus(status.reviewStatus)) {
                    setReviewingMaterials(prev => ({
                        ...prev,
                        [itemId]: { materialId, status: status.reviewStatus },
                    }));
                    continue;
                }

                const detail = status.reviewDetail as Record<string, unknown> | undefined;
                const extracted = status.extractedData;
                if (status.reviewStatus === 'failed') {
                    const parseStatus = getStringField(detail, 'parse_status') || getStringField(extracted, 'parse_status') || '';
                    const reason = getStringField(detail, 'reason') || getStringField(extracted, 'parse_message') || '材料证据不足';
                    const missingValues = detail?.missing;
                    const missing = Array.isArray(missingValues) && missingValues.length
                        ? `\n缺失项：${missingValues.join('、')}`
                        : '';
                    if (parseStatus === 'needs_ocr') {
                        window.alert(`该 PDF/图片还不能自动核验\n\n原因：${reason}${missing}`);
                    } else if (parseStatus === 'needs_conversion') {
                        window.alert(`该文件需要先转换格式\n\n原因：${reason}${missing}`);
                    } else if (parseStatus === 'failed' || parseStatus === 'unsupported') {
                        window.alert(`材料解析失败\n\n原因：${reason}${missing}`);
                    } else {
                        window.alert(`材料核验未通过\n\n原因：${reason}${missing}`);
                    }
                }
                applyOfficialMaterialUpload(itemId, {
                    materialId,
                    fileName: status.fileName,
                    reviewStatus: status.reviewStatus,
                    parseStatus: getStringField(detail, 'parse_status') || getStringField(extracted, 'parse_status'),
                    parseMessage: getStringField(detail, 'parse_message') || getStringField(extracted, 'parse_message'),
                    ocrStatus: getStringField(detail, 'ocr_status') || getStringField(extracted, 'ocr_status'),
                    reviewReason: getStringField(detail, 'reason') || getStringField(extracted, 'parse_message'),
                });
                setReviewingMaterials(prev => {
                    const next = { ...prev };
                    delete next[itemId];
                    return next;
                });
                await reloadPolicy({ refreshMatch: true });
                clearOfficialMaterialUploadOverride(itemId);
                return;
            } catch {
                // ignore polling errors, retry
            }
        }
        setReviewingMaterials(prev => {
            const next = { ...prev };
            delete next[itemId];
            return next;
        });
        const timeoutMessage = 'OCR处理超时，后台任务可能被服务重载中断，请点击重新核验。';
        const currentUpload = uploadedOfficialMaterials[itemId];
        applyOfficialMaterialUpload(itemId, {
            materialId,
            fileName: currentUpload?.fileName || '材料',
            reviewStatus: 'failed',
            parseStatus: 'needs_ocr',
            parseMessage: timeoutMessage,
            ocrStatus: 'failed',
            reviewReason: timeoutMessage,
        });
        window.alert('材料核验超时，请稍后在素材管理中查看核验结果。');
    };

    const handleOfficialMaterialReReview = async (event: React.MouseEvent, item: MaterialTemplateItem) => {
        event.stopPropagation();
        const uploaded = getOfficialMaterialUpload(item);
        if (!uploaded?.materialId) {
            window.alert('请先上传材料后再核验。');
            return;
        }
        try {
            const willRunOcr = uploaded.parseStatus === 'needs_ocr'
                || ['pending', 'failed', 'empty', 'missing_dependency'].includes(uploaded.ocrStatus || '');
            applyOfficialMaterialUpload(item.id, {
                ...uploaded,
                reviewStatus: willRunOcr ? 'ocr_processing' : 'reviewing',
                parseStatus: uploaded.parseStatus,
                parseMessage: willRunOcr ? '正在 OCR 识别，请稍候。' : uploaded.parseMessage,
                ocrStatus: willRunOcr ? 'processing' : uploaded.ocrStatus,
                reviewReason: undefined,
            });
            setReviewingMaterials(prev => ({
                ...prev,
                [item.id]: { materialId: uploaded.materialId, status: willRunOcr ? 'ocr_processing' : 'reviewing' },
            }));
            const materialIds = uploaded.materialIds?.length ? uploaded.materialIds : [uploaded.materialId];
            const materials: MaterialItem[] = [];
            for (const materialId of materialIds) {
                materials.push(await ApplicationService.reReviewMaterial(materialId, policy.id, item.name, undefined, {
                    materialTemplateId: item.id,
                    materialTemplateName: item.name,
                    materialTemplateCategory: item.category,
                }));
            }
            const upload = localUploadFromMaterials(materials, uploaded.fileName || item.name);
            applyOfficialMaterialUpload(item.id, upload);
            const processingMaterial = materials.find((material) => isProcessingReviewStatus(material.reviewStatus));
            if (processingMaterial) {
                setReviewingMaterials(prev => ({
                    ...prev,
                    [item.id]: { materialId: processingMaterial.id, status: processingMaterial.reviewStatus || 'reviewing' },
                }));
                pollOfficialMaterialReviewStatus(processingMaterial.id, item.id);
            } else {
                setReviewingMaterials(prev => {
                    const next = { ...prev };
                    delete next[item.id];
                    return next;
                });
                await reloadPolicy({ refreshMatch: true });
                clearOfficialMaterialUploadOverride(item.id);
            }
        } catch (error: any) {
            setReviewingMaterials(prev => {
                const next = { ...prev };
                delete next[item.id];
                return next;
            });
            const detail = error?.response?.data?.detail;
            window.alert(`核验启动失败：${typeof detail === 'string' ? detail : detail?.message || error?.message || '未知错误'}`);
        }
    };

    const handleViewOfficialMaterial = async (event: React.MouseEvent, item: MaterialTemplateItem) => {
        event.stopPropagation();
        const uploaded = getOfficialMaterialUpload(item);
        if (!uploaded?.materialId) {
            window.alert('请先上传材料后再查看。');
            return;
        }
        setViewingMaterialLoadingId(uploaded.materialId);
        try {
            const [material, file] = await Promise.all([
                ApplicationService.getMaterialPreview(uploaded.materialId),
                ApplicationService.getMaterialFileBlob(uploaded.materialId),
            ]);
            const fileUrl = URL.createObjectURL(file.blob);
            setViewingMaterial(material);
            setOriginalMaterialFile(fileUrl, file.contentType);
        } catch (error: any) {
            const detail = error?.response?.data?.detail;
            const timeoutMessage = error?.code === 'ECONNABORTED'
                ? '读取材料超时，请确认后端服务正常，或稍后再试。'
                : undefined;
            window.alert(`读取材料失败：${timeoutMessage || (typeof detail === 'string' ? detail : detail?.message || error?.message || '未知错误')}`);
        } finally {
            setViewingMaterialLoadingId(null);
        }
    };

    const handleMaterialFileChange = async (event: React.ChangeEvent<HTMLInputElement>) => {
        const files = Array.from(event.target.files || []);
        event.target.value = '';
        if (!files.length) return;
        const conditionIndex = uploadingConditionIndex;
        const materialTarget = uploadingMaterialTarget;
        setUploadingConditionIndex(null);
        setUploadingMaterialTarget(null);
        if (materialTarget) {
            setReviewingMaterials(prev => ({ ...prev, [materialTarget.id]: { materialId: '', status: 'uploading' } }));
            try {
                const materials = await ApplicationService.uploadPolicyEvidenceMaterials(files, policy!.id, materialTarget.name, undefined, {
                    materialTemplateId: materialTarget.id,
                    materialTemplateName: materialTarget.name,
                    materialTemplateCategory: materialTarget.category,
                });
                const upload = localUploadFromMaterials(materials, materialTarget.name);
                applyOfficialMaterialUpload(materialTarget.id, upload);
                const processingMaterial = materials.find((item) => isProcessingReviewStatus(item.reviewStatus));
                if (processingMaterial) {
                    setReviewingMaterials(prev => ({ ...prev, [materialTarget.id]: { materialId: processingMaterial.id, status: processingMaterial.reviewStatus || 'reviewing' } }));
                    pollOfficialMaterialReviewStatus(processingMaterial.id, materialTarget.id);
                } else {
                    setReviewingMaterials(prev => {
                        const next = { ...prev };
                        delete next[materialTarget.id];
                        return next;
                    });
                    await reloadPolicy({ refreshMatch: true });
                    clearOfficialMaterialUploadOverride(materialTarget.id);
                }
            } catch (error: any) {
                setReviewingMaterials(prev => {
                    const next = { ...prev };
                    delete next[materialTarget.id];
                    return next;
                });
                const detail = error?.response?.data?.detail;
                window.alert(`上传失败：${typeof detail === 'string' ? detail : detail?.message || error?.message || '未知错误'}`);
            }
            return;
        }
        const condition = typeof conditionIndex === 'number' ? policy?.conditions.required[conditionIndex] : null;
        if (!condition || typeof conditionIndex !== 'number') {
            window.alert('未找到当前要佐证的政策要求，请重新点击上传。');
            return;
        }
        try {
            const materials = await ApplicationService.uploadPolicyEvidenceMaterials(files, policy!.id, condition.text, conditionIndex);
            const processingMaterial = materials.find((item) => isProcessingReviewStatus(item.reviewStatus));
            if (processingMaterial) {
                setReviewingConditions(prev => ({ ...prev, [conditionIndex]: { materialId: processingMaterial.id, status: processingMaterial.reviewStatus || 'reviewing' } }));
                pollReviewStatus(processingMaterial.id, conditionIndex);
            } else {
                await reloadPolicy();
            }
        } catch (error: any) {
            const detail = error?.response?.data?.detail;
            window.alert(`上传失败：${typeof detail === 'string' ? detail : detail?.message || error?.message || '未知错误'}`);
        }
    };
    const handleGenerateMaterial = async (forceRegenerate = false) => {
        if (!policy || isGeneratingMaterial) return;
        if (generatedApplicationId && !forceRegenerate) {
            navigate(`/applications/${generatedApplicationId}/materials`);
            return;
        }
        const allowIncomplete = !canGenerateMaterial;
        if (allowIncomplete && generationBlockerNames.length) {
            const ok = window.confirm(`当前还有材料未补齐，将生成仅用于测试的草稿包，不可正式提交。\n\n待补齐：\n${generationBlockerNames.map((name: string, idx: number) => `${idx + 1}. ${name}`).join('\n')}\n\n是否继续测试生成？`);
            if (!ok) return;
        }
        setIsGeneratingMaterial(true);
        try {
            const app = await ApplicationService.generateApplicationMaterial(policy.id, { allowIncomplete });
            setGeneratedApplicationId(app.id);
            navigate(`/applications/${app.id}/materials`);
        } catch (error: any) {
            const detail = error?.response?.data?.detail;
            const message = typeof detail === 'string'
                ? detail
                : detail?.message || error?.message || '生成申报材料失败';
            const missing = Array.isArray(detail?.missing_requirements)
                ? `\n\n缺少：\n${detail.missing_requirements.map((item: string, idx: number) => `${idx + 1}. ${item}`).join('\n')}`
                : '';
            window.alert(`${message}${missing}`);
        } finally {
            setIsGeneratingMaterial(false);
        }
    };

    const handleFillAttachment = async (attachment: PolicyAttachment, idx: number) => {
        if (!policy) return;
        const key = getAttachmentKey(attachment, idx);
        setFillingAttachmentKey(key);
        try {
            const result = await ApplicationService.fillPolicyForm(policy.id, {
                attachmentUrl: attachment.url,
                attachmentTitle: attachment.title,
            });
            setGeneratedApplicationId(result.application_id);
            setFilledFormResults(prev => ({ ...prev, [key]: result }));
            try {
                const detail = await ApplicationService.getMaterialDetail(result.application_id);
                setGeneratedApplicationDetail(detail);
            } catch (detailError) {
                console.error('Failed to refresh generated application detail:', detailError);
            }
        } catch (error: any) {
            const detail = error?.response?.data?.detail;
            const message = typeof detail === 'string'
                ? detail
                : detail?.message || error?.message || '智能填写失败';
            window.alert(message);
        } finally {
            setFillingAttachmentKey(null);
        }
    };

    const handleAnalyzeAttachment = async (attachment: PolicyAttachment, idx: number) => {
        if (!policy) return;
        const key = getAttachmentKey(attachment, idx);
        setAnalyzingAttachmentKey(key);
        try {
            const result = await ApplicationService.analyzePolicyAttachment(policy.id, idx);
            setFormAnalysisResults(prev => ({ ...prev, [key]: result }));
        } catch (error: any) {
            const detail = error?.response?.data?.detail;
            const message = typeof detail === 'string'
                ? detail
                : detail?.message || error?.message || '申报表解析失败';
            window.alert(message);
        } finally {
            setAnalyzingAttachmentKey(null);
        }
    };

    const handleDownloadGeneratedFile = async (file: GeneratedApplicationFile) => {
        try {
            await ApplicationService.downloadGeneratedFile(file);
        } catch (error: any) {
            const detail = error?.response?.data?.detail;
            window.alert(typeof detail === 'string' ? detail : error?.message || '下载失败');
        }
    };

    const handleDownloadGeneratedFileLike = async (file: GeneratedFileLike) => {
        await handleDownloadGeneratedFile(toGeneratedApplicationFile(file));
    };

    const handleDownloadPolicyAttachment = async (attachment: PolicyAttachment, idx: number) => {
        if (!policy) return;
        const key = getAttachmentKey(attachment, idx);
        setDownloadingAttachmentKey(key);
        try {
            await ApplicationService.downloadPolicyAttachment(
                policy.id,
                idx,
                attachment.title || attachment.fileName || '政策附件',
            );
        } catch (error: any) {
            const detail = error?.response?.data?.detail;
            window.alert(typeof detail === 'string' ? detail : error?.message || '下载失败');
        } finally {
            setDownloadingAttachmentKey(null);
        }
    };

    const policyStatusMeta = policy.status === 'closed'
        ? {
            label: '已截止',
            className: 'bg-slate-500/10 text-slate-600 border-slate-500/20',
        }
        : policy.status === 'upcoming'
            ? {
                label: '即将开始',
                className: 'bg-blue-500/10 text-blue-600 border-blue-500/20',
            }
        : policy.status === 'expiring'
            ? {
                label: '即将截止',
                className: 'bg-amber-500/10 text-amber-600 border-amber-500/20',
            }
            : {
                label: '开放申报',
                className: 'bg-green-500/10 text-green-600 border-green-500/20',
            };
    const policyAttachments = policy.attachments || [];
    const attachmentRows = policyAttachments.map((attachment, idx) => ({ attachment, idx }));
    const formAttachmentRows = attachmentRows.filter(({ attachment }) => attachment.fillable);
    const referenceAttachmentRows = attachmentRows.filter(({ attachment }) => !attachment.fillable);
    const transientFillResults = Object.values(filledFormResults);
    const latestTransientFillResult = transientFillResults[transientFillResults.length - 1];
    const persistedFilledForms = generatedApplicationDetail?.filledForms || [];
    const latestPersistedFilledForm = persistedFilledForms[persistedFilledForms.length - 1];
    const persistedGeneratedFiles = latestPersistedFilledForm?.generatedFiles?.length
        ? latestPersistedFilledForm.generatedFiles
        : generatedApplicationDetail?.generatedFormFiles || [];
    const generatedResultFiles: GeneratedFileLike[] = sortGeneratedFiles(
        latestTransientFillResult?.generated_files?.length
            ? latestTransientFillResult.generated_files
            : persistedGeneratedFiles,
    );
    const transientAuditSummary = (latestTransientFillResult?.evidence_report?.field_audit_summary as Record<string, unknown> | undefined)?.summary as Record<string, unknown> | undefined;
    const persistedAuditSummary = (latestPersistedFilledForm?.fieldEvidenceMatrix as Record<string, unknown> | undefined)?.summary as Record<string, unknown> | undefined;
    const generatedAuditSummary = transientAuditSummary || persistedAuditSummary;
    const generatedWrittenCount = Number(
        generatedAuditSummary?.written
        ?? generatedAuditSummary?.located
        ?? latestTransientFillResult?.filled_fields_count
        ?? latestPersistedFilledForm?.filledFieldsCount
        ?? 0,
    );
    const generatedNeedsConfirmCount = Number(
        generatedAuditSummary?.needs_confirm
        ?? latestTransientFillResult?.need_user_confirm_fields?.length
        ?? latestPersistedFilledForm?.pendingFields?.length
        ?? 0,
    );
    const generatedMissingCount = Number(
        generatedAuditSummary?.missing
        ?? latestPersistedFilledForm?.placeholderFields?.length
        ?? 0,
    );
    const generatedPendingRows = latestTransientFillResult?.need_user_confirm_fields?.length
        ? latestTransientFillResult.need_user_confirm_fields
        : (latestPersistedFilledForm?.pendingFields || []).map((field) => ({
            field_label: field.fieldLabel,
            value: field.value,
            source_name: field.sourceName,
            review_reason: field.reviewReason,
        }));

    const materialStatusMeta = (item: MaterialTemplateItem) => {
        if (reviewingMaterials[item.id]) {
            const processingStatus = reviewingMaterials[item.id].status;
            const isUploading = processingStatus === 'uploading';
            const isOcrProcessing = processingStatus === 'ocr_processing';
            return {
                label: isUploading ? '上传中' : isOcrProcessing ? 'OCR处理中' : '核验中',
                className: 'bg-amber-100 text-amber-700',
                Icon: Clock,
            };
        }
        const uploaded = getOfficialMaterialUpload(item);
        if (uploaded) {
            if (uploaded.reviewStatus === 'failed') {
                const isOcrFailure = uploaded.parseStatus === 'needs_ocr'
                    || ['failed', 'empty', 'missing_dependency'].includes(uploaded.ocrStatus || '');
                return {
                    label: isOcrFailure ? 'OCR失败' : '核验未过',
                    className: 'bg-red-100 text-red-700',
                    Icon: XCircle,
                };
            }
            if (uploaded.reviewStatus === 'ocr_processing') {
                return {
                    label: 'OCR处理中',
                    className: 'bg-amber-100 text-amber-700',
                    Icon: Clock,
                };
            }
            if (uploaded.reviewStatus === 'reviewing') {
                return {
                    label: '核验中',
                    className: 'bg-amber-100 text-amber-700',
                    Icon: Clock,
                };
            }
            if (uploaded.parseStatus === 'needs_ocr' && ['failed', 'empty', 'missing_dependency'].includes(uploaded.ocrStatus || '')) {
                return {
                    label: 'OCR失败',
                    className: 'bg-red-100 text-red-700',
                    Icon: XCircle,
                };
            }
            if (uploaded.parseStatus === 'needs_ocr' || uploaded.ocrStatus === 'missing_dependency' || uploaded.ocrStatus === 'pending') {
                return {
                    label: '需 OCR',
                    className: 'bg-amber-100 text-amber-700',
                    Icon: AlertCircle,
                };
            }
            if (uploaded.parseStatus === 'needs_conversion') {
                return {
                    label: '需转换',
                    className: 'bg-amber-100 text-amber-700',
                    Icon: AlertCircle,
                };
            }
            if (uploaded.parseStatus === 'failed' || uploaded.parseStatus === 'unsupported') {
                return {
                    label: '解析失败',
                    className: 'bg-red-100 text-red-700',
                    Icon: XCircle,
                };
            }
            if (uploaded.reviewStatus === 'passed') {
                return {
                    label: '已核验',
                    className: 'bg-green-100 text-green-700',
                    Icon: CheckCircle2,
                };
            }
            return {
                label: '已上传待核验',
                className: 'bg-amber-100 text-amber-700',
                Icon: AlertCircle,
            };
        }
        if (item.status === 'ready') {
            return {
                label: '已核验',
                className: 'bg-green-100 text-green-700',
                Icon: CheckCircle2,
            };
        }
        if (item.status === 'pending') {
            return {
                label: '待补充',
                className: 'bg-amber-100 text-amber-700',
                Icon: AlertCircle,
            };
        }
        return {
            label: '待上传',
            className: 'bg-red-100 text-red-700',
            Icon: XCircle,
        };
    };

    const renderOfficialMaterialRow = (item: MaterialTemplateItem, idx: number, tone: 'required' | 'optional' | 'supplementary') => {
        const status = materialStatusMeta(item);
        const StatusIcon = status.Icon;
        const uploaded = getOfficialMaterialUpload(item);
        const failureReason = uploaded?.reviewStatus === 'failed'
            ? uploaded.reviewReason || uploaded.parseMessage
            : undefined;
        const reviewNote = uploaded?.reviewStatus === 'passed' ? uploaded.reviewReason : undefined;
        const processingStatus = reviewingMaterials[item.id]?.status || uploaded?.reviewStatus;
        const isReviewing = !!reviewingMaterials[item.id] || isProcessingReviewStatus(uploaded?.reviewStatus);
        const processingLabel = processingStatus === 'uploading'
            ? '上传中'
            : processingStatus === 'ocr_processing'
                ? 'OCR处理中'
                : '核验中';
        const canReviewUploaded = tone !== 'supplementary'
            && !!uploaded?.materialId
            && uploaded.reviewStatus !== 'passed';
        const reviewButtonLabel = uploaded?.reviewStatus === 'failed' ? '重新核验' : '开始核验';
        const toneClass = tone === 'required'
            ? 'border-red-100 bg-red-50/40'
            : tone === 'optional'
                ? 'border-blue-100 bg-blue-50/40'
                : 'border-purple-100 bg-purple-50/40';
        const sourceText = item.sourceText || item.description || item.sourceOrHint || '来源：官方政策附件';
        const uploadedNames = uploaded?.fileNames?.length ? uploaded.fileNames : uploaded?.fileName ? [uploaded.fileName] : [];
        const uploadedSummary = uploaded
            ? uploaded.uploadedCount && uploaded.uploadedCount > 1
                ? `已上传 ${uploaded.uploadedCount} 个文件：${uploadedNames.slice(0, 2).join('、')}${uploadedNames.length > 2 ? '…' : ''}`
                : `已上传：${uploaded.fileName}`
            : '';
        return (
            <div key={item.id} className={`p-3 rounded-lg border ${toneClass}`}>
                <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                        <div className="flex items-start gap-3">
                            <span className="shrink-0 mt-0.5 text-xs px-2 py-1 rounded bg-white border border-slate-200 text-slate-500">{idx + 1}</span>
                            <div className="min-w-0">
                                <div className="text-sm font-bold text-brand-deep">{item.name}</div>
                                <div className="mt-1 text-xs text-slate-500 line-clamp-2">{sourceText}</div>
                                {uploaded && (
                                    <div className="mt-1 text-[11px] font-semibold text-blue-700 truncate">
                                        {uploadedSummary}
                                    </div>
                                )}
                                {failureReason && (
                                    <div className="mt-1 text-[11px] font-semibold text-red-600 line-clamp-2">
                                        失败原因：{failureReason}
                                    </div>
                                )}
                                {reviewNote && (
                                    <div className="mt-1 text-[11px] font-semibold text-green-700 line-clamp-2">
                                        核验说明：{reviewNote}
                                    </div>
                                )}
                                {item.sourceFile && (
                                    <div className="mt-1 text-[11px] text-slate-400 truncate">来源文件：{item.sourceFile}</div>
                                )}
                            </div>
                        </div>
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                        <span className={`inline-flex items-center gap-1 px-2 py-1 rounded-full text-xs font-bold ${status.className}`}>
                            <StatusIcon className="w-3.5 h-3.5" />
                            {status.label}
                        </span>
                        {uploaded?.materialId && (
                            <button
                                type="button"
                                onClick={(event) => handleViewOfficialMaterial(event, item)}
                                disabled={viewingMaterialLoadingId === uploaded.materialId}
                                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-white border border-slate-200 text-xs font-bold text-slate-700 hover:bg-slate-50 transition-colors disabled:opacity-60 disabled:cursor-not-allowed"
                            >
                                <FileText className="w-3.5 h-3.5" />
                                {viewingMaterialLoadingId === uploaded.materialId ? '读取中' : '查看原件'}
                            </button>
                        )}
                        {canReviewUploaded && (
                            <button
                                type="button"
                                onClick={(event) => handleOfficialMaterialReReview(event, item)}
                                disabled={isReviewing}
                                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-white border border-amber-200 text-xs font-bold text-amber-700 hover:bg-amber-50 transition-colors disabled:opacity-60 disabled:cursor-not-allowed"
                            >
                                <FileText className="w-3.5 h-3.5" />
                                {isReviewing ? processingLabel : reviewButtonLabel}
                            </button>
                        )}
                        {tone !== 'supplementary' && (
                            <button
                                type="button"
                                onClick={(event) => openOfficialMaterialUpload(event, item)}
                                disabled={isReviewing || uploadingMaterialTarget?.id === item.id}
                                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-white border border-slate-200 text-xs font-bold text-brand-tech hover:bg-brand-tech/5 transition-colors disabled:opacity-60 disabled:cursor-not-allowed"
                            >
                                <Upload className="w-3.5 h-3.5" />
                                {isReviewing ? processingLabel : uploaded ? '补充材料' : '上传材料'}
                            </button>
                        )}
                    </div>
                </div>
            </div>
        );
    };

    const qualificationSourceLabel = (sourceType?: string) => {
        if (sourceType === 'enterprise_profile') return '企业画像';
        if (sourceType === 'official_text') return '官方正文';
        if (sourceType === 'official_attachment') return '官方附件';
        if (sourceType === 'official_explicit') return '官方明确';
        if (sourceType === 'unstructured_seed') return '待结构化';
        if (sourceType === 'ai_suggested') return 'AI 建议';
        return '来源待确认';
    };

    const qualificationSourceClass = (sourceType?: string) => {
        if (sourceType === 'enterprise_profile') return 'bg-green-50 text-green-700 border-green-100';
        if (sourceType?.startsWith('official')) return 'bg-blue-50 text-blue-700 border-blue-100';
        if (sourceType === 'ai_suggested') return 'bg-purple-50 text-purple-700 border-purple-100';
        return 'bg-amber-50 text-amber-700 border-amber-100';
    };

    const renderQualificationSection = () => {
        const required = policy.conditions.required || [];
        const exclusions = policy.conditions.exclusion || [];
        const passedCount = required.filter((cond: any) => cond.met).length;

        return (
            <div className="bg-white rounded-2xl shadow-sm border border-adaptive-border p-6 md:p-8">
                <div className="flex items-start justify-between gap-4 mb-6">
                    <div>
                        <h2 className="text-xl font-bold text-brand-deep">一、资格核验</h2>
                        <p className="mt-1 text-sm text-slate-500">
                            这里只判断企业有没有资格申报，不包含申报流程和申请表材料。
                        </p>
                    </div>
                    <span className="shrink-0 rounded-full bg-slate-100 px-3 py-1 text-xs font-bold text-slate-600">
                        {passedCount}/{required.length} 已核验
                    </span>
                </div>

                <div className="space-y-3">
                    {required.length > 0 ? required.map((cond: any, i: number) => {
                        const conditionProcessingStatus = reviewingConditions[i]?.status;
                        const isReviewing = !!reviewingConditions[i];
                        const isPendingCommitment = cond.evidenceReview?.status === 'pending_commitment';
                        const conditionProcessingLabel = conditionProcessingStatus === 'ocr_processing' ? 'OCR处理中' : '核验中';
                        const rowStyle = cond.met
                            ? 'border-green-100 bg-green-50/50'
                            : isReviewing || isPendingCommitment
                                ? 'border-amber-100 bg-amber-50/50'
                                : 'border-red-100 bg-red-50/50 hover:bg-red-50/80';
                        const dotStyle = cond.met
                            ? 'bg-green-500'
                            : isReviewing
                                ? 'bg-amber-500 animate-pulse'
                                : isPendingCommitment
                                    ? 'bg-amber-500'
                                    : 'bg-red-500';
                        const sourceLabel = qualificationSourceLabel(cond.sourceType);
                        const sourceHint = cond.sourceText || cond.sourceOrHint || cond.sourceFile;
                        const metLabel = cond.sourceType === 'enterprise_profile'
                            || cond.evidenceReview?.reviewer === 'enterprise_profile'
                            || cond.evidenceReview?.source === 'enterprise_profile'
                            ? '画像已核验'
                            : '已具备';

                        return (
                            <div key={i} className={`rounded-xl border p-4 ${rowStyle}`}>
                                <div className="flex items-start justify-between gap-4">
                                    <div className="min-w-0 flex items-start gap-3">
                                        <div className={`mt-2 w-2 h-2 rounded-full ${dotStyle}`}></div>
                                        <div className="min-w-0">
                                            <div className="flex flex-wrap items-center gap-2">
                                                <span className="text-sm font-bold text-brand-deep">{cond.text}</span>
                                                <span className={`rounded-full border px-2 py-0.5 text-[11px] font-bold ${qualificationSourceClass(cond.sourceType)}`}>
                                                    {sourceLabel}
                                                </span>
                                            </div>
                                            {sourceHint && (
                                                <div className="mt-1 text-xs text-slate-500 line-clamp-2">
                                                    依据：{sourceHint}
                                                </div>
                                            )}
                                            {!cond.met && cond.gap && (
                                                <div className={`mt-1 text-xs font-semibold ${isPendingCommitment ? 'text-amber-700' : 'text-red-600'}`}>
                                                    {isPendingCommitment ? '待确认' : '当前缺口'}：{cond.gap}
                                                </div>
                                            )}
                                        </div>
                                    </div>

                                    <div className="flex shrink-0 items-center gap-2">
                                        {cond.met ? (
                                            <span className="flex items-center gap-1 text-xs font-bold text-green-600">
                                                <CheckCircle2 className="w-4 h-4" /> {metLabel}
                                            </span>
                                        ) : isReviewing ? (
                                            <span className="flex items-center gap-1 text-xs font-bold text-amber-600">
                                                <span className="inline-block w-3.5 h-3.5 border-2 border-amber-500 border-t-transparent rounded-full animate-spin" />
                                                {conditionProcessingLabel}
                                            </span>
                                        ) : (
                                            <button
                                                type="button"
                                                onClick={(event) => openMaterialUpload(event, i)}
                                                disabled={uploadingConditionIndex === i}
                                                className={`flex items-center gap-1 px-3 py-1.5 rounded-lg bg-white border text-xs font-bold transition-colors disabled:opacity-60 disabled:cursor-not-allowed ${
                                                    isPendingCommitment
                                                        ? 'border-amber-200 text-amber-700 hover:bg-amber-50'
                                                        : 'border-red-200 text-red-600 hover:bg-red-50'
                                                }`}
                                            >
                                                <Upload className="w-3.5 h-3.5" />
                                                {uploadingConditionIndex === i ? '上传中' : isPendingCommitment ? '上传承诺' : '上传资格佐证'}
                                            </button>
                                        )}
                                    </div>
                                </div>
                            </div>
                        );
                    }) : (
                        <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50 p-4 text-sm text-slate-500">
                            暂未提取到可核验的申报资格条件，请先结构化官方政策正文或认定标准附件。
                        </div>
                    )}
                </div>

                {exclusions.length > 0 && (
                    <div className="mt-6">
                        <h3 className="mb-3 inline-block rounded-md bg-slate-100 px-3 py-1 text-sm font-bold text-brand-deep">
                            风险/排除项核验
                        </h3>
                        <div className="space-y-2">
                            {exclusions.map((cond: any, i: number) => (
                                <div key={i} className="flex items-center justify-between rounded-lg border border-slate-100 bg-white p-3">
                                    <div className="flex items-center gap-3">
                                        <Ban className="w-4 h-4 text-slate-400" />
                                        <span className="text-sm font-medium text-slate-700">{cond.text}</span>
                                    </div>
                                    <div className="flex items-center gap-2 text-xs font-bold text-green-600">
                                        <CheckCircle2 className="w-4 h-4" /> 未发现风险
                                    </div>
                                </div>
                            ))}
                        </div>
                    </div>
                )}
            </div>
        );
    };

    const renderProcessSection = () => (
        <div className="bg-white rounded-2xl shadow-sm border border-adaptive-border p-6">
            <div className="mb-5">
                <h2 className="text-lg font-bold text-brand-deep">二、申报流程</h2>
                <p className="mt-1 text-sm text-slate-500">这里只展示申请节点和动作，不作为资格或材料缺口判断。</p>
            </div>
            {policy.process.length > 0 ? (
                <div className="space-y-4">
                    {policy.process.map((step: any, i: number) => (
                        <div key={i} className="flex gap-3">
                            <div className="flex flex-col items-center">
                                <div className={`w-7 h-7 rounded-full flex items-center justify-center text-xs font-bold border ${step.status === 'past' ? 'bg-green-500/10 border-green-500/30 text-green-600' : step.status === 'pending' ? 'bg-brand-tech text-white border-brand-tech shadow-md' : 'bg-gray-50 border-gray-200 text-gray-400'}`}>
                                    {step.step}
                                </div>
                                {i < policy.process.length - 1 && <div className={`w-0.5 h-10 ${step.status === 'past' ? 'bg-green-500/30' : 'bg-gray-100'} mt-1`}></div>}
                            </div>
                            <div className="min-w-0 pt-0.5">
                                <div className="text-sm font-bold text-brand-deep">{step.title}</div>
                                {step.description && <div className="mt-1 text-xs text-slate-500">{step.description}</div>}
                                <div className="mt-1 flex flex-wrap gap-2 text-[11px] text-slate-400">
                                    <span>{step.date}</span>
                                    {step.sourceText && <span className="line-clamp-1">依据：{step.sourceText}</span>}
                                </div>
                            </div>
                        </div>
                    ))}
                </div>
            ) : (
                <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50 p-4 text-sm text-slate-500">
                    暂未提取到明确申报流程，请查看官网原文或申报入口。
                </div>
            )}
        </div>
    );

    const renderFormAnalysis = (analysis: ApplicationFormAnalyzeResult) => {
        const sections = analysis.sections || [];
        const materials = analysis.official_materials_found || [];
        const warnings = analysis.warnings || [];

        return (
            <div className="border-t border-slate-200 bg-white/80 px-3 py-3">
                <div className="mb-3 flex flex-wrap items-center gap-2">
                    <span className="rounded-full bg-blue-50 px-2.5 py-1 text-xs font-bold text-blue-700">
                        解析完成
                    </span>
                    <span className="text-xs font-semibold text-slate-600">
                        {analysis.section_count} 个部分 · {analysis.field_count} 个字段 · {analysis.analyzer_mode}
                    </span>
                </div>
                <p className="mb-3 text-sm font-semibold text-brand-deep">
                    {analysis.summary}
                </p>
                <div className="space-y-3">
                    {sections.map((section, index) => {
                        const fields = section.fields || [];
                        return (
                            <div key={`${section.name}-${index}`} className="rounded-lg border border-slate-100 bg-slate-50 p-3">
                                <div className="flex items-start justify-between gap-3">
                                    <div>
                                        <div className="text-sm font-black text-brand-deep">
                                            {index + 1}. {section.name}
                                        </div>
                                        {section.purpose && (
                                            <div className="mt-1 text-xs text-slate-600">
                                                {section.purpose}
                                            </div>
                                        )}
                                    </div>
                                    <span className="shrink-0 rounded-full bg-white px-2 py-0.5 text-[11px] font-bold text-slate-500">
                                        {fields.length} 字段
                                    </span>
                                </div>
                                {fields.length > 0 && (
                                    <div className="mt-3 grid gap-2 md:grid-cols-2">
                                        {fields.slice(0, 8).map((field) => (
                                            <div key={`${section.name}-${field.label}`} className="rounded-md bg-white border border-slate-100 p-2">
                                                <div className="text-xs font-bold text-slate-800 truncate">{field.label}</div>
                                                <div className="mt-1 text-[11px] text-slate-500 line-clamp-2">
                                                    来源建议：{field.source_hint || '企业画像或上传材料'}
                                                </div>
                                                {field.fill_strategy && (
                                                    <div className="mt-1 text-[11px] text-blue-600">
                                                        策略：{field.fill_strategy}
                                                    </div>
                                                )}
                                            </div>
                                        ))}
                                    </div>
                                )}
                                {fields.length > 8 && (
                                    <div className="mt-2 text-[11px] text-slate-500">
                                        还有 {fields.length - 8} 个字段未展开显示。
                                    </div>
                                )}
                                {section.notes?.length ? (
                                    <div className="mt-2 text-[11px] text-amber-700 line-clamp-2">
                                        说明：{section.notes.join('；')}
                                    </div>
                                ) : null}
                            </div>
                        );
                    })}
                </div>
                {materials.length > 0 && (
                    <div className="mt-3">
                        <div className="mb-2 text-xs font-black text-brand-deep">表内明确提到的材料/附件</div>
                        <div className="flex flex-wrap gap-2">
                            {materials.slice(0, 12).map((item) => (
                                <span key={item} className="rounded-full bg-green-50 px-2 py-1 text-[11px] font-bold text-green-700">
                                    {item}
                                </span>
                            ))}
                        </div>
                    </div>
                )}
                {warnings.length > 0 && (
                    <div className="mt-3 rounded-lg bg-amber-50 border border-amber-100 p-2 text-xs text-amber-700">
                        {warnings.slice(0, 4).map((item) => (
                            <div key={item}>· {item}</div>
                        ))}
                    </div>
                )}
            </div>
        );
    };

    const renderAttachmentRow = (attachment: PolicyAttachment, idx: number) => {
        const status = attachmentStatusMeta(attachment);
        const conversion = attachmentConversionMeta(attachment);
        const StatusIcon = status.Icon;
        const ConversionIcon = conversion?.Icon;
        const sizeText = formatAttachmentSize(attachment.sizeBytes);
        const convertedSizeText = formatAttachmentSize(attachment.convertedSizeBytes || undefined);
        const typeText = attachment.actualFileType || attachment.expectedExtension || getAttachmentExtension(attachment);
        const key = getAttachmentKey(attachment, idx);
        const fillResult = filledFormResults[key];
        const analysisResult = formAnalysisResults[key];
        const hasLocalTemplate = Boolean(attachment.convertedPath || attachment.localPath);
        const canFill = Boolean(attachment.fillable && hasLocalTemplate);
        const isFilling = fillingAttachmentKey === key;
        const isDownloading = downloadingAttachmentKey === key;
        const isAnalyzing = analyzingAttachmentKey === key;
        const downloadLabel = attachment.fillable ? '下载模板' : '下载附件';
        const showAttachmentStatusBadge = !['老版 Office', '格式正常', '已下载', '官网附件'].includes(status.label);
        const showConversionBadge = Boolean(conversion && !['转换完成', '已转换'].includes(conversion.label));

        return (
            <div key={key} className="rounded-xl bg-slate-50 border border-slate-100">
                <div className="flex items-center justify-between gap-3 p-3">
                    <div className="min-w-0">
                        <div className="flex items-center gap-2">
                            <FileText className="w-4 h-4 text-slate-500 shrink-0" />
                            <span className="text-sm font-bold text-brand-deep truncate">
                                {attachment.title}
                            </span>
                            <span className="shrink-0 rounded-full bg-white px-2 py-0.5 text-[11px] font-bold text-slate-600 border border-slate-200">
                                {attachmentRoleLabel(attachment.attachmentRole)}
                            </span>
                        </div>
                        <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs text-slate-500">
                            <span className="truncate max-w-full">
                                {attachment.localPath || attachment.url || '官网附件链接'}
                            </span>
                            {typeText && <span>类型: {typeText}</span>}
                            {sizeText && <span>大小: {sizeText}</span>}
                        </div>
                        {attachment.convertedPath && (
                            <div className="mt-1 text-xs text-green-700 truncate">
                                转换后: {attachment.convertedPath}
                                {convertedSizeText ? ` · ${convertedSizeText}` : ''}
                            </div>
                        )}
                        {attachment.openHint && (
                            <div className="mt-1 text-xs text-slate-500 line-clamp-2">
                                {attachment.openHint}
                            </div>
                        )}
                        {attachment.conversionError && (
                            <div className="mt-1 text-xs text-red-500 line-clamp-2">
                                转换错误: {attachment.conversionError}
                            </div>
                        )}
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                        {showAttachmentStatusBadge && (
                            <span className={`inline-flex items-center gap-1 px-2 py-1 rounded-full text-xs font-bold ${status.className}`}>
                                <StatusIcon className="w-3.5 h-3.5" />
                                {status.label}
                            </span>
                        )}
                        {showConversionBadge && conversion && ConversionIcon && (
                            <span className={`inline-flex items-center gap-1 px-2 py-1 rounded-full text-xs font-bold ${conversion.className}`}>
                                <ConversionIcon className="w-3.5 h-3.5" />
                                {conversion.label}
                            </span>
                        )}
                        {attachment.fillable && (
                            <button
                                type="button"
                                onClick={() => handleAnalyzeAttachment(attachment, idx)}
                                disabled={isAnalyzing || !hasLocalTemplate}
                                title={!hasLocalTemplate ? '该附件还没有下载到本地，无法解析表格结构' : undefined}
                                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-white border border-purple-200 text-xs font-bold text-purple-700 hover:bg-purple-50 transition-colors disabled:opacity-60 disabled:cursor-not-allowed"
                            >
                                <FileText className="w-3.5 h-3.5" />
                                {isAnalyzing ? '解析中' : '解析表格'}
                            </button>
                        )}
                        <button
                            type="button"
                            onClick={() => handleDownloadPolicyAttachment(attachment, idx)}
                            disabled={isDownloading || !hasLocalTemplate}
                            title={!hasLocalTemplate ? '该附件还没有下载到本地，先重新爬取并下载附件' : undefined}
                            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-white border border-blue-200 text-xs font-bold text-brand-tech hover:bg-brand-tech/5 transition-colors disabled:opacity-60 disabled:cursor-not-allowed"
                        >
                            <Download className="w-3.5 h-3.5" />
                            {isDownloading ? '下载中' : downloadLabel}
                        </button>
                        {attachment.fillable && (
                            <button
                                type="button"
                                onClick={() => handleFillAttachment(attachment, idx)}
                                disabled={isFilling || !canFill}
                                title={!hasLocalTemplate ? '该附件还没有下载到本地，先重新爬取并下载附件' : undefined}
                                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-brand-tech text-white text-xs font-bold hover:bg-blue-600 transition-colors disabled:opacity-60 disabled:cursor-not-allowed"
                            >
                                <Wand2 className="w-3.5 h-3.5" />
                                {isFilling ? '填写中' : '智能填写'}
                            </button>
                        )}
                        {attachment.url && (
                            <a
                                href={attachment.url}
                                target="_blank"
                                rel="noreferrer"
                                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-white border border-slate-200 text-xs font-bold text-slate-700 hover:border-brand-tech hover:text-brand-tech transition-colors"
                            >
                                官网打开 <ExternalLink className="w-3.5 h-3.5" />
                            </a>
                        )}
                    </div>
                </div>
                {analysisResult && renderFormAnalysis(analysisResult)}
                {fillResult && (
                    <div className="border-t border-slate-200 bg-white/70 px-3 py-3">
                        <div className="mb-2 text-xs font-bold text-green-700">
                            {fillResult.message}，已填 {fillResult.filled_fields_count} 项，待人工确认 {fillResult.pending_fields_count} 项
                        </div>
                        <div className="flex flex-wrap gap-2">
                            {sortGeneratedFiles(fillResult.generated_files).map((file) => {
                                const normalized = toGeneratedApplicationFile(file);
                                return (
                                    <button
                                        key={normalized.file_id}
                                        type="button"
                                        onClick={() => handleDownloadGeneratedFile(normalized)}
                                        className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-green-200 bg-green-50 text-xs font-bold text-green-700 hover:bg-green-100 transition-colors"
                                    >
                                        <Download className="w-3.5 h-3.5" />
                                        下载{generatedFileLabel(file)}
                                    </button>
                                );
                            })}
                        </div>
                    </div>
                )}
            </div>
        );
    };

    const renderGeneratedApplicationResult = () => {
        if (!generatedApplicationId && !generatedResultFiles.length) return null;

        const message = latestTransientFillResult?.message
            || latestPersistedFilledForm?.message
            || '已生成申报材料，可进入申报详情继续核查字段来源。';
        const templateTitle = latestTransientFillResult?.template_title
            || latestPersistedFilledForm?.templateTitle
            || generatedApplicationDetail?.policyTitle
            || '官网申报表';

        return (
            <div className="rounded-2xl border border-blue-100 bg-blue-50/50 p-5 shadow-sm">
                <div className="flex flex-wrap items-start justify-between gap-4">
                    <div>
                        <div className="flex flex-wrap items-center gap-2">
                            <span className="inline-flex items-center gap-1 rounded-full bg-green-100 px-2.5 py-1 text-xs font-black text-green-700">
                                <CheckCircle2 className="h-3.5 w-3.5" />
                                已生成申报表版本
                            </span>
                            {latestPersistedFilledForm?.testDraft && (
                                <span className="rounded-full bg-amber-100 px-2.5 py-1 text-xs font-black text-amber-700">
                                    测试草稿
                                </span>
                            )}
                        </div>
                        <h3 className="mt-3 text-base font-black text-brand-deep">{templateTitle}</h3>
                        <p className="mt-1 max-w-3xl text-sm font-semibold leading-6 text-slate-600">{message}</p>
                    </div>
                    {generatedApplicationId && (
                        <button
                            type="button"
                            onClick={() => navigate(`/applications/${generatedApplicationId}/materials`)}
                            className="inline-flex items-center gap-1.5 rounded-lg bg-white px-4 py-2 text-xs font-black text-brand-tech border border-blue-200 hover:bg-blue-50 transition-colors"
                        >
                            查看申报详情
                            <ArrowRight className="h-3.5 w-3.5" />
                        </button>
                    )}
                </div>

                <div className="mt-4 grid gap-3 md:grid-cols-3">
                    <div className="rounded-xl bg-white p-4 border border-green-100">
                        <div className="text-xs font-bold text-green-700">已写入/已定位</div>
                        <div className="mt-1 text-2xl font-black text-green-800">{generatedWrittenCount}</div>
                        <div className="mt-1 text-[11px] text-green-700">可在报告中反查来源</div>
                    </div>
                    <div className="rounded-xl bg-white p-4 border border-amber-100">
                        <div className="text-xs font-bold text-amber-700">待用户确认</div>
                        <div className="mt-1 text-2xl font-black text-amber-800">{generatedNeedsConfirmCount}</div>
                        <div className="mt-1 text-[11px] text-amber-700">候选值或低置信度字段</div>
                    </div>
                    <div className="rounded-xl bg-white p-4 border border-red-100">
                        <div className="text-xs font-bold text-red-700">待补依据</div>
                        <div className="mt-1 text-2xl font-black text-red-800">{generatedMissingCount}</div>
                        <div className="mt-1 text-[11px] text-red-700">建议补材料后重新填表</div>
                    </div>
                </div>

                {generatedResultFiles.length > 0 && (
                    <div className="mt-4 grid gap-3 md:grid-cols-3">
                        {generatedResultFiles.map((file) => {
                            const normalized = toGeneratedApplicationFile(file);
                            return (
                                <div key={normalized.file_id} className="rounded-xl border border-white bg-white p-4">
                                    <div className="text-sm font-black text-brand-deep line-clamp-1">{generatedFileLabel(file)}</div>
                                    <div className="mt-1 line-clamp-2 text-xs text-slate-500">{generatedFileDescription(file)}</div>
                                    <button
                                        type="button"
                                        onClick={() => handleDownloadGeneratedFileLike(file)}
                                        disabled={!normalized.download_url}
                                        className="mt-3 inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-brand-tech px-3 py-2 text-xs font-black text-white hover:bg-blue-600 disabled:opacity-60 disabled:cursor-not-allowed"
                                    >
                                        <Download className="h-3.5 w-3.5" />
                                        下载
                                    </button>
                                </div>
                            );
                        })}
                    </div>
                )}

                {generatedPendingRows.length > 0 && (
                    <div className="mt-4 rounded-xl border border-amber-100 bg-white p-4">
                        <div className="mb-3 text-sm font-black text-amber-800">待确认字段预览</div>
                        <div className="grid gap-2 md:grid-cols-2">
                            {generatedPendingRows.slice(0, 4).map((row, idx) => {
                                const item = row as Record<string, unknown>;
                                return (
                                    <div key={`${rawFieldLabel(item, 'field')}-${idx}`} className="rounded-lg bg-amber-50 px-3 py-2">
                                        <div className="text-xs font-black text-amber-900">{rawFieldLabel(item, `字段${idx + 1}`)}</div>
                                        {Boolean(item.value) && (
                                            <div className="mt-1 line-clamp-1 text-[11px] text-amber-800">候选值：{String(item.value)}</div>
                                        )}
                                        {Boolean(item.source_name || item.sourceName) && (
                                            <div className="mt-1 line-clamp-1 text-[11px] text-amber-700">来源：{String(item.source_name || item.sourceName)}</div>
                                        )}
                                        {Boolean(item.review_reason || item.reviewReason) && (
                                            <div className="mt-1 line-clamp-2 text-[11px] text-amber-700">原因：{String(item.review_reason || item.reviewReason)}</div>
                                        )}
                                    </div>
                                );
                            })}
                        </div>
                    </div>
                )}
            </div>
        );
    };

    const renderBatchMaterialRouteResult = () => {
        if (!isBatchUploadingMaterials && !batchMaterialRouteResult) return null;
        const result = batchMaterialRouteResult;
        const routeStatusMeta = (status: string) => {
            if (status === 'matched') return { label: '已自动归类', className: 'bg-green-50 text-green-700 border-green-100' };
            if (status === 'needs_confirm') return { label: '待用户确认', className: 'bg-amber-50 text-amber-700 border-amber-100' };
            return { label: '未识别', className: 'bg-slate-50 text-slate-600 border-slate-200' };
        };

        return (
            <div className="mb-5 rounded-xl border border-blue-100 bg-blue-50/40 p-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                        <div className="flex items-center gap-2 text-sm font-black text-brand-deep">
                            <Sparkles className="w-4 h-4 text-brand-tech" />
                            批量材料智能识别
                        </div>
                        <div className="mt-1 text-xs font-semibold text-slate-600">
                            {isBatchUploadingMaterials
                                ? '多智能体正在解析、识别材料类型并绑定到申报材料清单。'
                                : `已上传 ${result?.uploadedCount || 0} 份，自动归类 ${result?.autoMatchedCount || 0} 份，待确认 ${result?.needsConfirmCount || 0} 份，未识别 ${result?.unmatchedCount || 0} 份。`}
                        </div>
                    </div>
                    <button
                        type="button"
                        onClick={openBatchMaterialUpload}
                        disabled={isBatchUploadingMaterials}
                        className="inline-flex items-center gap-2 rounded-lg bg-brand-tech px-4 py-2 text-xs font-bold text-white transition-colors hover:bg-blue-600 disabled:cursor-not-allowed disabled:opacity-60"
                    >
                        <Upload className="w-4 h-4" />
                        {isBatchUploadingMaterials ? '识别中' : '继续批量上传'}
                    </button>
                </div>

                {result && result.items.length > 0 && (
                    <div className="mt-3 space-y-2">
                        {result.items.map((item) => {
                            const meta = routeStatusMeta(item.routeStatus);
                            const primaryCandidate = item.candidates[0];
                            const candidateRows = item.routeStatus === 'needs_confirm'
                                ? item.candidates.slice(0, 3)
                                : [];
                            return (
                                <div key={item.materialId} className="rounded-lg border border-white/80 bg-white px-3 py-2">
                                    <div className="flex flex-wrap items-start justify-between gap-3">
                                        <div className="min-w-0">
                                            <div className="truncate text-xs font-black text-brand-deep">{item.fileName}</div>
                                            <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] font-semibold text-slate-500">
                                                <span className={`rounded-full border px-2 py-0.5 ${meta.className}`}>{meta.label}</span>
                                                {(item.materialTemplateName || primaryCandidate?.materialTemplateName) && (
                                                    <span className="truncate">
                                                        识别为：{item.materialTemplateName || primaryCandidate?.materialTemplateName}
                                                    </span>
                                                )}
                                                <span>置信度 {Math.round((item.confidence || primaryCandidate?.confidence || 0) * 100)}%</span>
                                            </div>
                                            {item.reason && (
                                                <div className="mt-1 line-clamp-2 text-[11px] text-slate-500">
                                                    依据：{item.reason}
                                                </div>
                                            )}
                                        </div>
                                        {item.routeStatus === 'matched' && (
                                            <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
                                                {item.reviewStatus && (
                                                    <span className="rounded-full bg-slate-100 px-2 py-1 text-[11px] font-bold text-slate-600">
                                                        核验状态：{item.reviewStatus}
                                                    </span>
                                                )}
                                                {item.materialTemplateId && (
                                                    <button
                                                        type="button"
                                                        onClick={() => openBatchRouteSupplementUpload(item)}
                                                        disabled={isBatchUploadingMaterials || !!reviewingMaterials[item.materialTemplateId]}
                                                        className="inline-flex items-center gap-1 rounded-lg border border-blue-200 bg-blue-50 px-3 py-1.5 text-[11px] font-bold text-brand-tech transition-colors hover:bg-blue-100 disabled:cursor-not-allowed disabled:opacity-60"
                                                    >
                                                        <Upload className="w-3.5 h-3.5" />
                                                        补充上传该项
                                                    </button>
                                                )}
                                            </div>
                                        )}
                                    </div>
                                    {candidateRows.length > 0 && (
                                        <div className="mt-2 flex flex-wrap gap-2">
                                            {candidateRows.map((candidate) => (
                                                <button
                                                    key={`${item.materialId}-${candidate.materialTemplateId}`}
                                                    type="button"
                                                    onClick={() => handleConfirmBatchMaterialRoute(item, candidate)}
                                                    disabled={!!reviewingMaterials[candidate.materialTemplateId]}
                                                    className="inline-flex items-center gap-1 rounded-lg border border-amber-200 bg-amber-50 px-3 py-1.5 text-[11px] font-bold text-amber-700 transition-colors hover:bg-amber-100 disabled:cursor-not-allowed disabled:opacity-60"
                                                >
                                                    <CheckCircle2 className="w-3.5 h-3.5" />
                                                    确认归入：{candidate.materialTemplateName}
                                                </button>
                                            ))}
                                        </div>
                                    )}
                                </div>
                            );
                        })}
                    </div>
                )}
            </div>
        );
    };

    const viewingExtractedJson = formatJsonPreview(viewingMaterial?.extractedData);
    const viewingReviewJson = formatJsonPreview(viewingMaterial?.reviewDetail);
    const viewingParseMessage = typeof viewingMaterial?.extractedData?.parse_message === 'string'
        ? viewingMaterial.extractedData.parse_message
        : '';
    const viewingParseStatus = typeof viewingMaterial?.extractedData?.parse_status === 'string'
        ? viewingMaterial.extractedData.parse_status
        : '';
    const viewingFileExtension = (viewingMaterial?.fileType || '').toLowerCase();
    const viewingFileMime = viewingMaterialFileContentType.toLowerCase();
    const canPreviewOriginalPdf = !!viewingMaterialFileUrl && (viewingFileMime.includes('pdf') || viewingFileExtension === 'pdf');
    const canPreviewOriginalImage = !!viewingMaterialFileUrl
        && (viewingFileMime.startsWith('image/') || ['jpg', 'jpeg', 'png', 'bmp', 'webp', 'tif', 'tiff'].includes(viewingFileExtension));

    return (
        <div className="space-y-6 max-w-5xl mx-auto pb-12">
            <input
                ref={fileInputRef}
                type="file"
                className="hidden"
                accept=".txt,.md,.csv,.pdf,.doc,.docx,.xls,.xlsx,.jpg,.jpeg,.png,.bmp,.webp,.tif,.tiff"
                multiple
                onChange={handleMaterialFileChange}
            />
            <input
                ref={batchFileInputRef}
                type="file"
                className="hidden"
                accept=".txt,.md,.csv,.pdf,.doc,.docx,.xls,.xlsx,.jpg,.jpeg,.png,.bmp,.webp,.tif,.tiff"
                multiple
                onChange={handleBatchMaterialFileChange}
            />
            {viewingMaterial && (
                <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/40 px-4 py-6">
                    <div className="w-full max-w-3xl max-h-[88vh] overflow-hidden rounded-xl bg-white shadow-xl border border-slate-200">
                        <div className="flex items-start justify-between gap-4 border-b border-slate-200 px-5 py-4">
                            <div className="min-w-0">
                                <div className="text-base font-black text-brand-deep truncate">{viewingMaterial.name}</div>
                                <div className="mt-1 flex flex-wrap gap-2 text-[11px] font-bold text-slate-500">
                                    <span>{viewingMaterial.materialType}</span>
                                    <span>{viewingMaterial.fileType}</span>
                                    <span>{viewingMaterial.uploadDate}</span>
                                    {viewingMaterial.reviewStatus && <span>核验：{viewingMaterial.reviewStatus}</span>}
                                    {viewingParseStatus && <span>解析：{viewingParseStatus}</span>}
                                </div>
                            </div>
                            <button
                                type="button"
                                onClick={closeViewingMaterial}
                                className="shrink-0 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-bold text-slate-600 hover:bg-slate-50"
                            >
                                关闭
                            </button>
                        </div>
                        <div className="max-h-[72vh] overflow-y-auto px-5 py-4 space-y-4">
                            <div>
                                <div className="mb-2 flex items-center justify-between gap-3">
                                    <div className="text-xs font-black text-brand-deep">原始上传文件</div>
                                    {viewingMaterialFileUrl && (
                                        <div className="flex items-center gap-2">
                                            <a
                                                href={viewingMaterialFileUrl}
                                                target="_blank"
                                                rel="noreferrer"
                                                className="text-xs font-bold text-brand-tech hover:underline"
                                            >
                                                新窗口打开
                                            </a>
                                            <a
                                                href={viewingMaterialFileUrl}
                                                download={viewingMaterial.name}
                                                className="text-xs font-bold text-brand-tech hover:underline"
                                            >
                                                下载原件
                                            </a>
                                        </div>
                                    )}
                                </div>
                                <div className="overflow-hidden rounded-lg border border-slate-200 bg-slate-50">
                                    {canPreviewOriginalPdf ? (
                                        <iframe
                                            src={viewingMaterialFileUrl || undefined}
                                            title={viewingMaterial.name}
                                            className="h-[420px] w-full bg-white"
                                        />
                                    ) : canPreviewOriginalImage ? (
                                        <div className="flex justify-center bg-slate-100 p-3">
                                            <img
                                                src={viewingMaterialFileUrl || undefined}
                                                alt={viewingMaterial.name}
                                                className="max-h-[420px] max-w-full object-contain"
                                            />
                                        </div>
                                    ) : viewingMaterialFileUrl ? (
                                        <div className="px-4 py-6 text-sm text-slate-600">
                                            当前格式无法在页面内直接预览，请点击“新窗口打开”或“下载原件”查看。
                                        </div>
                                    ) : (
                                        <div className="px-4 py-6 text-sm text-slate-600">
                                            原始文件暂时无法读取。
                                        </div>
                                    )}
                                </div>
                            </div>
                            {viewingParseMessage && (
                                <div className="rounded-lg border border-amber-100 bg-amber-50 px-3 py-2 text-xs font-semibold text-amber-800">
                                    {viewingParseMessage}
                                </div>
                            )}
                            <div>
                                <div className="mb-2 text-xs font-black text-brand-deep">OCR/解析文本</div>
                                <pre className="max-h-56 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-950 px-3 py-3 text-xs leading-relaxed text-slate-100">
                                    {viewingMaterial.ocrContent?.trim() || '暂无可查看文本。若材料是图片版 PDF，请先点击“开始核验/重新核验”等待 OCR 完成。'}
                                </pre>
                            </div>
                            {viewingReviewJson && (
                                <div>
                                    <div className="mb-2 text-xs font-black text-brand-deep">核验结果</div>
                                    <pre className="max-h-48 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-50 border border-slate-100 px-3 py-3 text-xs leading-relaxed text-slate-700">
                                        {viewingReviewJson}
                                    </pre>
                                </div>
                            )}
                            {viewingExtractedJson && (
                                <div>
                                    <div className="mb-2 text-xs font-black text-brand-deep">结构化解析数据</div>
                                    <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-50 border border-slate-100 px-3 py-3 text-xs leading-relaxed text-slate-700">
                                        {viewingExtractedJson}
                                    </pre>
                                </div>
                            )}
                        </div>
                    </div>
                </div>
            )}
            {/* Top Navigation */}
            <div className="flex items-center gap-2 text-adaptive-text-muted hover:text-brand-tech cursor-pointer w-fit transition-colors" onClick={() => navigate(-1)}>
                <ChevronLeft className="w-5 h-5" />
                <span className="text-sm font-medium">返回政策列表</span>
            </div>

            {/* 1. Basic Info Header */}
            <div className="bg-white rounded-2xl shadow-sm border border-adaptive-border p-6 md:p-8 relative overflow-hidden">
                <div className="absolute top-0 left-0 w-1 h-full bg-brand-tech"></div>
                <div className="flex flex-col md:flex-row md:items-start justify-between gap-4 mb-6">
                    <div>
                        <div className="flex items-center gap-3 mb-2">
                            <span className={`px-2.5 py-1 text-xs font-bold rounded-md border ${policyStatusMeta.className}`}>
                                {policyStatusMeta.label}
                            </span>
                            <span className="text-xs font-medium text-brand-tech bg-brand-tech/10 px-2 py-0.5 rounded">
                                {policy.id}
                            </span>
                        </div>
                        <h1 className="text-2xl md:text-3xl font-extrabold text-brand-deep leading-tight">
                            {policy.title}
                        </h1>
                    </div>
                </div>

                <div className="flex flex-wrap items-center gap-x-8 gap-y-3 text-sm text-adaptive-text-muted">
                    <div className="flex items-center gap-2">
                        <Building2 className="w-4 h-4 text-adaptive-text-muted/70" />
                        <span>{policy.department}</span>
                    </div>
                    <div className="flex items-center gap-2">
                        <Calendar className="w-4 h-4 text-adaptive-text-muted/70" />
                        <span>发布: {policy.publishDate}</span>
                    </div>
                    <div className="flex items-center gap-2">
                        <Clock className="w-4 h-4 text-adaptive-text-muted/70" />
                        <span>有效期至: {policy.validUntil}</span>
                    </div>
                </div>
            </div>

            <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
                {/* Left Column (Main Content) */}
                <div className="lg:col-span-2 space-y-6">

                    {/* 2. AI Interpretation */}
                    <div className="bg-gradient-to-br from-brand-tech/5 to-transparent rounded-2xl shadow-sm border border-brand-tech/20 p-6 relative">
                        <div className="absolute top-4 right-4 text-brand-tech/20">
                            <Sparkles className="w-12 h-12" />
                        </div>
                        <h2 className="flex items-center gap-2 text-lg font-bold text-brand-deep mb-4">
                            <Sparkles className="w-5 h-5 text-brand-tech" /> AI 通俗解读
                        </h2>
                        <div className="prose prose-sm text-adaptive-text relative z-10 leading-relaxed whitespace-pre-line">
                            {policy.interpretation?.trim() ? (
                                <p>{policy.interpretation}</p>
                            ) : (
                                <p className="text-adaptive-text-muted">暂无 AI 解读，请先完成政策结构化。</p>
                            )}
                        </div>
                    </div>

                    {renderQualificationSection()}

                    {renderProcessSection()}

                    {/* Official source and attachments */}
                    <div className="bg-white rounded-2xl shadow-sm border border-adaptive-border p-6">
                        <div className="flex items-center justify-between gap-4 mb-4">
                            <h2 className="flex items-center gap-2 text-lg font-bold text-brand-deep">
                                <FileText className="w-5 h-5 text-brand-tech" /> 官方来源与申报附件
                            </h2>
                            <span className="text-xs font-bold text-slate-500 bg-slate-100 px-2 py-1 rounded-full">
                                {policy.attachments?.length || 0} 个附件
                            </span>
                        </div>

                        <div className="flex flex-wrap gap-3 mb-4">
                            {policy.officialUrl && (
                                <a
                                    href={policy.officialUrl}
                                    target="_blank"
                                    rel="noreferrer"
                                    className="inline-flex items-center gap-2 px-4 py-2 rounded-lg border border-brand-tech/30 text-brand-tech text-sm font-bold hover:bg-brand-tech/5 transition-colors"
                                >
                                    官网原文 <ExternalLink className="w-4 h-4" />
                                </a>
                            )}
                            {policy.applyUrl && (
                                <a
                                    href={policy.applyUrl}
                                    target="_blank"
                                    rel="noreferrer"
                                    className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-brand-tech text-white text-sm font-bold hover:bg-blue-600 transition-colors"
                                >
                                    申报入口 <ExternalLink className="w-4 h-4" />
                                </a>
                            )}
                        </div>

                        {policyAttachments.length > 0 ? (
                            <div className="space-y-5">
                                {formAttachmentRows.length > 0 && (
                                    <div>
                                        <div className="mb-2 flex items-center justify-between">
                                            <h3 className="text-sm font-bold text-brand-deep">可智能填写的申报表格</h3>
                                            <span className="text-xs text-slate-500">{formAttachmentRows.length} 个</span>
                                        </div>
                                        <div className="space-y-2">
                                            {formAttachmentRows.map(({ attachment, idx }) => renderAttachmentRow(attachment, idx))}
                                        </div>
                                    </div>
                                )}
                                {referenceAttachmentRows.length > 0 && (
                                    <div>
                                        <div className="mb-2 flex items-center justify-between">
                                            <h3 className="text-sm font-bold text-brand-deep">政策原文、指南和参考附件</h3>
                                            <span className="text-xs text-slate-500">{referenceAttachmentRows.length} 个</span>
                                        </div>
                                        <div className="space-y-2">
                                            {referenceAttachmentRows.map(({ attachment, idx }) => renderAttachmentRow(attachment, idx))}
                                        </div>
                                    </div>
                                )}
                            </div>
                        ) : (
                            <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50 p-4 text-sm text-slate-500">
                                暂未从官网页面识别到申报表或附件下载链接。
                            </div>
                        )}
                    </div>

                    {renderGeneratedApplicationResult()}

                    {/* 5.1 Official Material Checklist */}
                    <div className="bg-white rounded-2xl shadow-sm border border-adaptive-border p-6">
                        <div className="flex items-center justify-between gap-4 mb-5">
                            <div>
                                <h2 className="text-lg font-bold text-brand-deep">三、申报材料</h2>
                                <p className="mt-1 text-xs text-slate-500">官方申报材料以政策原文、申报指南或申报表附件为准；AI 补充材料只能作为填表润色参考，不能当作官方要求。</p>
                            </div>
                            <span className="shrink-0 rounded-full bg-slate-100 px-2.5 py-1 text-xs font-bold text-slate-600">
                                {officialRequiredMaterials.length
                                    + officialConditionalMaterials.length
                                    + officialOptionalMaterials.length
                                    + officialSupplementaryMaterials.length
                                    + aiSupplementaryMaterials.length} 项
                            </span>
                            <button
                                type="button"
                                onClick={openBatchMaterialUpload}
                                disabled={isBatchUploadingMaterials}
                                className="inline-flex shrink-0 items-center gap-2 rounded-lg border border-blue-200 bg-blue-50 px-3 py-2 text-xs font-bold text-brand-tech transition-colors hover:bg-blue-100 disabled:cursor-not-allowed disabled:opacity-60"
                            >
                                <Upload className="w-4 h-4" />
                                {isBatchUploadingMaterials ? '批量识别中' : '批量上传材料'}
                            </button>
                        </div>
                        {renderBatchMaterialRouteResult()}
                        <div className="space-y-6">
                            <div>
                                <div className="mb-3 flex items-center justify-between">
                                    <h3 className="text-sm font-bold text-brand-deep inline-block px-3 py-1 bg-red-50 text-red-700 rounded-md">
                                            官方必交材料
                                    </h3>
                                    <span className="text-xs text-slate-500">{officialRequiredMaterials.length} 项</span>
                                </div>
                                <div className="space-y-2">
                                    {officialRequiredMaterials.length > 0 ? (
                                        officialRequiredMaterials.map((item, idx) => renderOfficialMaterialRow(item, idx, 'required'))
                                    ) : (
                                        <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50 p-4 text-sm text-slate-500">
                                            暂未提取到官方必交材料清单，请先结构化官网申报表或政策指南。
                                        </div>
                                    )}
                                </div>
                            </div>

                            {officialConditionalMaterials.length > 0 && (
                                <div>
                                    <div className="mb-3 flex items-center justify-between">
                                        <h3 className="text-sm font-bold text-brand-deep inline-block px-3 py-1 bg-amber-50 text-amber-700 rounded-md">
                                            官方条件性材料
                                        </h3>
                                        <span className="text-xs text-slate-500">{officialConditionalMaterials.length} 项</span>
                                    </div>
                                    <div className="space-y-2">
                                        {officialConditionalMaterials.map((item, idx) => renderOfficialMaterialRow(item, idx, 'optional'))}
                                    </div>
                                </div>
                            )}

                            {officialOptionalMaterials.length > 0 && (
                                <div>
                                    <div className="mb-3 flex items-center justify-between">
                                        <h3 className="text-sm font-bold text-brand-deep inline-block px-3 py-1 bg-blue-50 text-blue-700 rounded-md">
                                            官方条件/可选材料
                                        </h3>
                                        <span className="text-xs text-slate-500">{officialOptionalMaterials.length} 项</span>
                                    </div>
                                    <div className="space-y-2">
                                        {officialOptionalMaterials.map((item, idx) => renderOfficialMaterialRow(item, idx, 'optional'))}
                                    </div>
                                </div>
                            )}

                            {officialSupplementaryMaterials.length > 0 && (
                                <div>
                                    <div className="mb-3 flex items-center justify-between">
                                        <h3 className="text-sm font-bold text-brand-deep inline-block px-3 py-1 bg-slate-100 text-slate-700 rounded-md">
                                            其他官方材料
                                        </h3>
                                        <span className="text-xs text-slate-500">{officialSupplementaryMaterials.length} 项</span>
                                    </div>
                                    <div className="space-y-2">
                                        {officialSupplementaryMaterials.map((item, idx) => renderOfficialMaterialRow(item, idx, 'supplementary'))}
                                    </div>
                                </div>
                            )}

                            {aiSupplementaryMaterials.length > 0 && (
                                <div>
                                    <div className="mb-3 flex items-center justify-between">
                                        <h3 className="text-sm font-bold text-brand-deep inline-block px-3 py-1 bg-purple-50 text-purple-700 rounded-md">
                                            AI 建议补充材料
                                        </h3>
                                        <span className="text-xs text-slate-500">{aiSupplementaryMaterials.length} 项</span>
                                    </div>
                                    <div className="space-y-2">
                                        {aiSupplementaryMaterials.map((item, idx) => renderOfficialMaterialRow(item, idx, 'supplementary'))}
                                    </div>
                                </div>
                            )}
                        </div>
                    </div>

                    {/* 6. Core Support Benefits */}
                    <div className="bg-white rounded-2xl shadow-sm border border-adaptive-border p-6">
                        <h2 className="text-lg font-bold text-brand-deep mb-5">支持内容与额度</h2>
                        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                            {policy.supports.map((support: any, i: number) => (
                                <div key={i} className="p-4 rounded-xl border border-adaptive-border-light bg-gradient-to-b from-transparent to-adaptive-bg text-center">
                                    <div className="w-12 h-12 mx-auto bg-brand-tech/10 rounded-full flex items-center justify-center mb-3">
                                        <support.icon className="w-6 h-6 text-brand-tech" />
                                    </div>
                                    <h3 className="font-bold text-brand-deep mb-2">{support.title}</h3>
                                    <p className="text-xs text-adaptive-text-muted leading-relaxed text-left">{support.desc}</p>
                                </div>
                            ))}
                        </div>
                    </div>

                </div>

                {/* Right Column (Sidebar) */}
                <div className="space-y-6">

                    {/* 3. My Matching Analysis */}
                    <div className="bg-white rounded-2xl shadow-sm border border-adaptive-border overflow-hidden">
                        <div className="bg-brand-deep p-4 flex items-center justify-between">
                            <h2 className="text-sm font-bold text-white flex items-center gap-2">
                                <Target className="w-4 h-4 text-brand-tech" /> 我的智能匹配分析
                            </h2>
                            <span className="text-xs text-white/70">基于当前企业画像</span>
                        </div>
                        <div className="p-5">
                            <div className="flex items-center justify-center mb-6">
                                {/* SVG Donut Chart for Score */}
                                <div className="relative w-32 h-32">
                                    <svg viewBox="0 0 100 100" className="w-full h-full transform -rotate-90">
                                        <circle cx="50" cy="50" r="40" fill="transparent" stroke="currentColor" className="text-gray-100" strokeWidth="12" />
                                        <circle
                                            cx="50" cy="50" r="40" fill="transparent" stroke="currentColor"
                                            className="text-brand-tech drop-shadow-md" strokeWidth="12"
                                            strokeDasharray="251.2" strokeDashoffset={251.2 - (251.2 * policy.matchScore) / 100}
                                            strokeLinecap="round"
                                        />
                                    </svg>
                                    <div className="absolute inset-0 flex flex-col items-center justify-center">
                                        <span className="text-3xl font-black text-brand-deep">{policy.matchScore}<span className="text-sm text-adaptive-text-muted">%</span></span>
                                    </div>
                                </div>
                            </div>

                            <div className="space-y-4">
                                <h3 className="text-xs font-bold text-adaptive-text-muted border-b border-adaptive-border-light pb-2">卡点分析 (待解决的阻碍)</h3>
                                {policy.blockers.map((blocker: any, idx: number) => (
                                    <div key={blocker.id} className="space-y-2">
                                        <div className="flex items-start gap-2">
                                            {blocker.type === 'critical' ? (
                                                <AlertCircle className="w-4 h-4 text-red-500 shrink-0 mt-0.5" />
                                            ) : (
                                                <AlertCircle className="w-4 h-4 text-warning shrink-0 mt-0.5" />
                                            )}
                                            <button
                                                onClick={() => openBlockerDetails(policy.blockerDetails?.[idx]?.id || `${idx}`)}
                                                className="text-left text-xs text-adaptive-text leading-tight hover:text-brand-tech transition-colors"
                                            >
                                                {blocker.text || blocker.message || '存在待补充材料'}
                                            </button>
                                        </div>
                                        {/* Progress bar if applicable */}
                                        {typeof blocker.target === 'number' && typeof blocker.current === 'number' && blocker.target > 1 && (
                                            <div className="w-full h-1.5 bg-gray-100 rounded-full overflow-hidden ml-6 w-[calc(100%-24px)]">
                                                <div
                                                    className={`h-full rounded-full ${blocker.type === 'critical' ? 'bg-red-500' : 'bg-warning'}`}
                                                    style={{ width: `${Math.min(100, (blocker.current / blocker.target) * 100)}%` }}
                                                ></div>
                                            </div>
                                        )}
                                    </div>
                                ))}
                            </div>

                            <button
                                onClick={() => openBlockerDetails()}
                                className="w-full mt-4 border border-brand-tech text-brand-tech py-2 rounded-lg text-sm font-bold hover:bg-brand-tech/5 transition-colors"
                            >
                                查看详细卡点分析
                            </button>

                            <button className="w-full mt-6 bg-brand-tech text-white py-2.5 rounded-lg text-sm font-bold shadow-[0_0_15px_rgba(49,130,206,0.4)] hover:shadow-[0_0_20px_rgba(49,130,206,0.6)] focus:outline-none focus:ring-2 focus:ring-brand-tech focus:ring-offset-2 transition-all">
                                补齐缺失资质 (成长导航)
                            </button>
                        </div>
                    </div>

                    {/* 4. Knowledge Graph / Trajectory */}
                    <div className="bg-white rounded-2xl shadow-sm border border-adaptive-border p-6 overflow-hidden">
                        <h2 className="text-lg font-bold text-brand-deep mb-6">政策知识图谱</h2>

                        <div className="space-y-8">
                            {/* Vertical Derivation */}
                            <div>
                                <div className="text-xs font-bold text-adaptive-text-muted mb-4 flex items-center gap-2">
                                    <ArrowDown className="w-4 h-4" /> 纵向政策派生关系：
                                </div>
                                <div className="bg-slate-50 p-5 rounded-xl border border-slate-100 flex flex-col items-center w-fit mx-auto md:mx-0">
                                    {/* Top Level */}
                                    <div className="flex flex-col items-center">
                                        <div className="flex items-center gap-2 bg-white px-4 py-2 rounded-lg border border-slate-200 shadow-sm z-10 relative">
                                            <span className="text-sm font-bold text-slate-500">
                                                [国家级]
                                            </span>
                                            <span className="text-sm font-bold text-slate-700">
                                                高新技术企业认定管理办法
                                            </span>
                                        </div>
                                    </div>

                                    {/* Arrow Line */}
                                    <div className="flex flex-col items-center -my-1">
                                        <div className="w-0.5 h-6 bg-slate-300"></div>
                                        <div className="text-[11px] font-bold text-slate-500 bg-slate-50 px-2 py-0.5 z-10">
                                            落地细则
                                        </div>
                                        <div className="w-0.5 h-6 bg-slate-300"></div>
                                        <ArrowDown className="w-4 h-4 text-slate-400 -mt-2 z-10" />
                                    </div>

                                    {/* Current Level */}
                                    <div className="flex flex-col items-center z-10 relative mt-1">
                                        <div className="px-4 py-2 bg-brand-tech text-white rounded-lg shadow-md ring-2 ring-brand-tech/30 ring-offset-2 flex items-center gap-2">
                                            <span className="text-sm font-bold">
                                                (当前政策)
                                            </span>
                                        </div>
                                    </div>
                                </div>
                            </div>

                            {/* Horizontal Growth */}
                            <div>
                                <div className="text-xs font-bold text-adaptive-text-muted mb-4 flex items-center gap-2">
                                    <ArrowRight className="w-4 h-4" /> 横向资质成长关系：
                                </div>
                                <div className="flex flex-wrap items-center gap-2 text-sm bg-brand-tech/5 p-4 rounded-xl border border-brand-tech/10">
                                    <div className="flex flex-wrap items-center gap-2">
                                        <span className="px-2 py-1 bg-adaptive-panel border border-adaptive-border text-slate-600 rounded text-[11px] font-bold shrink-0">[前置依赖]</span>
                                        <span className="font-medium text-slate-600 line-through decoration-slate-400 shrink-0">科技型中小企业</span>
                                    </div>
                                    <div className="flex items-center text-brand-tech shrink-0">
                                        <span className="text-xs hidden sm:inline px-1">──解锁──&gt;</span>
                                        <ArrowRight className="w-4 h-4 sm:hidden mx-1" />
                                    </div>
                                    <div className="flex items-center gap-2 text-brand-tech shrink-0">
                                        <span className="px-2 py-1 bg-brand-tech text-white rounded text-sm font-bold shadow-md ring-2 ring-brand-tech/30 ring-offset-1">
                                            (当前政策)
                                        </span>
                                    </div>
                                    <div className="flex items-center text-purple-600 shrink-0">
                                        <span className="text-xs hidden sm:inline px-1">──高概率接续──&gt;</span>
                                        <ArrowRight className="w-4 h-4 sm:hidden mx-1" />
                                    </div>
                                    <div className="flex items-center gap-2 shrink-0 mt-2 sm:mt-0">
                                        <span className="font-bold text-purple-700 bg-purple-100 px-3 py-1.5 rounded-lg border border-purple-200 shadow-sm cursor-pointer hover:bg-purple-200 transition-colors">
                                            进入 专精特新中小企业
                                        </span>
                                    </div>
                                </div>
                            </div>

                            <p className="text-[11px] text-slate-400 text-right mt-2">* 点击上方节点可查看政策摘要并直接跳转</p>
                        </div>
                    </div>

                    {/* 7. Materials & Workflow */}
                    <div className="bg-white rounded-2xl shadow-sm border border-adaptive-border p-5">
                        <h2 className="text-sm font-bold text-brand-deep mb-4 border-b border-adaptive-border-light pb-2">提交流程与节点</h2>

                        <div className="space-y-4">
                            {policy.process.map((step: any, i: number) => (
                                <div key={i} className="flex gap-3">
                                    <div className="flex flex-col items-center">
                                        <div className={`w-6 h-6 rounded-full flex items-center justify-center text-[10px] font-bold border ${step.status === 'past' ? 'bg-green-500/10 border-green-500/30 text-green-600' : step.status === 'pending' ? 'bg-brand-tech text-white border-brand-tech shadow-md' : 'bg-gray-50 border-gray-200 text-gray-400'}`}>
                                            {step.step}
                                        </div>
                                        {i < policy.process.length - 1 && <div className={`w-0.5 h-8 ${step.status === 'past' ? 'bg-green-500/30' : 'bg-gray-100'} mt-1`}></div>}
                                    </div>
                                    <div className="pt-0.5">
                                        <div className={`text-sm font-bold ${step.status === 'pending' ? 'text-brand-deep' : 'text-adaptive-text'}`}>{step.title}</div>
                                        <div className="text-xs text-adaptive-text-muted">{step.date}</div>
                                    </div>
                                </div>
                            ))}
                        </div>
                    </div>

                </div>
            </div>

            {/* Pad the bottom so the main content isn't hidden under the fixed bar */}
            <div className="h-24 md:h-20"></div>

            {/* Sticky Bottom Action Bar */}
            <div className="fixed bottom-0 left-0 w-full bg-white border-t border-adaptive-border shadow-[0_-10px_30px_rgba(0,0,0,0.06)] z-50 p-4 md:px-8">
                <div className="max-w-7xl mx-auto flex flex-col md:flex-row items-center justify-between gap-4">
                    <div className="flex items-center gap-3 w-full md:w-auto overflow-hidden">
                        <div className="shrink-0 flex items-center justify-center w-12 h-12 rounded-full bg-brand-tech/10 border border-brand-tech/20">
                            <Target className="w-6 h-6 text-brand-tech" />
                        </div>
                        <div className="flex flex-col">
                            <span className="text-sm font-bold text-brand-deep">我的匹配度: <span className="text-xl text-brand-tech font-black">{policy.matchScore}%</span></span>
                            <span className="text-xs text-adaptive-text-muted truncate max-w-[300px] md:max-w-[400px]">
                                <span className="font-bold text-red-500 mr-1">卡点:</span>{primaryBlockerText}
                                {primaryBlocker?.gap && (
                                    <>
                                        <span className="mx-1 opacity-50">|</span>
                                        <span className="text-brand-tech font-bold">建议:</span>{primaryBlocker.gap}
                                    </>
                                )}
                            </span>
                        </div>
                    </div>

                    <div className="flex items-center gap-3 w-full md:w-auto shrink-0">
                        <button className="flex-1 md:flex-none flex items-center justify-center gap-2 px-6 py-3 rounded-lg border border-adaptive-border text-slate-700 font-bold hover:bg-slate-50 hover:border-slate-300 transition-all">
                            <Star className="w-4 h-4 text-orange-400" />
                            收藏政策
                        </button>
                        <button
                            onClick={() => handleGenerateMaterial(false)}
                            disabled={isGeneratingMaterial}
                            title={!generatedApplicationId && !canGenerateMaterial ? primaryBlockerText : undefined}
                            className={`flex-1 md:flex-none flex items-center justify-center gap-2 px-6 py-3 rounded-lg text-white font-bold shadow-lg transition-all ring-offset-2 hover:ring-2 disabled:opacity-60 disabled:cursor-not-allowed ${
                                !generatedApplicationId && isTestGenerate
                                    ? 'bg-amber-500 shadow-amber-500/20 hover:bg-amber-600 hover:ring-amber-500'
                                    : 'bg-brand-tech shadow-brand-tech/30 hover:bg-blue-600 hover:ring-brand-tech'
                            }`}
                        >
                            <ArrowDownToLine className="w-4 h-4" />
                            {isGeneratingMaterial ? '生成中...' : generatedApplicationId ? '查看申报材料' : canGenerateMaterial ? '生成申报材料' : '测试生成'}
                        </button>
                        {generatedApplicationId && (
                            <button
                                onClick={() => handleGenerateMaterial(true)}
                                disabled={isGeneratingMaterial}
                                title={!canGenerateMaterial ? primaryBlockerText : undefined}
                                className="flex-1 md:flex-none flex items-center justify-center gap-2 px-4 py-3 rounded-lg border border-brand-tech text-brand-tech font-bold hover:bg-brand-tech/5 transition-all disabled:opacity-60 disabled:cursor-not-allowed"
                            >
                                <Sparkles className="w-4 h-4" />
                                {canGenerateMaterial ? '重新生成' : '测试重生成'}
                            </button>
                        )}
                    </div>
                </div>
            </div>

        </div>
    );
}
