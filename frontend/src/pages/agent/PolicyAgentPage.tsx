import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
    Activity,
    ArrowRight,
    Bot,
    CheckCircle2,
    CircleAlert,
    Download,
    FileCheck2,
    GitBranch,
    Gauge,
    Loader2,
    Send,
    ShieldCheck,
    Sparkles,
    Target,
    Upload,
    Workflow,
    X,
} from 'lucide-react';

import { AgentService } from '../../services/agentService';
import { ApplicationService } from '../../services/applicationService';
import type { FilledApplicationForm, FilledFormField, GeneratedFormFile, MaterialDetailData } from '../../types/application';
import type { ApplicationFormAnalyzeResult } from '../../services/applicationService';
import type {
    AgentAnalysisBlock,
    AgentEvidenceMatrix,
    AgentExecutionStep,
    AgentFieldEvidenceItem,
    AgentFieldEvidenceMatrix,
    AgentGapAnalysis,
    AgentGrowthPath,
    AgentMaterialGapMatrix,
    AgentRecommendation,
    AgentResponse,
    AgentToolStep,
} from '../../services/agentService';

type ChatMessage = {
    id: string;
    role: 'user' | 'assistant';
    content: string;
    response?: AgentResponse;
};

const AGENT_SESSION_STORAGE_KEY = 'policy_agent_session_id';

const QUICK_PROMPTS = [
    '帮我看看现在最适合申报什么政策',
    '我现在缺哪些材料，先补什么',
    '帮我规划下一步申报路径',
    '从知识图谱看这些政策有什么关系',
];

function createWelcomeMessage(): ChatMessage {
    return {
        id: 'welcome',
        role: 'assistant',
        content: '我是申报智能体。现在会先让大模型理解问题并规划工具，再读取画像、材料、匹配结果和知识图谱，最后由大模型基于真实结果回答。',
    };
}

function scoreLabel(score?: number | null) {
    if (score === null || score === undefined) return '待计算';
    return `${Math.round(score)}%`;
}

function scoreClass(score?: number | null) {
    if (score === null || score === undefined) return 'bg-slate-100 text-slate-500';
    if (score >= 80) return 'bg-emerald-50 text-emerald-700';
    if (score >= 50) return 'bg-amber-50 text-amber-700';
    return 'bg-slate-100 text-slate-500';
}

function statusClass(status: AgentToolStep['status']) {
    if (status === 'done' || status === 'ready') return 'text-emerald-700 bg-emerald-50';
    if (status === 'blocked') return 'text-red-700 bg-red-50';
    if (status === 'fallback' || status === 'partial' || status === 'pending') return 'text-amber-700 bg-amber-50';
    return 'text-slate-600 bg-slate-100';
}

function severityClass(severity?: string) {
    if (severity === 'high') return 'bg-red-50 text-red-700 border-red-100';
    if (severity === 'medium') return 'bg-amber-50 text-amber-700 border-amber-100';
    return 'bg-slate-50 text-slate-600 border-slate-100';
}

function traceLabel(stage: string) {
    const map: Record<string, string> = {
        planner: '规划',
        profile: '画像',
        materials: '材料',
        matching: '匹配',
        gap_analysis: '缺口',
        growth_path: '路径',
        knowledge_graph: '图谱',
        final_answer: '回答',
        direct_answer: '直答',
        tools: '工具',
        llm_config: '模型',
    };
    return map[stage] || stage;
}

function statusLabel(status?: string) {
    if (status === 'done') return '完成';
    if (status === 'partial') return '部分完成';
    if (status === 'pending') return '待触发';
    if (status === 'ready') return '可执行';
    if (status === 'blocked') return '阻塞';
    if (status === 'failed') return '失败';
    if (status === 'empty') return '为空';
    if (status === 'fallback') return '兜底';
    return status || '待处理';
}

function formAgentStatusClass(status?: string) {
    if (status === 'done') return 'border-emerald-100 bg-emerald-50 text-emerald-700';
    if (status === 'partial') return 'border-amber-100 bg-amber-50 text-amber-700';
    if (status === 'fallback' || status === 'timeout' || status === 'error' || status === 'failed') {
        return 'border-red-100 bg-red-50 text-red-700';
    }
    return 'border-slate-100 bg-slate-50 text-slate-600';
}

function formAgentStatusLabel(status?: string) {
    if (status === 'done') return '完成';
    if (status === 'partial') return '部分完成';
    if (status === 'fallback') return '降级';
    if (status === 'timeout') return '超时';
    if (status === 'error' || status === 'failed') return '失败';
    return status || '未知';
}

function sourceTypeLabel(sourceType?: string) {
    if (sourceType === 'uploaded_material') return '上传材料';
    if (sourceType === 'generated_from_materials') return '材料生成';
    if (sourceType === 'enterprise_profile') return '企业画像';
    if (sourceType === 'policy') return '政策原文';
    if (sourceType === 'none') return '无证据';
    return sourceType || '来源未知';
}

function readableDate(value?: string | null) {
    if (!value) return '';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return '';
    return `${date.getHours().toString().padStart(2, '0')}:${date.getMinutes().toString().padStart(2, '0')}`;
}

function blockerTypeLabel(type?: string) {
    if (type === 'material') return '材料';
    if (type === 'qualification') return '资质';
    if (type === 'condition') return '条件';
    return '证据';
}

function isWeakAgentContent(content?: string) {
    if (!content) return false;
    return [
        '大模型没有返回有效回答',
        '最终回答失败',
        '不继续用模板冒充回答',
        '请稍后重试',
    ].some((text) => content.includes(text));
}

function buildProfessionalAgentSummary(response: AgentResponse) {
    const top = response.recommendations?.[0];
    if (!top) {
        return response.content || '本轮已完成智能体分析，但当前没有形成可推荐的政策结果。建议先运行一次政策匹配，再继续做申报判断。';
    }

    if (response.intent?.code === 'material_gap') {
        const blocks = getMaterialGapDisplayBlocks(response);
        const materialBlock = blocks.find((block) => block.title.includes('待补材料') || block.title.includes('缺失材料'));
        const riskBlock = blocks.find((block) => block.title.includes('条件') || block.title.includes('资格'));
        const materialCount = countRealGapItems(materialBlock?.items || []);
        const riskCount = countRealGapItems(riskBlock?.items || []);
        const materialNames = (materialBlock?.items || [])
            .filter((item) => !isNoGapPlaceholder(item))
            .map((item) => item.split('：')[0])
            .slice(0, 4);
        const namesText = materialNames.length
            ? materialNames.join('；')
            : '政策材料清单、企业资质证明、项目成果佐证和申报表单';
        return `针对首推政策《${top.title}》，当前要分清两件事：待补材料模板 ${materialCount} 项，条件/资格风险 ${riskCount} 项。建议先补材料包：${namesText}。这里的“待补材料模板”不等同于申报条件未通过。`;
    }

    const gapCount = (top.missing_materials || []).length + (top.gap_items || []).length;
    const score = scoreLabel(top.score);
    const gapText = gapCount
        ? `提交前建议先处理 ${gapCount} 个材料或条件缺口。`
        : '当前未识别出明显硬性缺口，可以进入申报材料准备和政策原文复核。';

    return `已完成画像、材料、政策匹配和知识图谱工具分析。当前首推《${top.title}》，匹配度 ${score}。${gapText}`;
}

function displayMessageContent(message: ChatMessage) {
    if (!message.response) return message.content;
    if (message.response.final_answer_fallback || isWeakAgentContent(message.content)) {
        return buildProfessionalAgentSummary(message.response);
    }
    return message.content;
}

function isNoGapPlaceholder(text?: string) {
    return Boolean(text && (text.includes('暂未识别') || text.includes('未识别到明确')));
}

function countRealGapItems(items: string[]) {
    return items.filter((item) => item && !isNoGapPlaceholder(item)).length;
}

function getMaterialGapDisplayBlocks(response: AgentResponse): AgentAnalysisBlock[] {
    const structuredBlocks = (response.analysis_blocks || []).filter(
        (block) =>
            block.title.includes('待补材料') ||
            block.title.includes('材料对账') ||
            block.title.includes('缺失材料') ||
            block.title.includes('条件/资格') ||
            block.title.includes('已识别佐证') ||
            block.title.includes('处理顺序'),
    );
    if (structuredBlocks.length) return structuredBlocks;

    const blockers = response.gap_analysis?.blockers || [];
    if (blockers.length) {
        const materialItems: string[] = [];
        const riskItems: string[] = [];

        blockers.forEach((item) => {
            const name = item.required_value || item.gap_desc || item.dimension || '待补充材料';
            const suggestion = item.suggestion || '上传或整理对应证明材料';
            const row = `${name}：${suggestion}`;
            if (item.type === 'material' || item.dimension === 'required_material') {
                materialItems.push(row);
            } else {
                riskItems.push(row);
            }
        });

        return [
            {
                title: '待补材料模板',
                items: materialItems.length ? materialItems : ['暂未识别到明确待补材料模板。'],
            },
            {
                title: '条件/资格风险',
                items: riskItems.length ? riskItems : ['未识别到明确的条件/资格风险；仍需以政策原文和申报系统为准。'],
            },
        ];
    }

    const top = response.recommendations?.[0];
    const fallbackMaterials = [
        ...((top?.missing_materials || []).map((item) => `${item}：上传或整理该项申报材料`)),
        ...((top?.gap_items || []).map((item) => `${item.required || item.gap_desc}：${item.suggestion || '补充对应证明材料'}`)),
    ];

    return [
        {
            title: '待补材料模板',
            items: fallbackMaterials.length ? fallbackMaterials : ['暂未识别到明确待补材料模板。'],
        },
        {
            title: '条件/资格风险',
            items: ['未识别到明确的条件/资格风险；仍需以政策原文和申报系统为准。'],
        },
    ];
}

function isAgentResponse(value: unknown): value is AgentResponse {
    if (!value || typeof value !== 'object') return false;
    const maybe = value as Partial<AgentResponse>;
    return maybe.type === 'policy_application_agent' && typeof maybe.content === 'string';
}

function CompactResponseNotes({ response }: { response: AgentResponse }) {
    const isMaterialGap = response.intent?.code === 'material_gap';
    if (isMaterialGap) {
        const blocks = getMaterialGapDisplayBlocks(response).slice(0, 3);
        if (!blocks.length) return null;
        return (
            <div className="mt-3 space-y-2 rounded-lg bg-slate-50 px-3 py-2 text-xs font-semibold leading-relaxed text-slate-600">
                {blocks.map((block) => (
                    <div key={block.title}>
                        <div className="mb-1 text-xs font-black text-slate-900">{block.title}</div>
                        <div className="space-y-1">
                            {(block.items || []).slice(0, block.title.includes('待补材料') ? 8 : 4).map((note, index) => (
                                <div key={`${block.title}-${note}-${index}`} className="flex gap-1.5">
                                    <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-blue-500" />
                                    <span>{note}</span>
                                </div>
                            ))}
                        </div>
                    </div>
                ))}
            </div>
        );
    }

    const notes = (response.analysis_blocks || [])
        .flatMap((block) => block.items || [])
        .filter(Boolean)
        .slice(0, 3);

    if (!notes.length) return null;
    return (
        <div className="mt-3 rounded-lg bg-slate-50 px-3 py-2 text-xs font-semibold leading-relaxed text-slate-600">
            {notes.map((note, index) => (
                <div key={`${note}-${index}`} className="flex gap-1.5">
                    <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-blue-500" />
                    <span className="line-clamp-2">{note}</span>
                </div>
            ))}
        </div>
    );
}

function ToolSteps({ steps }: { steps: AgentToolStep[] }) {
    return (
        <div className="space-y-2">
            {steps.map((step) => (
                <div key={`${step.name}-${step.detail}`} className="rounded-lg border border-slate-200 bg-white p-3">
                    <div className="mb-1 flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2 text-xs font-black text-slate-900">
                            {step.status === 'done' ? (
                                <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                            ) : (
                                <CircleAlert className="h-3.5 w-3.5 text-amber-600" />
                            )}
                            {step.name}
                        </div>
                        <span className={`rounded-full px-2 py-0.5 text-[11px] font-black ${statusClass(step.status)}`}>
                            {step.status}
                        </span>
                    </div>
                    <p className="text-xs font-semibold leading-relaxed text-slate-500">{step.detail}</p>
                </div>
            ))}
        </div>
    );
}

function TraceSteps({ response }: { response: AgentResponse }) {
    return (
        <div className="space-y-2">
            {(response.agent_trace || []).map((step, index) => (
                <div key={`${step.stage}-${index}`} className="rounded-lg border border-slate-200 bg-white p-3">
                    <div className="mb-1 flex items-center justify-between gap-2">
                        <div className="text-xs font-black text-slate-900">{step.stage}</div>
                        <span className={`rounded-full px-2 py-0.5 text-[11px] font-black ${statusClass(step.status)}`}>
                            {step.status}
                        </span>
                    </div>
                    <p className="text-xs font-semibold leading-relaxed text-slate-500">
                        {step.model ? `${step.model} · ` : ''}
                        {step.summary}
                    </p>
                </div>
            ))}
        </div>
    );
}

function AgentPipeline({ response }: { response: AgentResponse }) {
    const trace = response.agent_trace || [];
    const steps = trace.length ? trace : response.tool_steps.map((step) => ({
        stage: step.name,
        status: step.status,
        model: null,
        summary: step.detail,
    }));

    return (
        <div className="rounded-2xl border border-slate-200/80 bg-white p-4 shadow-sm shadow-slate-200/50">
            <div className="mb-3 flex items-center justify-between">
                <div className="flex items-center gap-2 text-sm font-black text-slate-900">
                    <Workflow className="h-4 w-4 text-blue-600" />
                    执行链路
                </div>
                <span className="rounded-full bg-slate-100 px-2 py-1 text-[11px] font-black text-slate-500">
                    {steps.length} 步
                </span>
            </div>
            <div className="grid gap-2 sm:grid-cols-2">
                {steps.slice(0, 8).map((step, index) => (
                    <div key={`${step.stage}-${index}`} className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                        <div className="mb-1 flex items-center justify-between gap-2">
                            <div className="flex min-w-0 items-center gap-2">
                                <span className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[11px] font-black ${
                                    step.status === 'done'
                                        ? 'bg-emerald-600 text-white'
                                        : step.status === 'blocked' || step.status === 'failed'
                                          ? 'bg-red-600 text-white'
                                          : 'bg-slate-300 text-slate-700'
                                }`}>
                                    {index + 1}
                                </span>
                                <span className="truncate text-xs font-black text-slate-900">{traceLabel(step.stage)}</span>
                            </div>
                            <span className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] font-black ${statusClass(step.status)}`}>
                                {statusLabel(step.status)}
                            </span>
                        </div>
                        <p className="line-clamp-2 text-[11px] font-semibold leading-relaxed text-slate-500">
                            {step.model ? `${step.model} · ` : ''}
                            {step.summary}
                        </p>
                    </div>
                ))}
            </div>
        </div>
    );
}

function formatAgentInput(value: unknown): string {
    if (!value) return '';
    if (typeof value === 'string') return value;
    try {
        return JSON.stringify(value);
    } catch {
        return String(value);
    }
}

function MultiAgentExecutionChain({ steps }: { steps?: AgentExecutionStep[] }) {
    if (!steps?.length) return null;

    return (
        <div className="rounded-3xl border border-white/80 bg-white/90 p-4 shadow-[0_18px_55px_rgba(15,23,42,0.08)] ring-1 ring-blue-100/50 backdrop-blur-xl">
            <div className="mb-3 flex items-center justify-between gap-3">
                <div>
                    <div className="flex items-center gap-2 text-sm font-black text-slate-900">
                        <Bot className="h-4 w-4 text-purple-600" />
                        多智能体执行链
                    </div>
                    <p className="mt-1 text-xs font-semibold text-slate-500">
                        展示本轮从政策锁定、材料理解、证据匹配到填表复核的实际分工。
                    </p>
                </div>
                <span className="shrink-0 rounded-full bg-purple-50 px-2 py-1 text-[11px] font-black text-purple-700">
                    {steps.length} 个 Agent
                </span>
            </div>

            <div className="space-y-2">
                {steps.map((step, index) => {
                    const inputPreview = formatAgentInput(step.input);
                    return (
                        <div key={`${step.id}-${index}`} className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                            <div className="mb-2 flex items-start justify-between gap-2">
                                <div className="flex min-w-0 items-start gap-2">
                                    <span className={`mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[11px] font-black ${
                                        step.status === 'done' || step.status === 'ready'
                                            ? 'bg-emerald-600 text-white'
                                            : step.status === 'fallback' || step.status === 'partial'
                                              ? 'bg-amber-500 text-white'
                                              : step.status === 'failed' || step.status === 'blocked'
                                                ? 'bg-red-600 text-white'
                                                : 'bg-slate-300 text-slate-700'
                                    }`}>
                                        {index + 1}
                                    </span>
                                    <div className="min-w-0">
                                        <div className="truncate text-xs font-black text-slate-950">{step.name}</div>
                                        <div className="mt-0.5 line-clamp-1 text-[11px] font-semibold text-slate-500">{step.role}</div>
                                    </div>
                                </div>
                                <span className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] font-black ${statusClass(step.status)}`}>
                                    {statusLabel(step.status)}
                                </span>
                            </div>
                            <div className="grid gap-2 text-[11px] font-semibold leading-relaxed text-slate-600">
                                {step.model ? (
                                    <div className="rounded-md bg-white px-2 py-1 text-slate-500">模型/工具：{step.model}</div>
                                ) : null}
                                {inputPreview ? (
                                    <div className="line-clamp-2 rounded-md bg-white px-2 py-1">输入：{inputPreview}</div>
                                ) : null}
                                {step.output ? (
                                    <div className="rounded-md bg-white px-2 py-1 text-slate-700">产出：{step.output}</div>
                                ) : null}
                            </div>
                        </div>
                    );
                })}
            </div>
        </div>
    );
}

function evidenceStatusClass(status?: string) {
    if (status === 'covered') return 'border-emerald-100 bg-emerald-50 text-emerald-700';
    if (status === 'missing') return 'border-red-100 bg-red-50 text-red-700';
    if (status === 'form_flow') return 'border-blue-100 bg-blue-50 text-blue-700';
    if (status === 'risk') return 'border-amber-100 bg-amber-50 text-amber-700';
    return 'border-slate-100 bg-slate-50 text-slate-600';
}

const INTERNAL_REQUIREMENT_LABELS: Record<string, string> = {
    application_form: '申报表模板或官网填报申请表',
    application_template: '申报表模板或官网填报申请表',
    summary_table: '汇总表模板或官网填报表',
    commitment_letter: '承诺书模板',
    official_explicit: '官方原文明确列出的材料项',
    official_required: '官方必交材料',
    official_conditional: '官方条件性材料',
    official_optional: '官方可选材料',
    official_supplementary: '官方补充材料',
};

const INTERNAL_UPLOAD_PLACEHOLDERS = new Set([
    'official_explicit',
    'official_required',
    'official_conditional',
    'official_optional',
    'official_supplementary',
    'official_text',
    'official_attachment',
    'required_material',
    'material',
]);

function internalRequirementKey(text: string): string {
    return text.trim().toLowerCase().replace(/[\s-]+/g, '_');
}

function userFacingRequirement(text?: string | null): string {
    const raw = (text || '').trim();
    if (!raw) return '';
    return INTERNAL_REQUIREMENT_LABELS[internalRequirementKey(raw)] || raw;
}

function shouldHideUploadOption(text?: string | null): boolean {
    const key = internalRequirementKey(text || '');
    return INTERNAL_UPLOAD_PLACEHOLDERS.has(key);
}

function evidenceDisplayStatus(item: AgentEvidenceMatrix['items'][number]): string {
    const key = internalRequirementKey(item.requirement || '');
    if (key === 'application_form' || key === 'application_template') return 'form_flow';
    return item.status;
}

function evidenceDisplayStatusLabel(item: AgentEvidenceMatrix['items'][number]): string {
    const key = internalRequirementKey(item.requirement || '');
    if (key === 'application_form' || key === 'application_template') return '不是上传项';
    if (key === 'official_explicit') return '需查看原文清单';
    return item.status_label;
}

function EvidenceMatrixPanel({ matrix }: { matrix?: AgentEvidenceMatrix | null }) {
    if (!matrix?.items?.length) return null;
    const summary = matrix.summary || {};

    return (
        <div className="rounded-3xl border border-white/80 bg-white/90 p-4 shadow-[0_18px_55px_rgba(15,23,42,0.08)] ring-1 ring-blue-100/50 backdrop-blur-xl">
            <div className="mb-3 flex items-start justify-between gap-3">
                <div className="min-w-0">
                    <div className="flex items-center gap-2 text-sm font-black text-slate-900">
                        <ShieldCheck className="h-4 w-4 text-emerald-600" />
                        材料支撑关系
                    </div>
                    <p className="mt-1 line-clamp-2 text-xs font-semibold text-slate-500">
                        {matrix.policy_title ? `当前政策：${matrix.policy_title}` : '逐条查看材料如何支撑政策要求和下一步动作。'}
                    </p>
                </div>
                <span className="shrink-0 rounded-full bg-slate-100 px-2 py-1 text-[11px] font-black text-slate-600">
                    {summary.total ?? matrix.items.length} 项
                </span>
            </div>

            <div className="mb-3 grid grid-cols-4 gap-2 text-center">
                <div className="rounded-lg bg-emerald-50 px-2 py-2">
                    <div className="text-sm font-black text-emerald-700">{summary.covered ?? 0}</div>
                    <div className="text-[10px] font-bold text-emerald-700">已有佐证</div>
                </div>
                <div className="rounded-lg bg-red-50 px-2 py-2">
                    <div className="text-sm font-black text-red-700">{summary.missing ?? 0}</div>
                    <div className="text-[10px] font-bold text-red-700">待上传</div>
                </div>
                <div className="rounded-lg bg-blue-50 px-2 py-2">
                    <div className="text-sm font-black text-blue-700">{summary.form_flow ?? 0}</div>
                    <div className="text-[10px] font-bold text-blue-700">非上传项</div>
                </div>
                <div className="rounded-lg bg-amber-50 px-2 py-2">
                    <div className="text-sm font-black text-amber-700">{summary.risk ?? 0}</div>
                    <div className="text-[10px] font-bold text-amber-700">需复核</div>
                </div>
            </div>

            <div className="space-y-2">
                {matrix.items.slice(0, 8).map((item) => (
                    <div key={item.id} className="rounded-lg border border-slate-100 bg-slate-50 p-3">
                        <div className="mb-2 flex items-start justify-between gap-2">
                            <div className="min-w-0 text-xs font-black leading-relaxed text-slate-950">
                                {userFacingRequirement(item.requirement)}
                            </div>
                            <span className={`shrink-0 rounded-full border px-2 py-0.5 text-[11px] font-black ${evidenceStatusClass(evidenceDisplayStatus(item))}`}>
                                {evidenceDisplayStatusLabel(item)}
                            </span>
                        </div>
                        {item.matched_material_name ? (
                            <div className="mb-1 line-clamp-1 text-[11px] font-bold text-emerald-700">
                                佐证材料：{item.matched_material_name}
                            </div>
                        ) : null}
                        {item.evidence ? (
                            <div className="mb-1 line-clamp-2 text-[11px] font-semibold leading-relaxed text-slate-500">
                                证据：{item.evidence}
                            </div>
                        ) : null}
                        {item.action ? (
                            <div className="line-clamp-2 text-[11px] font-semibold leading-relaxed text-slate-600">
                                下一步：{item.action}
                            </div>
                        ) : null}
                    </div>
                ))}
                {matrix.items.length > 8 ? (
                    <div className="rounded-lg bg-slate-50 px-3 py-2 text-[11px] font-bold text-slate-500">
                        还有 {matrix.items.length - 8} 项材料支撑关系，后续可进入申报详情页展开查看。
                    </div>
                ) : null}
            </div>
        </div>
    );
}

function fieldEvidenceStatusClass(status?: string) {
    if (status === 'located' || status === 'written') return 'border-emerald-100 bg-emerald-50 text-emerald-700';
    if (status === 'image') return 'border-blue-100 bg-blue-50 text-blue-700';
    if (status === 'missing' || status === 'source_wrong' || status === 'skipped') return 'border-red-100 bg-red-50 text-red-700';
    if (status === 'needs_confirm' || status === 'written_review') return 'border-amber-100 bg-amber-50 text-amber-700';
    return 'border-slate-100 bg-slate-50 text-slate-600';
}

function materialGapCategoryClass(category?: string) {
    if (category === 'qualification') return 'border-red-100 bg-red-50 text-red-800';
    if (category === 'required') return 'border-orange-100 bg-orange-50 text-orange-800';
    if (category === 'field_evidence') return 'border-blue-100 bg-blue-50 text-blue-800';
    if (category === 'conditional') return 'border-purple-100 bg-purple-50 text-purple-800';
    return 'border-slate-100 bg-slate-50 text-slate-700';
}

type FieldEvidenceFeedbackStatus = 'source_correct' | 'source_wrong' | 'not_required';
type RightPanelTab = 'form' | 'field' | 'gap' | 'recommend' | 'chain';
type AnalyzeFormDialogState =
    | {
        type: 'success';
        policyTitle: string;
        result: ApplicationFormAnalyzeResult;
        imageCount: number;
    }
    | {
        type: 'error';
        policyTitle: string;
        message: string;
    }
    | null;

const RIGHT_PANEL_TABS: Array<{ key: RightPanelTab; label: string }> = [
    { key: 'form', label: '填报' },
    { key: 'field', label: '核验' },
    { key: 'gap', label: '缺口' },
    { key: 'recommend', label: '推荐' },
    { key: 'chain', label: '链路' },
];

function fieldFeedbackLabel(status?: string | null) {
    if (status === 'source_correct') return '用户确认：来源正确';
    if (status === 'source_wrong') return '用户反馈：来源不对';
    if (status === 'not_required') return '用户标记：无需填写';
    if (status === 'image_bound') return '用户指定：图片已绑定';
    return '';
}

function stripPendingValuePrefix(value?: string | null) {
    return value
        ? value.replace(/^(?:\u5f85\u786e\u8ba4|\u8bf7\u786e\u8ba4|\u5efa\u8bae\u786e\u8ba4)\s*[:\uff1a]\s*/, '')
        : value;
}

function applyFieldFeedbackStatus(item: AgentFieldEvidenceItem, status?: string): AgentFieldEvidenceItem {
    if (!status) return item;
    if (status === 'source_correct') {
        return {
            ...item,
            feedback_status: status,
            status: 'located',
            status_label: '\u5df2\u786e\u8ba4\u91c7\u7528',
            value: stripPendingValuePrefix(item.value),
            suggested_material: undefined,
            action: item.action || '\u7528\u6237\u5df2\u786e\u8ba4\u8be5\u5019\u9009\u6765\u6e90\u6b63\u786e\uff0c\u4e0b\u6b21\u751f\u6210\u5c06\u6b63\u5f0f\u91c7\u7528\u3002',
        };
    }
    if (status === 'not_required') {
        return {
            ...item,
            feedback_status: status,
            status: 'not_required',
            status_label: '\u65e0\u9700\u586b\u5199',
        };
    }
    return { ...item, feedback_status: status };
}

function RightPanelEmpty({ title, description }: { title: string; description: string }) {
    return (
        <div className="rounded-2xl border border-dashed border-slate-200 bg-white p-4 text-sm shadow-sm shadow-slate-200/50">
            <div className="font-black text-slate-800">{title}</div>
            <p className="mt-2 text-xs font-semibold leading-relaxed text-slate-500">{description}</p>
        </div>
    );
}

function AnalyzeFormResultDialog({
    dialog,
    onClose,
    onViewFields,
    onFill,
    isFilling,
}: {
    dialog: AnalyzeFormDialogState;
    onClose: () => void;
    onViewFields: () => void;
    onFill: () => void;
    isFilling: boolean;
}) {
    if (!dialog) return null;

    const isSuccess = dialog.type === 'success';
    const result = isSuccess ? dialog.result : null;
    const matrix = result?.field_evidence_matrix || null;
    const items = matrix?.items || [];
    const locatedCount = matrix?.summary?.located ?? items.filter((item) => ['located', 'image'].includes(item.status)).length;
    const needsConfirmCount = matrix?.summary?.needs_confirm ?? items.filter((item) => item.status === 'needs_confirm').length;
    const missingCount = matrix?.summary?.missing ?? items.filter((item) => item.status === 'missing').length;
    const previewItems = items
        .filter((item) => ['needs_confirm', 'missing', 'source_wrong', 'skipped'].includes(item.status))
        .slice(0, 5);

    return (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/35 px-4 py-6">
            <div className="w-full max-w-xl overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl">
                <div className={`px-5 py-4 ${isSuccess ? 'bg-emerald-50' : 'bg-red-50'}`}>
                    <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                            <div className={`text-sm font-black ${isSuccess ? 'text-emerald-800' : 'text-red-800'}`}>
                                {isSuccess ? '申报表字段解析完成' : '申报表字段解析失败'}
                            </div>
                            <p className="mt-1 line-clamp-2 text-xs font-semibold leading-relaxed text-slate-600">
                                {dialog.policyTitle || '当前申报政策'}
                            </p>
                        </div>
                        <button
                            type="button"
                            onClick={onClose}
                            className="rounded-lg p-1.5 text-slate-500 hover:bg-white/70 hover:text-slate-800"
                            aria-label="关闭解析结果"
                        >
                            <X className="h-4 w-4" />
                        </button>
                    </div>
                </div>

                {isSuccess && result ? (
                    <div className="p-5">
                        <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
                            <div className="rounded-xl bg-slate-50 px-3 py-3 text-center">
                                <div className="text-lg font-black text-slate-950">{result.field_count}</div>
                                <div className="text-[11px] font-bold text-slate-500">识别字段</div>
                            </div>
                            <div className="rounded-xl bg-blue-50 px-3 py-3 text-center">
                                <div className="text-lg font-black text-blue-700">{dialog.imageCount}</div>
                                <div className="text-[11px] font-bold text-blue-600">图片字段</div>
                            </div>
                            <div className="rounded-xl bg-emerald-50 px-3 py-3 text-center">
                                <div className="text-lg font-black text-emerald-700">{locatedCount}</div>
                                <div className="text-[11px] font-bold text-emerald-700">已定位</div>
                            </div>
                            <div className="rounded-xl bg-amber-50 px-3 py-3 text-center">
                                <div className="text-lg font-black text-amber-700">{needsConfirmCount}</div>
                                <div className="text-[11px] font-bold text-amber-700">待确认</div>
                            </div>
                            <div className="rounded-xl bg-red-50 px-3 py-3 text-center">
                                <div className="text-lg font-black text-red-700">{missingCount}</div>
                                <div className="text-[11px] font-bold text-red-700">缺依据</div>
                            </div>
                        </div>

                        <div className="mt-4 rounded-xl border border-slate-100 bg-slate-50 p-3">
                            <div className="mb-2 text-xs font-black text-slate-900">下一步建议</div>
                            <p className="text-xs font-semibold leading-relaxed text-slate-600">
                                已完成字段地图扫描。建议先查看待确认/缺依据字段，确认候选来源后再点击智能填表生成成品版申报表。
                            </p>
                        </div>

                        <div className="mt-4">
                            <div className="mb-2 text-xs font-black text-slate-900">待处理字段预览</div>
                            {previewItems.length ? (
                                <div className="max-h-56 space-y-2 overflow-y-auto pr-1">
                                    {previewItems.map((item) => (
                                        <div key={item.id} className="rounded-lg border border-slate-100 bg-white px-3 py-2">
                                            <div className="flex items-start justify-between gap-2">
                                                <div className="min-w-0 text-xs font-black text-slate-950">
                                                    {item.field_label || '未命名字段'}
                                                </div>
                                                <span className={`shrink-0 rounded-full border px-2 py-0.5 text-[11px] font-black ${fieldEvidenceStatusClass(item.status)}`}>
                                                    {item.status_label || item.status}
                                                </span>
                                            </div>
                                            {item.value ? (
                                                <div className="mt-1 line-clamp-1 text-[11px] font-semibold text-slate-600">
                                                    候选值：{item.value}
                                                </div>
                                            ) : null}
                                            {item.suggested_material || item.missing_reason ? (
                                                <div className="mt-1 line-clamp-2 text-[11px] font-semibold leading-relaxed text-red-600">
                                                    {item.suggested_material || item.missing_reason}
                                                </div>
                                            ) : null}
                                        </div>
                                    ))}
                                </div>
                            ) : (
                                <div className="rounded-lg bg-emerald-50 px-3 py-2 text-xs font-bold text-emerald-700">
                                    暂无待确认或缺依据字段，可以继续智能填表。
                                </div>
                            )}
                        </div>
                    </div>
                ) : (
                    <div className="p-5">
                        <div className="rounded-xl border border-red-100 bg-red-50 px-3 py-3 text-sm font-semibold leading-relaxed text-red-700">
                            {dialog.type === 'error' ? dialog.message : ''}
                        </div>
                    </div>
                )}

                <div className="flex flex-wrap justify-end gap-2 border-t border-slate-100 bg-slate-50 px-5 py-3">
                    <button
                        type="button"
                        onClick={onClose}
                        className="rounded-lg border border-slate-200 bg-white px-4 py-2 text-xs font-black text-slate-600 hover:bg-slate-100"
                    >
                        关闭
                    </button>
                    {isSuccess ? (
                        <>
                            <button
                                type="button"
                                onClick={onViewFields}
                                className="rounded-lg border border-blue-200 bg-white px-4 py-2 text-xs font-black text-blue-700 hover:bg-blue-50"
                            >
                                查看字段核验
                            </button>
                            <button
                                type="button"
                                onClick={onFill}
                                disabled={isFilling}
                                className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-xs font-black text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-60"
                            >
                                {isFilling ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
                                继续智能填表
                            </button>
                        </>
                    ) : null}
                </div>
            </div>
        </div>
    );
}

function FieldEvidenceMatrixPanel({
    matrix,
    onUploadFieldMaterial,
    onSubmitFeedback,
    uploadingFieldId,
    savingFeedbackKey,
}: {
    matrix?: AgentFieldEvidenceMatrix | null;
    onUploadFieldMaterial?: (item: AgentFieldEvidenceItem) => void;
    onSubmitFeedback?: (item: AgentFieldEvidenceItem, status: FieldEvidenceFeedbackStatus) => void;
    uploadingFieldId?: string | null;
    savingFeedbackKey?: string | null;
}) {
    if (!matrix?.items?.length) return null;
    const summary = matrix.summary || {};
    const locatedItems = matrix.items.filter((item) => ['located', 'image', 'written', 'written_review'].includes(item.status));
    const missingItems = matrix.items.filter((item) => ['missing', 'needs_confirm', 'source_wrong', 'skipped'].includes(item.status));
    const hasLocatedItems = locatedItems.length > 0;
    const hasMissingItems = missingItems.length > 0;
    const useTwoColumns = hasLocatedItems && hasMissingItems;

    const renderItem = (item: AgentFieldEvidenceItem) => {
        const isLocated = ['located', 'image', 'written', 'written_review'].includes(item.status);
        const canConfirmSource = isLocated
            || item.status === 'needs_confirm'
            || Boolean(item.value || item.source_name || item.source_material_file_name || item.evidence);
        const isUploading = uploadingFieldId === item.id;
        const isSaving = Boolean(savingFeedbackKey?.startsWith(`${item.id}:`));
        const feedback = fieldFeedbackLabel(item.feedback_status);

        return (
            <div key={item.id} className="rounded-xl border border-slate-100 bg-slate-50/80 p-3">
                <div className="mb-2 flex items-start justify-between gap-2">
                    <div className="min-w-0 text-xs font-black leading-relaxed text-slate-950">
                        {item.field_label}
                    </div>
                    <span className={`shrink-0 rounded-full border px-2 py-0.5 text-[11px] font-black ${fieldEvidenceStatusClass(item.status)}`}>
                        {item.status_label}
                    </span>
                </div>
                {item.material_category_label ? (
                    <div className={`mb-1 inline-flex rounded-full border px-2 py-0.5 text-[11px] font-black ${materialGapCategoryClass(item.material_category || undefined)}`}>
                        {item.material_category_label}
                    </div>
                ) : null}
                {item.value ? (
                    <div className="mb-1 line-clamp-2 text-[11px] font-semibold leading-relaxed text-slate-700">
                        填写值：{item.value}
                    </div>
                ) : null}
                {item.source_name ? (
                    <div className="mb-1 line-clamp-1 text-[11px] font-bold text-emerald-700">
                        来源：{item.source_name}
                    </div>
                ) : null}
                {item.source_material_file_name || item.source_material_name ? (
                    <div className="mb-1 rounded-lg border border-blue-100 bg-white px-2 py-1 text-[11px] font-bold leading-relaxed text-blue-700">
                        候选材料：{item.source_material_file_name || item.source_material_name}
                        {item.source_material_status_label ? `（${item.source_material_status_label}）` : ''}
                    </div>
                ) : null}
                {item.source_evidence_terms?.length ? (
                    <div className="mb-1 line-clamp-1 text-[11px] font-semibold text-blue-600">
                        可用线索：{item.source_evidence_terms.slice(0, 3).join('、')}
                    </div>
                ) : null}
                {item.evidence ? (
                    <div className="mb-1 line-clamp-2 text-[11px] font-semibold leading-relaxed text-slate-500">
                        依据：{item.evidence}
                    </div>
                ) : null}
                {item.missing_reason && !isLocated ? (
                    <div className="mb-1 line-clamp-2 text-[11px] font-semibold leading-relaxed text-orange-700">
                        缺口原因：{item.missing_reason}
                    </div>
                ) : null}
                {item.suggested_material ? (
                    <div className="mb-1 line-clamp-2 text-[11px] font-semibold leading-relaxed text-red-700">
                        建议上传：{item.suggested_material}
                    </div>
                ) : null}
                {item.action ? (
                    <div className="line-clamp-2 text-[11px] font-semibold leading-relaxed text-slate-600">
                        下一步：{item.action}
                    </div>
                ) : null}
                {feedback ? (
                    <div className="mt-2 rounded-lg border border-blue-100 bg-white px-2 py-1 text-[11px] font-black text-blue-700">
                        {feedback}
                    </div>
                ) : null}
                {(onUploadFieldMaterial || onSubmitFeedback) ? (
                    <div className="mt-2 flex flex-wrap gap-2">
                        {onUploadFieldMaterial ? (
                            <button
                                type="button"
                                onClick={() => onUploadFieldMaterial(item)}
                                disabled={isUploading || isSaving}
                                className="inline-flex items-center gap-1 rounded-md border border-blue-200 bg-white px-2 py-1 text-[11px] font-black text-blue-700 hover:bg-blue-50 disabled:cursor-not-allowed disabled:opacity-60"
                            >
                                {isUploading ? <Loader2 className="h-3 w-3 animate-spin" /> : <Upload className="h-3 w-3" />}
                                {isLocated ? '补充材料' : '上传材料'}
                            </button>
                        ) : null}
                        {onSubmitFeedback && canConfirmSource ? (
                            <>
                                <button
                                    type="button"
                                    onClick={() => onSubmitFeedback(item, 'source_correct')}
                                    disabled={isSaving || isUploading}
                                    className="rounded-md border border-emerald-200 bg-white px-2 py-1 text-[11px] font-black text-emerald-700 hover:bg-emerald-50 disabled:cursor-not-allowed disabled:opacity-60"
                                >
                                    来源正确
                                </button>
                                <button
                                    type="button"
                                    onClick={() => onSubmitFeedback(item, 'source_wrong')}
                                    disabled={isSaving || isUploading}
                                    className="rounded-md border border-red-200 bg-white px-2 py-1 text-[11px] font-black text-red-700 hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-60"
                                >
                                    来源不对
                                </button>
                            </>
                        ) : null}
                        {onSubmitFeedback ? (
                            <button
                                type="button"
                                onClick={() => onSubmitFeedback(item, 'not_required')}
                                disabled={isSaving || isUploading}
                                className="rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] font-black text-slate-600 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60"
                            >
                                无需填写
                            </button>
                        ) : null}
                    </div>
                ) : null}
            </div>
        );
    };

    return (
        <div className="rounded-2xl border border-slate-200/80 bg-white p-4 shadow-sm shadow-slate-200/50">
            <div className="mb-3 flex items-start justify-between gap-3">
                <div className="min-w-0">
                    <div className="flex items-center gap-2 text-sm font-black text-slate-900">
                        <FileCheck2 className="h-4 w-4 text-blue-600" />
                        申请表字段核验
                    </div>
                    <p className="mt-1 line-clamp-2 text-xs font-semibold text-slate-500">
                        {matrix.template_title || matrix.policy_title || '核对申请表字段来源、候选材料和待补依据。'}
                    </p>
                </div>
                <span className="shrink-0 rounded-full bg-slate-100 px-2 py-1 text-[11px] font-black text-slate-600">
                    {summary.total ?? matrix.items.length} 项字段
                </span>
            </div>

            <div className="mb-3 grid grid-cols-4 gap-2 text-center">
                <div className="rounded-xl border border-emerald-100 bg-emerald-50 px-2 py-2">
                    <div className="text-sm font-black text-emerald-700">{summary.located ?? 0}</div>
                    <div className="text-[10px] font-bold text-emerald-700">已定位</div>
                </div>
                <div className="rounded-xl border border-red-100 bg-red-50 px-2 py-2">
                    <div className="text-sm font-black text-red-700">{summary.missing ?? 0}</div>
                    <div className="text-[10px] font-bold text-red-700">缺依据</div>
                </div>
                <div className="rounded-xl border border-amber-100 bg-amber-50 px-2 py-2">
                    <div className="text-sm font-black text-amber-700">{summary.needs_confirm ?? 0}</div>
                    <div className="text-[10px] font-bold text-amber-700">待确认</div>
                </div>
                <div className="rounded-xl border border-blue-100 bg-blue-50 px-2 py-2">
                    <div className="text-sm font-black text-blue-700">{summary.image ?? 0}</div>
                    <div className="text-[10px] font-bold text-blue-700">图片字段</div>
                </div>
            </div>
            {summary.uploaded_candidates ? (
                <div className="mb-3 rounded-xl border border-blue-100 bg-blue-50 px-3 py-2 text-[11px] font-bold leading-relaxed text-blue-700">
                    已为 {summary.uploaded_candidates} 个字段找到上传材料候选；请重点核对候选材料是否真的对应该字段。
                </div>
            ) : null}

            <div className={`grid gap-3 ${useTwoColumns ? 'lg:grid-cols-2' : 'grid-cols-1'}`}>
                {hasLocatedItems ? (
                <div>
                    <div className="mb-2 text-xs font-black text-emerald-800">已填字段与来源</div>
                    <div className="space-y-2">
                        {locatedItems.slice(0, 6).map(renderItem)}
                    </div>
                </div>
                ) : null}
                {hasMissingItems ? (
                <div>
                    <div className="mb-2 text-xs font-black text-red-800">待确认/缺失字段</div>
                    <div className="space-y-2">
                        {missingItems.slice(0, 6).map(renderItem)}
                    </div>
                </div>
                ) : null}
                {!hasLocatedItems && !hasMissingItems ? (
                    <div className="rounded-xl border border-slate-100 bg-slate-50/80 px-3 py-2 text-[11px] font-bold text-slate-500">
                        暂无需要处理的字段核验结果。
                    </div>
                ) : null}
            </div>

            {matrix.items.length > 12 ? (
                <div className="mt-3 rounded-xl border border-slate-100 bg-slate-50/80 px-3 py-2 text-[11px] font-bold text-slate-500">
                    还有 {matrix.items.length - 12} 项字段核验结果，可进入申报详情页查看完整报告。
                </div>
            ) : null}
        </div>
    );
}

function DecisionBrief({
    response,
    onOpenPolicy,
    onGenerateMaterial,
    onOpenApplications,
    isGenerating,
}: {
    response: AgentResponse;
    onOpenPolicy: (policyId: string) => void;
    onGenerateMaterial: (item: AgentRecommendation) => void;
    onOpenApplications: () => void;
    isGenerating: boolean;
}) {
    const top = response.recommendations?.[0];
    const blockerCount = response.gap_analysis?.summary?.blocker_count ?? top?.gap_items?.length ?? 0;
    const highBlockerCount = response.gap_analysis?.summary?.high_blocker_count ?? 0;
    const materialCount = response.profile.material_count ?? response.gap_analysis?.summary?.material_count ?? 0;
    const generatedAt = readableDate(response.generated_at);

    return (
        <div className="relative overflow-hidden rounded-3xl border border-white/80 bg-[linear-gradient(135deg,rgba(255,255,255,0.96)_0%,rgba(239,246,255,0.92)_45%,rgba(236,253,245,0.82)_100%)] p-4 shadow-[0_20px_60px_rgba(37,99,235,0.12)] ring-1 ring-blue-100/70 backdrop-blur-xl">
            <div className="pointer-events-none absolute inset-x-0 top-0 h-1 bg-gradient-to-r from-blue-600 via-cyan-500 to-emerald-400" />
            <div className="mb-4 flex items-start justify-between gap-3">
                <div className="min-w-0">
                    <div className="mb-2 flex flex-wrap items-center gap-2">
                            <span className={`rounded-full px-2.5 py-1 text-xs font-black ${
                            response.llm_enabled ? 'bg-emerald-600 text-white shadow-sm shadow-emerald-200' : 'bg-red-600 text-white shadow-sm shadow-red-200'
                        }`}>
                            {response.llm_enabled ? '大模型已介入' : '大模型未启用'}
                        </span>
                        <span className="rounded-full bg-gradient-to-r from-blue-600 to-cyan-600 px-2.5 py-1 text-xs font-black text-white shadow-sm shadow-blue-200">
                            {response.intent.label}
                        </span>
                        {response.final_answer_fallback ? (
                            <span className="rounded-full border border-amber-100 bg-amber-50 px-2.5 py-1 text-xs font-black text-amber-700 shadow-sm">
                                工具结果兜底
                            </span>
                        ) : null}
                        {generatedAt ? (
                            <span className="rounded-full border border-white/80 bg-white/80 px-2.5 py-1 text-xs font-black text-slate-500 shadow-sm">
                                {generatedAt}
                            </span>
                        ) : null}
                    </div>
                    <h2 className="text-base font-black leading-snug text-slate-950">
                        {top ? `首推：${top.title}` : response.content}
                    </h2>
                    {top ? (
                        <p className="mt-1 text-xs font-semibold leading-relaxed text-slate-600">
                            {(top.reasons || []).slice(0, 2).join('；') || '已完成画像、材料和政策匹配分析。'}
                        </p>
                    ) : null}
                </div>
                {top ? (
                    <span className={`shrink-0 rounded-2xl px-3.5 py-2.5 text-base font-black shadow-sm ring-1 ring-white/80 ${scoreClass(top.score)}`}>
                        {scoreLabel(top.score)}
                    </span>
                ) : null}
            </div>

            <div className="mb-4 grid grid-cols-4 gap-2">
                <div className="rounded-2xl border border-white/80 bg-white/85 px-3 py-2 shadow-sm transition hover:-translate-y-0.5 hover:shadow-md">
                    <div className="flex items-center gap-1 text-[11px] font-bold text-slate-500">
                        <Gauge className="h-3.5 w-3.5" />
                        置信度
                    </div>
                    <div className="mt-1 text-base font-black text-slate-950">{Math.round(response.intent.confidence * 100)}%</div>
                </div>
                <div className="rounded-2xl border border-white/80 bg-white/85 px-3 py-2 shadow-sm transition hover:-translate-y-0.5 hover:shadow-md">
                    <div className="flex items-center gap-1 text-[11px] font-bold text-slate-500">
                        <FileCheck2 className="h-3.5 w-3.5" />
                        材料
                    </div>
                    <div className="mt-1 text-base font-black text-slate-950">{materialCount}</div>
                </div>
                <div className="rounded-2xl border border-white/80 bg-white/85 px-3 py-2 shadow-sm transition hover:-translate-y-0.5 hover:shadow-md">
                    <div className="flex items-center gap-1 text-[11px] font-bold text-slate-500">
                        <CircleAlert className="h-3.5 w-3.5" />
                        缺口
                    </div>
                    <div className="mt-1 text-base font-black text-slate-950">{blockerCount}</div>
                </div>
                <div className="rounded-2xl border border-white/80 bg-white/85 px-3 py-2 shadow-sm transition hover:-translate-y-0.5 hover:shadow-md">
                    <div className="flex items-center gap-1 text-[11px] font-bold text-slate-500">
                        <ShieldCheck className="h-3.5 w-3.5" />
                        高风险
                    </div>
                    <div className="mt-1 text-base font-black text-slate-950">{highBlockerCount}</div>
                </div>
            </div>

            {top ? (
                <div className="flex flex-wrap gap-2">
                    <button
                        onClick={() => onOpenPolicy(top.policy_id)}
                        className="inline-flex items-center gap-2 rounded-2xl bg-gradient-to-r from-blue-600 to-cyan-600 px-3.5 py-2 text-xs font-black text-white shadow-sm shadow-blue-200 transition hover:-translate-y-0.5 hover:shadow-md"
                    >
                        查看首推政策
                        <ArrowRight className="h-3.5 w-3.5" />
                    </button>
                    <button
                        onClick={() => onGenerateMaterial(top)}
                        disabled={isGenerating}
                        className="inline-flex items-center gap-2 rounded-2xl border border-emerald-200 bg-white px-3.5 py-2 text-xs font-black text-emerald-700 shadow-sm transition hover:-translate-y-0.5 hover:bg-emerald-50 hover:shadow-md disabled:cursor-not-allowed disabled:opacity-60"
                    >
                        {isGenerating ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FileCheck2 className="h-3.5 w-3.5" />}
                        生成材料清单
                    </button>
                    <button
                        onClick={onOpenApplications}
                        className="inline-flex items-center gap-2 rounded-2xl border border-white/80 bg-white/90 px-3.5 py-2 text-xs font-black text-slate-700 shadow-sm transition hover:-translate-y-0.5 hover:bg-white hover:shadow-md"
                    >
                        申报中心
                    </button>
                </div>
            ) : null}
        </div>
    );
}

function GapAnalysisPanel({
    gapAnalysis,
    onOpenPolicy,
}: {
    gapAnalysis: AgentGapAnalysis;
    onOpenPolicy: (policyId: string) => void;
}) {
    const blockers = gapAnalysis.blockers || [];
    const score = gapAnalysis.summary?.match_score ?? gapAnalysis.policy.match_score;

    return (
        <div className="rounded-2xl border border-slate-200/80 bg-white p-4 shadow-sm shadow-slate-200/50">
            <div className="mb-3 flex items-start justify-between gap-3">
                <div className="min-w-0">
                    <div className="mb-1 text-sm font-black text-slate-950">缺口分析</div>
                    <p className="line-clamp-2 text-xs font-semibold leading-relaxed text-slate-500">
                        {gapAnalysis.policy.title}
                    </p>
                </div>
                <span className={`shrink-0 rounded-full px-2 py-1 text-xs font-black ${scoreClass(score)}`}>
                    {scoreLabel(score)}
                </span>
            </div>

            <div className="mb-3 grid grid-cols-3 gap-2 text-center">
                <div className="rounded-xl border border-slate-100 bg-slate-50/80 px-2 py-2">
                    <div className="text-base font-black text-slate-950">{gapAnalysis.summary?.blocker_count ?? blockers.length}</div>
                    <div className="text-[11px] font-bold text-slate-500">缺口</div>
                </div>
                <div className="rounded-xl border border-red-100 bg-red-50 px-2 py-2">
                    <div className="text-base font-black text-red-700">{gapAnalysis.summary?.high_blocker_count ?? 0}</div>
                    <div className="text-[11px] font-bold text-red-600">高优先级</div>
                </div>
                <div className="rounded-xl border border-emerald-100 bg-emerald-50 px-2 py-2">
                    <div className="text-base font-black text-emerald-700">{gapAnalysis.summary?.ready_item_count ?? 0}</div>
                    <div className="text-[11px] font-bold text-emerald-700">已具备</div>
                </div>
            </div>

            <div className="space-y-2">
                {blockers.slice(0, 4).map((blocker, index) => (
                    <div key={`${blocker.gap_desc}-${index}`} className={`rounded-xl border p-3 ${severityClass(blocker.severity)}`}>
                        <div className="mb-1 flex items-center gap-2">
                            <span className="rounded-full bg-white/80 px-2 py-0.5 text-[11px] font-black">
                                {blockerTypeLabel(blocker.type)}
                            </span>
                            <span className="text-[11px] font-black uppercase">{blocker.severity}</span>
                        </div>
                        <div className="text-xs font-black leading-relaxed">{blocker.gap_desc}</div>
                        {blocker.suggestion ? (
                            <div className="mt-1 text-xs font-semibold leading-relaxed opacity-80">{blocker.suggestion}</div>
                        ) : null}
                    </div>
                ))}
                {!blockers.length ? (
                    <div className="rounded-xl border border-emerald-100 bg-emerald-50 p-3 text-xs font-bold text-emerald-700">
                        当前没有识别到强阻塞缺口，可以进入材料包预审。
                    </div>
                ) : null}
            </div>

            {gapAnalysis.next_actions?.length ? (
                <div className="mt-3 rounded-xl border border-slate-100 bg-slate-50/80 p-3">
                    <div className="mb-2 text-xs font-black text-slate-900">下一步</div>
                    <ul className="space-y-1 text-xs font-semibold leading-relaxed text-slate-600">
                        {gapAnalysis.next_actions.slice(0, 3).map((action, index) => (
                            <li key={`${action}-${index}`}>· {action}</li>
                        ))}
                    </ul>
                </div>
            ) : null}

            <button
                onClick={() => onOpenPolicy(gapAnalysis.policy.policy_id)}
                className="mt-3 flex w-full items-center justify-center gap-2 rounded-xl border border-blue-200 bg-blue-50 px-3 py-2 text-xs font-black text-blue-700 hover:bg-blue-100"
            >
                查看政策详情
                <ArrowRight className="h-3.5 w-3.5" />
            </button>
        </div>
    );
}

function MaterialGapMatrixPanel({ matrix }: { matrix?: AgentMaterialGapMatrix | null }) {
    if (!matrix?.sections?.length && !matrix?.items?.length) return null;
    const summary = matrix.summary || {};
    const sections = matrix.sections?.length
        ? matrix.sections
        : [
            {
                category: 'required',
                label: '待补材料',
                description: '需要上传或整理的材料。',
                priority: 1,
                count: matrix.items?.length || 0,
                items: matrix.items || [],
            },
        ];

    return (
        <div className="rounded-2xl border border-slate-200/80 bg-white p-4 shadow-sm shadow-slate-200/50">
            <div className="mb-3 flex items-start justify-between gap-3">
                <div className="min-w-0">
                    <div className="text-sm font-black text-slate-950">材料缺口矩阵</div>
                    <p className="mt-1 line-clamp-2 text-xs font-semibold leading-relaxed text-slate-500">
                        按政策要求分成资格、必交、字段佐证和附加材料，避免反复传错。
                    </p>
                </div>
                <span className="shrink-0 rounded-full bg-red-50 px-2 py-1 text-xs font-black text-red-700">
                    {summary.total ?? matrix.items?.length ?? 0} 项
                </span>
            </div>

            <div className="mb-3 grid grid-cols-2 gap-2 text-center">
                <div className="rounded-lg bg-red-50 px-2 py-2">
                    <div className="text-base font-black text-red-700">{summary.qualification ?? 0}</div>
                    <div className="text-[11px] font-bold text-red-600">资格/前提</div>
                </div>
                <div className="rounded-lg bg-orange-50 px-2 py-2">
                    <div className="text-base font-black text-orange-700">{summary.required ?? 0}</div>
                    <div className="text-[11px] font-bold text-orange-600">官方必交</div>
                </div>
                <div className="rounded-lg bg-blue-50 px-2 py-2">
                    <div className="text-base font-black text-blue-700">{summary.field_evidence ?? 0}</div>
                    <div className="text-[11px] font-bold text-blue-600">字段佐证</div>
                </div>
                <div className="rounded-lg bg-purple-50 px-2 py-2">
                    <div className="text-base font-black text-purple-700">{summary.conditional ?? 0}</div>
                    <div className="text-[11px] font-bold text-purple-600">条件/附加</div>
                </div>
            </div>

            <div className="space-y-2">
                {sections
                    .slice()
                    .sort((a, b) => (a.priority || 9) - (b.priority || 9))
                    .map((section) => (
                        <div key={section.category} className={`rounded-lg border p-3 ${materialGapCategoryClass(section.category)}`}>
                            <div className="mb-2 flex items-start justify-between gap-2">
                                <div className="min-w-0">
                                    <div className="text-xs font-black">{section.label}</div>
                                    {section.description ? (
                                        <div className="mt-1 text-[11px] font-semibold leading-relaxed opacity-80">{section.description}</div>
                                    ) : null}
                                </div>
                                <span className="shrink-0 rounded-full bg-white/80 px-2 py-0.5 text-[11px] font-black">
                                    {section.count} 项
                                </span>
                            </div>

                            {section.items?.length ? (
                                <div className="space-y-2">
                                    {section.items.slice(0, 4).map((item) => (
                                        <div key={`${section.category}-${item.id}`} className="rounded-md bg-white/75 px-3 py-2 text-xs leading-relaxed">
                                            <div className="font-black text-slate-950">{item.requirement}</div>
                                            {item.source_label ? (
                                                <div className="mt-1 text-[11px] font-bold text-slate-500">来源：{item.source_label}</div>
                                            ) : null}
                                            {item.suggested_material ? (
                                                <div className="mt-1 font-semibold text-slate-700">建议材料：{item.suggested_material}</div>
                                            ) : null}
                                            {item.action ? (
                                                <div className="mt-1 font-semibold text-slate-600">下一步：{item.action}</div>
                                            ) : null}
                                        </div>
                                    ))}
                                </div>
                            ) : (
                                <div className="rounded-md bg-white/75 px-3 py-2 text-xs font-bold opacity-75">
                                    暂无这一类缺口。
                                </div>
                            )}
                        </div>
                    ))}
            </div>
        </div>
    );
}

function GrowthPathPanel({
    growthPath,
    onOpenPolicy,
}: {
    growthPath: AgentGrowthPath;
    onOpenPolicy: (policyId: string) => void;
}) {
    const stages = growthPath.recommended_path || [];

    return (
        <div className="rounded-lg border border-slate-200 bg-white p-4">
            <div className="mb-3 flex items-center justify-between gap-3">
                <div>
                    <div className="text-sm font-black text-slate-950">成长路径</div>
                    <p className="text-xs font-semibold text-slate-500">
                        {growthPath.summary?.policy_count ?? 0} 条政策 · {growthPath.summary?.stage_count ?? stages.length} 个阶段
                    </p>
                </div>
                <GitBranch className="h-4 w-4 text-blue-600" />
            </div>

            <div className="space-y-3">
                {stages.slice(0, 4).map((stage, index) => (
                    <div key={`${stage.stage}-${index}`} className="relative rounded-lg border border-slate-200 bg-slate-50 p-3">
                        <div className="mb-2 flex items-center gap-2">
                            <span className="flex h-6 w-6 items-center justify-center rounded-full bg-blue-600 text-xs font-black text-white">
                                {index + 1}
                            </span>
                            <div className="min-w-0">
                                <div className="text-xs font-black text-slate-950">{stage.title}</div>
                                <div className="text-[11px] font-bold text-slate-500">{stage.description}</div>
                            </div>
                        </div>

                        {stage.policies?.slice(0, 2).map((policy) => (
                            <button
                                key={policy.policy_id}
                                onClick={() => onOpenPolicy(policy.policy_id)}
                                className="mb-2 flex w-full items-center justify-between rounded-lg bg-white px-3 py-2 text-left text-xs font-bold text-slate-700 hover:text-blue-700"
                            >
                                <span className="line-clamp-1">{policy.title}</span>
                                <span className={`ml-2 shrink-0 rounded-full px-2 py-0.5 text-[11px] ${scoreClass(policy.match_score)}`}>
                                    {scoreLabel(policy.match_score)}
                                </span>
                            </button>
                        ))}

                        {stage.actions?.length ? (
                            <div className="text-[11px] font-semibold leading-relaxed text-slate-500">
                                {stage.actions.slice(0, 2).join(' / ')}
                            </div>
                        ) : null}
                    </div>
                ))}
            </div>

            {growthPath.quick_wins?.length ? (
                <div className="mt-3 rounded-lg bg-emerald-50 p-3">
                    <div className="mb-2 text-xs font-black text-emerald-800">可优先推进</div>
                    <div className="space-y-1">
                        {growthPath.quick_wins.slice(0, 3).map((policy) => (
                            <button
                                key={policy.policy_id}
                                onClick={() => onOpenPolicy(policy.policy_id)}
                                className="block w-full truncate text-left text-xs font-bold text-emerald-700 hover:text-emerald-900"
                            >
                                {policy.title}
                            </button>
                        ))}
                    </div>
                </div>
            ) : null}
        </div>
    );
}

function RecommendationCard({
    item,
    index,
    onOpenPolicy,
    onGenerateMaterial,
    isCreating,
}: {
    item: AgentRecommendation;
    index: number;
    onOpenPolicy: (policyId: string) => void;
    onGenerateMaterial: (item: AgentRecommendation) => void;
    isCreating: boolean;
}) {
    const firstGap = item.gap_items?.[0]?.gap_desc || item.missing_materials?.[0];

    return (
        <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
            <div className="mb-3 flex items-start justify-between gap-3">
                <div className="min-w-0">
                    <div className="mb-2 flex items-center gap-2">
                        <span className="rounded-full bg-blue-50 px-2 py-1 text-xs font-black text-blue-700">
                            推荐 {index + 1}
                        </span>
                        <span className={`rounded-full px-2 py-1 text-xs font-black ${scoreClass(item.score)}`}>
                            {scoreLabel(item.score)}
                        </span>
                    </div>
                    <h3 className="text-base font-black leading-snug text-slate-950">{item.title}</h3>
                    <p className="mt-1 text-xs font-semibold text-slate-500">
                        {[item.agency, item.region, item.policy_type].filter(Boolean).join(' · ') || '政策候选'}
                    </p>
                </div>
                <div className="flex shrink-0 flex-col gap-2">
                    <button
                        onClick={() => onOpenPolicy(item.policy_id)}
                        className="rounded-lg bg-blue-600 px-3 py-2 text-xs font-black text-white hover:bg-blue-700"
                    >
                        详情
                    </button>
                    <button
                        onClick={() => onGenerateMaterial(item)}
                        disabled={isCreating}
                        className="rounded-lg border border-emerald-200 bg-white px-3 py-2 text-xs font-black text-emerald-700 hover:bg-emerald-50 disabled:cursor-not-allowed disabled:opacity-60"
                    >
                        {isCreating ? '生成中' : '材料清单'}
                    </button>
                </div>
            </div>

            <div className="space-y-3">
                <div className="rounded-lg bg-slate-50 p-3">
                    <div className="mb-2 flex items-center gap-2 text-xs font-black text-slate-700">
                        <Target className="h-3.5 w-3.5 text-blue-600" />
                        推荐依据
                    </div>
                    <ul className="space-y-1 text-xs font-semibold leading-relaxed text-slate-600">
                        {(item.reasons || []).slice(0, 2).map((reason, reasonIndex) => (
                            <li key={`${reason}-${reasonIndex}`}>· {reason}</li>
                        ))}
                    </ul>
                </div>

                <div className="rounded-lg bg-slate-50 p-3">
                    <div className="mb-2 flex items-center gap-2 text-xs font-black text-slate-700">
                        <FileCheck2 className="h-3.5 w-3.5 text-amber-600" />
                        当前缺口
                    </div>
                    <p className="text-xs font-semibold leading-relaxed text-slate-600">
                        {firstGap || '暂未识别出明显材料缺口。'}
                    </p>
                </div>
            </div>

            <div className="mt-3 flex flex-wrap gap-2">
                {(item.knowledge_graph?.relations || []).slice(0, 4).map((relation, relationIndex) => (
                    <span key={`${relation}-${relationIndex}`} className="inline-flex items-center gap-1 rounded-full bg-indigo-50 px-2 py-1 text-xs font-bold text-indigo-700">
                        <GitBranch className="h-3 w-3" />
                        {relation}
                    </span>
                ))}
            </div>
        </div>
    );
}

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
    if (variant === 'cloud') return '下载成品版';
    if (variant === 'submit') return '下载可提交版';
    if (variant === 'review') return '下载审查版';
    if (variant === 'appendix') return '下载佐证附件包';
    if (variant === 'report') return '下载核验报告';
    return file.fileType === 'json' ? '下载填报报告' : '下载申报表';
}

function generatedFileHint(file: GeneratedFormFile): string {
    const variant = generatedFileVariant(file);
    if (variant === 'cloud') return '企业服务云样式申报表';
    if (variant === 'submit') return '只含安全写入字段';
    if (variant === 'review') return '含待确认值，供内部核查';
    if (variant === 'appendix') return '从正式表剥离的佐证材料';
    if (variant === 'report') return '字段核验报告';
    return file.fileType === 'json' ? '填报报告' : '申报表文件';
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

function latestFilledForm(detail?: MaterialDetailData | null): FilledApplicationForm | undefined {
    const forms = detail?.filledForms || [];
    if (!forms.length) return undefined;
    return forms.reduce((best, form, index) => {
        if (!best) return form;
        const bestIndex = forms.indexOf(best);
        return formPriority(form, index) >= formPriority(best, bestIndex) ? form : best;
    }, undefined as FilledApplicationForm | undefined);
}

function applicationFormFiles(detail?: MaterialDetailData | null, form?: FilledApplicationForm): GeneratedFormFile[] {
    const formFiles = form?.generatedFiles || [];
    const agentFormFiles = formFiles.filter(isAgentGeneratedFile);
    if (agentFormFiles.length) return sortGeneratedFiles(agentFormFiles);
    if (isAgentFilledForm(form) && formFiles.length) return sortGeneratedFiles(formFiles);

    const packageFiles = detail?.generatedFormFiles || [];
    const agentPackageFiles = packageFiles.filter(isAgentGeneratedFile);
    if (agentPackageFiles.length) return sortGeneratedFiles(agentPackageFiles);
    return sortGeneratedFiles(formFiles.length ? formFiles : packageFiles);
}

function compactEvidenceRows(form?: FilledApplicationForm): FilledFormField[] {
    return (form?.filledFields || [])
        .filter((field) => field.sourceType && field.sourceType !== 'none')
        .slice(0, 4);
}

type MaterialUploadOption = {
    label: string;
    requirementText: string;
    source: string;
    status?: 'ready' | 'missing' | 'warning';
    sourceDetail?: string;
    note?: string;
    targetId?: string;
    materialTemplateName?: string;
    materialTemplateCategory?: string;
    isImageField?: boolean;
};

function isFormTemplateRequirement(text: string): boolean {
    const normalized = text.replace(/\s+/g, '');
    const key = internalRequirementKey(text);
    return key === 'application_form'
        || key === 'application_template'
        || /申请表|申报表|网报|网上填报|在线打印|打印并报送/.test(normalized);
}

function isAnalyzedImageField(field: { label?: string; field_type?: string; source_hint?: string }): boolean {
    const text = `${field.label || ''} ${field.field_type || ''} ${field.source_hint || ''}`;
    return /image|photo|照片|图片|图像|LOGO|logo|经营场所|场所照片|产品照片|截图/.test(text);
}

function imageTargetsFromAnalysis(analysis?: ApplicationFormAnalyzeResult | null): FilledFormField[] {
    if (!analysis?.sections?.length) return [];
    const rows: FilledFormField[] = [];
    const seen = new Set<string>();
    analysis.sections.forEach((section) => {
        (section.fields || []).forEach((field) => {
            const label = String(field.label || '').trim();
            if (!label || !isAnalyzedImageField(field)) return;
            const key = label.replace(/\s+/g, '');
            if (seen.has(key)) return;
            seen.add(key);
            rows.push({
                fieldLabel: label,
                sourceType: 'form_analysis',
                sourceName: section.name,
                reviewReason: field.source_hint || '来自官方申报表字段预解析',
            });
        });
    });
    return rows;
}

function buildMaterialUploadOptions(
    policy?: AgentRecommendation,
    detail?: MaterialDetailData | null,
    formAnalysis?: ApplicationFormAnalyzeResult | null,
): MaterialUploadOption[] {
    const options: MaterialUploadOption[] = [];
    const seen = new Set<string>();
    const addOption = (
        value?: string | null,
        source = '材料项',
        allowFormTemplate = false,
        meta?: Pick<
            MaterialUploadOption,
            'status' | 'sourceDetail' | 'note' | 'targetId' | 'materialTemplateName' | 'materialTemplateCategory' | 'isImageField'
        >,
    ) => {
        if (shouldHideUploadOption(value)) return;
        const text = userFacingRequirement(value);
        const dedupeKey = meta?.targetId || (meta?.isImageField ? `image:${text}` : text);
        if (!text || seen.has(dedupeKey) || (!allowFormTemplate && isFormTemplateRequirement(text))) return;
        seen.add(dedupeKey);
        if (meta?.isImageField) {
            seen.add(`image:${text}`);
        }
        options.push({
            label: text.length > 42 ? `${text.slice(0, 42)}...` : text,
            requirementText: meta?.targetId ? `${meta.isImageField ? 'image-field' : 'material'}:${meta.targetId}` : text,
            source,
            status: meta?.status,
            sourceDetail: meta?.sourceDetail,
            note: meta?.note,
            targetId: meta?.targetId,
            materialTemplateName: meta?.materialTemplateName,
            materialTemplateCategory: meta?.materialTemplateCategory,
            isImageField: meta?.isImageField,
        });
    };

    const latestForm = latestFilledForm(detail);
    const insertedImageEntries: Array<[string, FilledFormField]> = (latestForm?.filledFields || [])
        .filter((field) => field.action === 'insert_image' || (field.insertedImagesCount || 0) > 0)
        .map((field) => [field.targetId || field.fieldLabel, field]);
    const insertedImageByTarget = new Map(insertedImageEntries);
    (latestForm?.imageTargets || []).forEach((field) => {
        const key = field.targetId || field.fieldLabel;
        const inserted = insertedImageByTarget.get(key);
        addOption(field.fieldLabel, '图片字段', true, {
            status: inserted ? 'ready' : 'missing',
            sourceDetail: inserted?.sourceName ? `已插入：${inserted.sourceName}` : undefined,
            note: inserted ? '重新上传会作为该图片字段的新来源' : '请选择对应图片，智能填表会优先插入到该字段',
            targetId: field.targetId,
            materialTemplateName: field.fieldLabel,
            materialTemplateCategory: 'image_field',
            isImageField: true,
        });
    });
    imageTargetsFromAnalysis(formAnalysis).forEach((field) => {
        addOption(field.fieldLabel, '图片字段', true, {
            status: 'missing',
            sourceDetail: field.sourceName ? `来自章节：${field.sourceName}` : formAnalysis?.template_title,
            note: '来自官方申报表字段预解析，上传后智能填表会优先插入该位置',
            materialTemplateName: field.fieldLabel,
            materialTemplateCategory: 'image_field',
            isImageField: true,
        });
    });

    (detail?.checklist || []).forEach((item) => addOption(item.name, '申报材料清单', false, {
        status: item.status,
        sourceDetail: item.source,
        note: item.note,
        targetId: item.id,
        materialTemplateName: item.name,
        materialTemplateCategory: item.category || 'application_checklist',
    }));
    (policy?.required_materials || []).forEach((item) => addOption(item, '官方材料'));

    if (!options.length) {
        (policy?.missing_materials || []).forEach((item) => addOption(item, '政策缺口'));
        (policy?.gap_items || []).forEach((item) => addOption(item.required || item.gap_desc, '资格/条件缺口'));
    }

    latestFilledForm(detail)?.placeholderFields?.forEach((field) => addOption(field.fieldLabel, '申报表待补字段'));
    addOption(policy ? `其他补充资料：${policy.title}` : '通用企业补充资料', '其他', true);
    return options;
}

function uploadOptionStatusLabel(option?: MaterialUploadOption): string {
    if (!option?.status) return '待选择';
    if (option.status === 'ready') {
        return option.sourceDetail ? '已上传/已就绪' : '已就绪';
    }
    if (option.status === 'warning') return option.sourceDetail ? '已上传待核验' : '待补充';
    if (option.status === 'missing') return '待上传';
    return '待选择';
}

function uploadOptionStatusClass(option?: MaterialUploadOption): string {
    if (option?.status === 'ready') return 'text-emerald-700 bg-emerald-50 border-emerald-100';
    if (option?.status === 'warning') return 'text-amber-700 bg-amber-50 border-amber-100';
    if (option?.status === 'missing') return 'text-red-700 bg-red-50 border-red-100';
    return 'text-slate-600 bg-slate-50 border-slate-100';
}

function FormFieldTrace({ field }: { field: FilledFormField }) {
    return (
        <div className="rounded-lg border border-slate-100 bg-white p-3">
            <div className="flex items-center justify-between gap-2">
                <div className="min-w-0 truncate text-xs font-black text-slate-900">{field.fieldLabel}</div>
                <span className="shrink-0 rounded-full bg-blue-50 px-2 py-0.5 text-[11px] font-black text-blue-700">
                    {sourceTypeLabel(field.sourceType)}
                </span>
            </div>
            {field.value ? (
                <div className="mt-1 line-clamp-2 text-[11px] font-semibold leading-relaxed text-slate-600">
                    {field.action === 'insert_image' ? '插入图片：' : '填写值：'}{field.value}
                </div>
            ) : null}
            {field.sourceName ? (
                <div className="mt-1 truncate text-[11px] font-semibold text-slate-400">来源：{field.sourceName}</div>
            ) : null}
            {field.evidence ? (
                <div className="mt-1 line-clamp-2 text-[11px] font-semibold leading-relaxed text-slate-400">
                    证据：{field.evidence}
                </div>
            ) : null}
        </div>
    );
}

function ApplicationFormAgentPanel({
    policies,
    policy,
    selectedRequirementText,
    uploadOptions,
    detail,
    formAnalysis,
    fieldEvidenceMatrix,
    isAnalyzingForm,
    formAnalysisError,
    isLoading,
    isFilling,
    savingFeedbackKey,
    isUploading,
    isGeneratingMaterial,
    error,
    onRefresh,
    onUploadMaterial,
    onAnalyzeForm,
    onPolicyChange,
    onRequirementChange,
    onGenerateMaterial,
    onFillPolicyForm,
    onOpenDetail,
    onExportPackage,
    onDownloadFile,
    onSubmitFieldFeedback,
}: {
    policies: AgentRecommendation[];
    policy?: AgentRecommendation;
    selectedRequirementText: string;
    uploadOptions: MaterialUploadOption[];
    detail: MaterialDetailData | null;
    formAnalysis: ApplicationFormAnalyzeResult | null;
    fieldEvidenceMatrix?: AgentFieldEvidenceMatrix | null;
    isAnalyzingForm: boolean;
    formAnalysisError: string | null;
    isLoading: boolean;
    isFilling: boolean;
    savingFeedbackKey?: string | null;
    isUploading: boolean;
    isGeneratingMaterial: boolean;
    error: string | null;
    onRefresh: () => void;
    onUploadMaterial: (files: File[]) => void;
    onAnalyzeForm: () => void;
    onPolicyChange: (policyId: string) => void;
    onRequirementChange: (requirementText: string) => void;
    onGenerateMaterial: (item: AgentRecommendation) => void;
    onFillPolicyForm: () => void;
    onOpenDetail: (applicationId: string) => void;
    onExportPackage: (applicationId: string) => void;
    onDownloadFile: (file: GeneratedFormFile) => void;
    onSubmitFieldFeedback?: (item: AgentFieldEvidenceItem, status: FieldEvidenceFeedbackStatus) => void;
}) {
    const form = latestFilledForm(detail);
    const files = applicationFormFiles(detail, form);
    const hasGeneratedDocuments = Boolean(detail?.generatedDocuments?.length);
    const evidenceRows = compactEvidenceRows(form);
    const placeholderRows = form?.placeholderFields || [];
    const imageRows = (form?.filledFields || []).filter(
        (field) => field.action === 'insert_image' || (field.insertedImagesCount || 0) > 0,
    );
    const analyzedImageTargets = imageTargetsFromAnalysis(formAnalysis);
    const imageTargets = form?.imageTargets?.length ? form.imageTargets : analyzedImageTargets;
    const insertedImageKeys = new Set(imageRows.map((field) => field.targetId || field.fieldLabel));
    const pendingImageTargets = imageTargets.filter((field) => !insertedImageKeys.has(field.targetId || field.fieldLabel));
    const imageTargetCount = Math.max(imageTargets.length, imageRows.length);
    const readyCount = detail?.checklist.filter((item) => item.status === 'ready').length || 0;
    const checklistCount = detail?.checklist.length || 0;
    const uploadInputId = policy ? `agent-material-upload-${policy.policy_id}` : 'agent-material-upload-general';
    const selectedUploadOption = uploadOptions.find((item) => item.requirementText === selectedRequirementText);
    const uploadAccept = selectedUploadOption?.isImageField
        ? '.pdf,.png,.jpg,.jpeg,.bmp'
        : '.pdf,.doc,.docx,.xls,.xlsx,.png,.jpg,.jpeg,.bmp';
    const fieldEvidenceItems = fieldEvidenceMatrix?.items || [];
    const findEvidenceItemForField = (field: FilledFormField, index: number): AgentFieldEvidenceItem => {
        const targetId = (field.targetId || '').trim();
        const fieldLabel = (field.fieldLabel || '').trim();
        const normalizedLabel = fieldLabel.toLowerCase();
        const matched = fieldEvidenceItems.find((item) => (
            (targetId && (item.target_id === targetId || item.id === targetId))
            || (fieldLabel && item.field_label === fieldLabel)
            || (normalizedLabel && item.field_label?.trim().toLowerCase() === normalizedLabel)
        ));
        if (matched) return matched;
        return {
            id: targetId || fieldLabel || `placeholder-field-${index + 1}`,
            target_id: targetId || undefined,
            field_label: fieldLabel || '待确认字段',
            status: 'needs_confirm',
            status_label: '待确认',
            value: field.value,
            source_type: field.sourceType,
            source_name: field.sourceName,
            evidence: field.evidence,
            missing_reason: field.reviewReason,
        };
    };
    const visiblePlaceholderRows = placeholderRows.filter((field, index) => {
        const evidenceItem = findEvidenceItemForField(field, index);
        return !['source_correct', 'not_required'].includes(evidenceItem.feedback_status || '');
    });

    return (
        <div className="rounded-3xl border border-white/80 bg-white/90 p-4 shadow-[0_18px_55px_rgba(15,23,42,0.08)] ring-1 ring-blue-100/50 backdrop-blur-xl">
            <div className="mb-3 flex items-start justify-between gap-3">
                <div className="min-w-0">
                    <div className="flex items-center gap-2 text-sm font-black text-slate-900">
                        <span className="flex h-7 w-7 items-center justify-center rounded-xl bg-gradient-to-br from-blue-600 to-cyan-500 text-white shadow-sm shadow-blue-200">
                            <Sparkles className="h-4 w-4" />
                        </span>
                        申报表填写智能体
                    </div>
                    <p className="mt-1 line-clamp-2 text-xs font-semibold leading-relaxed text-slate-500">
                        {policy ? `当前政策：${policy.title}` : '等待首推政策后读取申报表和材料包。'}
                    </p>
                </div>
                <button
                    type="button"
                    onClick={onRefresh}
                    disabled={!policy || isLoading}
                    className="rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 text-[11px] font-black text-slate-600 shadow-sm hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                >
                    {isLoading ? '读取中' : '刷新'}
                </button>
            </div>
            <div className="mb-3 space-y-2 rounded-2xl border border-white/80 bg-gradient-to-b from-slate-50/80 to-white/80 p-3 shadow-inner shadow-slate-200/40">
                <div>
                    <label className="mb-1 block text-[11px] font-black text-slate-500">选择申请政策</label>
                    <select
                        value={policy?.policy_id || ''}
                        onChange={(event) => onPolicyChange(event.target.value)}
                        disabled={!policies.length || isUploading}
                        className="w-full rounded-2xl border border-slate-200 bg-white px-2.5 py-2 text-xs font-bold text-slate-700 shadow-sm outline-none transition focus:border-blue-300 focus:ring-4 focus:ring-blue-100/60 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-400"
                    >
                        {!policies.length ? (
                            <option value="">先运行政策匹配或提问生成推荐</option>
                        ) : null}
                        {policies.map((item) => (
                            <option key={item.policy_id} value={item.policy_id}>
                                {item.title}
                            </option>
                        ))}
                    </select>
                </div>
                <div>
                    <label className="mb-1 block text-[11px] font-black text-slate-500">选择上传对应材料项</label>
                    <select
                        value={selectedRequirementText}
                        onChange={(event) => onRequirementChange(event.target.value)}
                        disabled={!policy || !uploadOptions.length || isUploading}
                        className="w-full rounded-2xl border border-slate-200 bg-white px-2.5 py-2 text-xs font-bold text-slate-700 shadow-sm outline-none transition focus:border-blue-300 focus:ring-4 focus:ring-blue-100/60 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-400"
                    >
                        {!policy ? <option value="">未选择政策</option> : null}
                        {uploadOptions.map((item) => (
                            <option key={item.requirementText} value={item.requirementText}>
                                [{uploadOptionStatusLabel(item)}] [{item.source}] {item.label}
                            </option>
                        ))}
                    </select>
                    {selectedUploadOption ? (
                        <div className={`mt-2 rounded-xl border px-2.5 py-1.5 text-[11px] font-bold leading-relaxed ${uploadOptionStatusClass(selectedUploadOption)}`}>
                            {uploadOptionStatusLabel(selectedUploadOption)}
                            {selectedUploadOption.sourceDetail ? `：${selectedUploadOption.sourceDetail}` : ''}
                            {selectedUploadOption.note ? `；${selectedUploadOption.note}` : ''}
                        </div>
                    ) : null}
                </div>
                <input
                    id={uploadInputId}
                    type="file"
                    className="hidden"
                    accept={uploadAccept}
                    multiple
                    onChange={(event) => {
                        const files = Array.from(event.currentTarget.files || []);
                        if (files.length) onUploadMaterial(files);
                        event.currentTarget.value = '';
                    }}
                />
                <label
                    htmlFor={uploadInputId}
                    className={`flex cursor-pointer items-center justify-center gap-2 rounded-2xl border px-3 py-2 text-xs font-black shadow-sm transition-all ${
                        isUploading || (policies.length > 0 && (!policy || !selectedRequirementText))
                            ? 'pointer-events-none border-slate-200 bg-slate-50 text-slate-400'
                            : 'border-blue-200 bg-blue-50 text-blue-700 hover:-translate-y-0.5 hover:bg-blue-100 hover:shadow-md'
                    }`}
                >
                    {isUploading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Upload className="h-3.5 w-3.5" />}
                    {isUploading
                        ? '上传中'
                        : policy
                            ? selectedUploadOption?.isImageField
                                ? selectedUploadOption.status === 'ready'
                                    ? '替换该图片字段'
                                    : '上传图片到所选字段'
                                : selectedUploadOption?.status === 'ready'
                                    ? '补充/替换已上传材料'
                                    : '上传到所选政策材料项'
                            : '上传企业资料'}
                </label>
                <button
                    type="button"
                    onClick={() => {
                        if (policy) onGenerateMaterial(policy);
                    }}
                    disabled={!policy || isGeneratingMaterial}
                    className="flex items-center justify-center gap-2 rounded-2xl border border-emerald-100 bg-white px-3 py-2 text-xs font-black text-emerald-700 shadow-sm transition hover:-translate-y-0.5 hover:bg-emerald-50 hover:shadow-md disabled:cursor-not-allowed disabled:opacity-50"
                >
                    {isGeneratingMaterial ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FileCheck2 className="h-3.5 w-3.5" />}
                    {detail ? '更新材料清单' : '生成材料清单'}
                </button>
                <button
                    type="button"
                    onClick={onAnalyzeForm}
                    disabled={!policy || isAnalyzingForm}
                    className="flex items-center justify-center gap-2 rounded-2xl border border-blue-100 bg-white px-3 py-2 text-xs font-black text-blue-700 shadow-sm transition hover:-translate-y-0.5 hover:bg-blue-50 hover:shadow-md disabled:cursor-not-allowed disabled:opacity-50"
                >
                    {isAnalyzingForm ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
                    {formAnalysis ? '重新解析申报表字段' : '解析申报表字段'}
                </button>
                {formAnalysis ? (
                    <div className="rounded-xl border border-emerald-100 bg-emerald-50 px-2.5 py-1.5 text-[11px] font-bold leading-relaxed text-emerald-700">
                        已解析：{formAnalysis.field_count} 个字段，识别图片字段 {analyzedImageTargets.length} 个。
                    </div>
                ) : formAnalysisError ? (
                    <div className="rounded-xl border border-amber-100 bg-amber-50 px-2.5 py-1.5 text-[11px] font-bold leading-relaxed text-amber-700">
                        字段解析失败：{formAnalysisError}
                    </div>
                ) : null}
            </div>

            {!policy ? (
                <div className="rounded-lg bg-slate-50 p-3 text-xs font-bold text-slate-500">
                    可以先上传企业资料；问我“最适合申报什么政策”后，这里会自动接上首推政策的申报表填写结果。
                </div>
            ) : error ? (
                <div className="rounded-lg border border-red-100 bg-red-50 p-3 text-xs font-bold leading-relaxed text-red-700">
                    {error}
                </div>
            ) : isLoading ? (
                <div className="flex items-center gap-2 rounded-xl border border-slate-100 bg-slate-50/80 p-3 text-xs font-bold text-slate-500">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    正在读取申报记录和填表智能体结果...
                </div>
            ) : detail ? (
                <div className="space-y-3">
                    <div className="grid grid-cols-3 gap-2 text-center">
                        <div className="rounded-xl border border-slate-100 bg-slate-50/80 px-2 py-2.5">
                            <div className="text-base font-black text-slate-950">{form?.filledFieldsCount || 0}</div>
                            <div className="text-[11px] font-bold text-slate-500">已填字段</div>
                        </div>
                        <div className="rounded-xl border border-amber-100 bg-amber-50 px-2 py-2.5">
                            <div className="text-base font-black text-amber-700">
                                {placeholderRows.length ? visiblePlaceholderRows.length : form?.pendingFieldsCount || 0}
                            </div>
                            <div className="text-[11px] font-bold text-amber-700">待补字段</div>
                        </div>
                        <div className="rounded-xl border border-blue-100 bg-blue-50 px-2 py-2.5">
                            <div className="text-base font-black text-blue-700">
                                {imageTargetCount ? `${imageRows.length}/${imageTargetCount}` : imageRows.length}
                            </div>
                            <div className="text-[11px] font-bold text-blue-700">已插图片</div>
                        </div>
                    </div>

                    {pendingImageTargets.length ? (
                        <div className="rounded-xl border border-blue-100 bg-blue-50 p-3">
                            <div className="text-xs font-black text-blue-800">待绑定图片字段</div>
                            <div className="mt-2 space-y-1 text-[11px] font-bold leading-relaxed text-blue-700">
                                {pendingImageTargets.slice(0, 3).map((field) => (
                                    <div key={field.targetId || field.fieldLabel} className="line-clamp-1">
                                        · {field.fieldLabel}
                                    </div>
                                ))}
                                {pendingImageTargets.length > 3 ? <div>还有 {pendingImageTargets.length - 3} 个图片字段。</div> : null}
                            </div>
                            <div className="mt-2 text-[11px] font-semibold leading-relaxed text-blue-700">
                                在上方“选择上传对应材料项”中选择对应图片字段，再上传图片后重新智能填表。
                            </div>
                        </div>
                    ) : null}

                    <div className="rounded-xl border border-slate-100 bg-slate-50/80 p-3">
                        <div className="mb-2 flex items-center justify-between gap-2 text-xs">
                            <span className="font-black text-slate-900">资料源</span>
                            <span className="font-bold text-slate-500">材料 {readyCount}/{checklistCount}</span>
                        </div>
                        <div className="flex flex-wrap gap-1.5 text-[11px] font-bold">
                            <span className="rounded-full border border-blue-100 bg-white px-2 py-1 text-blue-700">政策原文</span>
                            <span className="rounded-full border border-emerald-100 bg-white px-2 py-1 text-emerald-700">企业画像</span>
                            <span className="rounded-full border border-purple-100 bg-white px-2 py-1 text-purple-700">上传材料</span>
                            <span className="rounded-full border border-slate-200 bg-white px-2 py-1 text-slate-600">申报表模板</span>
                        </div>
                    </div>

                    {form ? (
                        <div className="rounded-xl border border-slate-100 bg-slate-50/80 p-3">
                            <div className="flex items-start justify-between gap-2">
                                <div className="min-w-0">
                                    <div className="line-clamp-2 text-xs font-black text-slate-900">{form.templateTitle}</div>
                                    <div className="mt-1 text-[11px] font-semibold text-slate-500">
                                        模式：{form.agentMode || '未记录'}
                                        {typeof form.confidence === 'number' ? ` · 置信度 ${Math.round(form.confidence * 100)}%` : ''}
                                    </div>
                                </div>
                                <span className={`shrink-0 rounded-full border px-2 py-0.5 text-[11px] font-black ${formAgentStatusClass(form.status)}`}>
                                    {formAgentStatusLabel(form.status)}
                                </span>
                            </div>
                            {form.llmError ? (
                                <div className="mt-2 rounded-xl border border-amber-100 bg-amber-50 px-2.5 py-1.5 text-[11px] font-bold text-amber-700">
                                    {form.llmError}
                                </div>
                            ) : null}
                        </div>
                    ) : (
                        <div className="rounded-xl border border-dashed border-amber-200 bg-amber-50 p-3 text-xs font-bold leading-relaxed text-amber-700">
                            材料清单/材料包已生成。下一步请点击下方“智能填表”，生成官网申报表 Word 文件。
                        </div>
                    )}

                    {!form && hasGeneratedDocuments ? (
                        <button
                            type="button"
                            onClick={() => onExportPackage(detail.applicationId)}
                            className="flex w-full items-center justify-center gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs font-black text-amber-700 hover:bg-amber-100"
                        >
                            <Download className="h-3.5 w-3.5" />
                            下载申报材料包
                        </button>
                    ) : null}

                    {files.length ? (
                        <div className="rounded-xl border border-blue-100 bg-gradient-to-b from-blue-50 to-white p-3">
                            <div className="mb-2 flex items-center justify-between gap-2">
                                <span className="text-xs font-black text-blue-900">已生成申报表文件</span>
                                <span className="text-[11px] font-bold text-blue-600">{files.length} 个文件</span>
                            </div>
                            <div className="space-y-2">
                                {files.slice(0, 3).map((file) => (
                                    <button
                                        key={file.fileId}
                                        type="button"
                                        onClick={() => onDownloadFile(file)}
                                        className="flex w-full items-center justify-between gap-2 rounded-xl border border-blue-100 bg-white px-3 py-2 text-left text-xs font-black text-blue-700 shadow-sm hover:bg-blue-50"
                                    >
                                            <span className="min-w-0">
                                                <span className="block truncate">
                                                    {generatedFileLabel(file)}
                                                </span>
                                                <span className="block truncate text-[10px] font-semibold text-blue-500">
                                                    {generatedFileHint(file)} · {file.name}
                                                </span>
                                            </span>
                                        <Download className="h-3.5 w-3.5 shrink-0" />
                                    </button>
                                ))}
                            </div>
                            {files.length > 3 ? (
                                <div className="mt-2 text-[11px] font-bold text-blue-600">
                                    还有 {files.length - 3} 个文件，可进入申报详情查看。
                                </div>
                            ) : null}
                        </div>
                    ) : null}

                    {form?.agents?.length ? (
                        <div className="grid gap-2">
                            {form.agents.slice(0, 4).map((agent, index) => (
                                <div key={`${agent.name}-${index}`} className="rounded-xl border border-slate-100 bg-white p-3 shadow-sm">
                                    <div className="flex items-center justify-between gap-2">
                                        <span className="truncate text-xs font-black text-slate-900">{agent.name}</span>
                                        <span className={`rounded-full border px-2 py-0.5 text-[11px] font-black ${formAgentStatusClass(agent.status)}`}>
                                            {formAgentStatusLabel(agent.status)}
                                        </span>
                                    </div>
                                    {agent.summary ? (
                                        <div className="mt-1 line-clamp-2 text-[11px] font-semibold leading-relaxed text-slate-500">
                                            {agent.summary}
                                        </div>
                                    ) : null}
                                </div>
                            ))}
                        </div>
                    ) : null}

                    {form?.batchReports?.length ? (
                        <div className="rounded-xl border border-slate-100 bg-slate-50/80 p-3">
                            <div className="mb-2 text-xs font-black text-slate-900">章节批次结果</div>
                            <div className="space-y-2">
                                {form.batchReports.slice(0, 4).map((batch, index) => (
                                    <div key={`${batch.batchName}-${index}`} className="rounded-xl bg-white px-3 py-2 shadow-sm">
                                        <div className="flex items-center justify-between gap-2">
                                            <span className="truncate text-[11px] font-black text-slate-800">{batch.batchName}</span>
                                            <span className="shrink-0 text-[11px] font-bold text-slate-500">
                                                {batch.fieldCount ?? 0} 字段
                                            </span>
                                        </div>
                                        {batch.summary ? (
                                            <div className="mt-1 line-clamp-1 text-[11px] font-semibold text-slate-500">{batch.summary}</div>
                                        ) : null}
                                    </div>
                                ))}
                            </div>
                        </div>
                    ) : null}

                    {evidenceRows.length ? (
                        <div className="space-y-2">
                            <div className="text-xs font-black text-slate-900">已填字段与来源</div>
                            {evidenceRows.map((field, index) => (
                                <FormFieldTrace key={`${field.targetId || field.fieldLabel}-${index}`} field={field} />
                            ))}
                        </div>
                    ) : null}

                    {visiblePlaceholderRows.length ? (
                        <div className="rounded-xl border border-amber-100 bg-amber-50 p-3">
                            <div className="text-xs font-black text-amber-800">待补充/待确认</div>
                            <div className="mt-2 space-y-1 text-[11px] font-bold leading-relaxed text-amber-700">
                                {visiblePlaceholderRows.slice(0, 4).map((field, index) => {
                                    const evidenceItem = findEvidenceItemForField(field, index);
                                    const isSaving = Boolean(savingFeedbackKey?.startsWith(`${evidenceItem.id}:`));
                                    const feedback = fieldFeedbackLabel(evidenceItem.feedback_status);
                                    return (
                                        <div key={`${field.targetId || field.fieldLabel}-${index}`} className="rounded-xl bg-white px-2.5 py-2 shadow-sm">
                                            <div className="flex items-start justify-between gap-2">
                                                <div className="min-w-0">
                                                    <div className="line-clamp-1 text-[11px] font-black text-amber-900">
                                                        {field.fieldLabel}
                                                    </div>
                                                    {field.value || evidenceItem.value ? (
                                                        <div className="mt-1 line-clamp-1 text-[11px] font-bold text-slate-700">
                                                            候选值：{field.value || evidenceItem.value}
                                                        </div>
                                                    ) : null}
                                                    {field.reviewReason || evidenceItem.missing_reason ? (
                                                        <div className="mt-1 line-clamp-2 text-[11px] font-semibold leading-relaxed text-amber-700">
                                                            原因：{field.reviewReason || evidenceItem.missing_reason}
                                                        </div>
                                                    ) : null}
                                                    {evidenceItem.source_material_file_name || evidenceItem.source_name ? (
                                                        <div className="mt-1 line-clamp-1 text-[11px] font-semibold text-blue-700">
                                                            来源：{evidenceItem.source_material_file_name || evidenceItem.source_name}
                                                        </div>
                                                    ) : null}
                                                    {feedback ? (
                                                        <div className="mt-1 text-[11px] font-black text-blue-700">{feedback}</div>
                                                    ) : null}
                                                </div>
                                                <span className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-black ${fieldEvidenceStatusClass(evidenceItem.status)}`}>
                                                    {evidenceItem.status_label || '待确认'}
                                                </span>
                                            </div>
                                            {onSubmitFieldFeedback ? (
                                                <div className="mt-2 flex flex-wrap gap-1.5">
                                                    <button
                                                        type="button"
                                                        onClick={() => onSubmitFieldFeedback(evidenceItem, 'source_correct')}
                                                        disabled={isSaving}
                                                        className="rounded-md border border-emerald-200 bg-white px-2 py-1 text-[11px] font-black text-emerald-700 hover:bg-emerald-50 disabled:cursor-not-allowed disabled:opacity-60"
                                                    >
                                                        确认采用
                                                    </button>
                                                    <button
                                                        type="button"
                                                        onClick={() => onSubmitFieldFeedback(evidenceItem, 'source_wrong')}
                                                        disabled={isSaving}
                                                        className="rounded-md border border-red-200 bg-white px-2 py-1 text-[11px] font-black text-red-700 hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-60"
                                                    >
                                                        来源不对
                                                    </button>
                                                    <button
                                                        type="button"
                                                        onClick={() => onSubmitFieldFeedback(evidenceItem, 'not_required')}
                                                        disabled={isSaving}
                                                        className="rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] font-black text-slate-600 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60"
                                                    >
                                                        无需填写
                                                    </button>
                                                </div>
                                            ) : null}
                                        </div>
                                    );
                                })}
                                {visiblePlaceholderRows.length > 4 ? <div>还有 {visiblePlaceholderRows.length - 4} 项，请下载报告查看。</div> : null}
                            </div>
                        </div>
                    ) : null}

                    <div className="grid grid-cols-2 gap-2">
                        <button
                            type="button"
                            onClick={onFillPolicyForm}
                            disabled={isFilling}
                            className={`flex items-center justify-center gap-2 rounded-lg px-3 py-2 text-xs font-black text-white disabled:cursor-not-allowed disabled:opacity-60 ${
                                !form && hasGeneratedDocuments
                                    ? 'bg-blue-600 shadow-lg shadow-blue-500/20 ring-2 ring-blue-100 hover:bg-blue-700'
                                    : 'bg-purple-600 hover:bg-purple-700'
                            }`}
                        >
                            {isFilling ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
                            {form ? '重新填表' : '智能填表'}
                        </button>
                        <button
                            type="button"
                            onClick={() => onOpenDetail(detail.applicationId)}
                            className="flex items-center justify-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-black text-slate-700 hover:bg-slate-50"
                        >
                            申报详情
                        </button>
                    </div>
                </div>
            ) : (
                <div className="space-y-3">
                    <div className="rounded-lg border border-dashed border-slate-200 bg-slate-50 p-3 text-xs font-bold leading-relaxed text-slate-500">
                        还没有读取到这条政策的申报材料包。先生成材料清单，再执行智能填表。
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                        <button
                            type="button"
                            onClick={() => onGenerateMaterial(policy)}
                            disabled={isGeneratingMaterial}
                            className="flex items-center justify-center gap-2 rounded-lg bg-emerald-600 px-3 py-2 text-xs font-black text-white hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-60"
                        >
                            {isGeneratingMaterial ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FileCheck2 className="h-3.5 w-3.5" />}
                            生成材料清单
                        </button>
                        <button
                            type="button"
                            onClick={onFillPolicyForm}
                            disabled={isFilling}
                            className="flex items-center justify-center gap-2 rounded-lg border border-purple-200 bg-white px-3 py-2 text-xs font-black text-purple-700 hover:bg-purple-50 disabled:cursor-not-allowed disabled:opacity-60"
                        >
                            {isFilling ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
                            直接填表
                        </button>
                    </div>
                </div>
            )}
        </div>
    );
}

export default function PolicyAgentPage() {
    const navigate = useNavigate();
    const [sessionId, setSessionId] = useState<string | null>(() => localStorage.getItem(AGENT_SESSION_STORAGE_KEY));
    const [input, setInput] = useState('');
    const [isLoading, setIsLoading] = useState(false);
    const [isRestoring, setIsRestoring] = useState(true);
    const [isRunningMatching, setIsRunningMatching] = useState(false);
    const [creatingPolicyId, setCreatingPolicyId] = useState<string | null>(null);
    const [actionMessage, setActionMessage] = useState<{ type: 'success' | 'error'; text: string } | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [messages, setMessages] = useState<ChatMessage[]>([createWelcomeMessage()]);

    const latestResponse = useMemo(
        () => [...messages].reverse().find((message) => message.response)?.response,
        [messages],
    );
    const recommendedPolicies = useMemo(
        () => latestResponse?.recommendations || [],
        [latestResponse],
    );
    const topPolicy = latestResponse?.recommendations?.[0];
    const [selectedAgentPolicyId, setSelectedAgentPolicyId] = useState('');
    const [applicationDetail, setApplicationDetail] = useState<MaterialDetailData | null>(null);
    const [isLoadingApplicationDetail, setIsLoadingApplicationDetail] = useState(false);
    const [applicationDetailError, setApplicationDetailError] = useState<string | null>(null);
    const [formAnalysis, setFormAnalysis] = useState<ApplicationFormAnalyzeResult | null>(null);
    const [isAnalyzingForm, setIsAnalyzingForm] = useState(false);
    const [formAnalysisError, setFormAnalysisError] = useState<string | null>(null);
    const [formAnalysisDialog, setFormAnalysisDialog] = useState<AnalyzeFormDialogState>(null);
    const [fillingPolicyId, setFillingPolicyId] = useState<string | null>(null);
    const [isUploadingAgentMaterial, setIsUploadingAgentMaterial] = useState(false);
    const [uploadingFieldId, setUploadingFieldId] = useState<string | null>(null);
    const [savingFeedbackKey, setSavingFeedbackKey] = useState<string | null>(null);
    const [fieldFeedbackOverrides, setFieldFeedbackOverrides] = useState<Record<string, string>>({});
    const [selectedRequirementText, setSelectedRequirementText] = useState('');
    const [rightPanelTab, setRightPanelTab] = useState<RightPanelTab>('form');
    const selectedAgentPolicy = useMemo(
        () => recommendedPolicies.find((item) => item.policy_id === selectedAgentPolicyId) || topPolicy,
        [recommendedPolicies, selectedAgentPolicyId, topPolicy],
    );
    const latestApplicationForm = useMemo(
        () => latestFilledForm(applicationDetail),
        [applicationDetail],
    );
    const fieldEvidenceMatrix = useMemo(() => {
        const reportMatrix = latestApplicationForm?.fieldEvidenceMatrix as AgentFieldEvidenceMatrix | undefined;
        const matrix = latestResponse?.field_evidence_matrix || formAnalysis?.field_evidence_matrix || reportMatrix;
        if (!matrix) return matrix;
        const items = matrix.items.map((item) => {
            const override = fieldFeedbackOverrides[item.id]
                || (item.target_id ? fieldFeedbackOverrides[item.target_id] : undefined)
                || (item.field_label ? fieldFeedbackOverrides[item.field_label] : undefined);
            return applyFieldFeedbackStatus(item, override || item.feedback_status || undefined);
        });
        return {
            ...matrix,
            summary: {
                ...matrix.summary,
                total: items.length,
                located: items.filter((item) => ['located', 'image', 'written', 'written_review'].includes(item.status)).length,
                missing: items.filter((item) => ['missing', 'source_wrong', 'skipped'].includes(item.status)).length,
                needs_confirm: items.filter((item) => item.status === 'needs_confirm' || item.status === 'written_review').length,
            },
            items,
        };
    }, [latestResponse?.field_evidence_matrix, formAnalysis?.field_evidence_matrix, latestApplicationForm?.fieldEvidenceMatrix, fieldFeedbackOverrides]);
    const uploadOptions = useMemo(
        () => buildMaterialUploadOptions(selectedAgentPolicy, applicationDetail, formAnalysis),
        [selectedAgentPolicy, applicationDetail, formAnalysis],
    );

    const loadApplicationDetailForPolicy = async (policyId: string) => {
        setIsLoadingApplicationDetail(true);
        setApplicationDetailError(null);
        try {
            const generated = await ApplicationService.getGeneratedApplicationForPolicy(policyId);
            if (!generated?.id) {
                setApplicationDetail(null);
                return null;
            }
            const detail = await ApplicationService.getMaterialDetail(generated.id);
            setApplicationDetail(detail);
            return detail;
        } catch (err) {
            const detail = err instanceof Error ? err.message : '申报表智能体结果读取失败';
            setApplicationDetail(null);
            setApplicationDetailError(detail);
            return null;
        } finally {
            setIsLoadingApplicationDetail(false);
        }
    };

    useEffect(() => {
        let alive = true;

        const restoreSession = async () => {
            setIsRestoring(true);
            const cachedSessionId = localStorage.getItem(AGENT_SESSION_STORAGE_KEY);

            try {
                let targetSessionId = cachedSessionId;
                let detail = null;

                if (targetSessionId) {
                    try {
                        detail = await AgentService.getSession(targetSessionId);
                    } catch {
                        localStorage.removeItem(AGENT_SESSION_STORAGE_KEY);
                        targetSessionId = null;
                    }
                }

                if (!detail) {
                    const sessions = await AgentService.listSessions();
                    targetSessionId = sessions[0]?.id || null;
                    if (targetSessionId) {
                        detail = await AgentService.getSession(targetSessionId);
                    }
                }

                if (!alive) return;

                if (!detail || !targetSessionId) {
                    setSessionId(null);
                    setMessages([createWelcomeMessage()]);
                    return;
                }

                const restoredMessages: ChatMessage[] = detail.messages
                    .filter((item) => item.role === 'user' || item.role === 'assistant')
                    .map((item) => ({
                        id: item.id,
                        role: item.role === 'user' ? 'user' : 'assistant',
                        content: item.content,
                        response: item.role === 'assistant' && isAgentResponse(item.metadata) ? item.metadata : undefined,
                    }));

                setSessionId(targetSessionId);
                localStorage.setItem(AGENT_SESSION_STORAGE_KEY, targetSessionId);
                setMessages(restoredMessages.length ? restoredMessages : [createWelcomeMessage()]);
            } catch {
                if (!alive) return;
                setSessionId(null);
                setMessages([createWelcomeMessage()]);
            } finally {
                if (alive) setIsRestoring(false);
            }
        };

        void restoreSession();

        return () => {
            alive = false;
        };
    }, []);

    useEffect(() => {
        const topPolicyId = topPolicy?.policy_id || '';
        setSelectedAgentPolicyId(topPolicyId);
        setSelectedRequirementText('');
    }, [topPolicy?.policy_id]);

    useEffect(() => {
        const preferredOption = uploadOptions.find((item) => item.status === 'missing')
            || uploadOptions.find((item) => item.status === 'warning')
            || uploadOptions[0];
        if (!preferredOption) {
            setSelectedRequirementText('');
            return;
        }
        if (!uploadOptions.some((item) => item.requirementText === selectedRequirementText)) {
            setSelectedRequirementText(preferredOption.requirementText);
        }
    }, [uploadOptions, selectedRequirementText]);

    useEffect(() => {
        let alive = true;
        const policyId = selectedAgentPolicy?.policy_id;

        setFormAnalysis(null);
        setFormAnalysisError(null);
        setIsAnalyzingForm(false);

        if (!policyId) {
            setApplicationDetail(null);
            setApplicationDetailError(null);
            setIsLoadingApplicationDetail(false);
            return () => {
                alive = false;
            };
        }

        const load = async () => {
            setIsLoadingApplicationDetail(true);
            setApplicationDetailError(null);
            try {
                const generated = await ApplicationService.getGeneratedApplicationForPolicy(policyId);
                if (!alive) return;
                if (!generated?.id) {
                    setApplicationDetail(null);
                    return;
                }
                const detail = await ApplicationService.getMaterialDetail(generated.id);
                if (alive) setApplicationDetail(detail);
            } catch (err) {
                if (!alive) return;
                setApplicationDetail(null);
                setApplicationDetailError(err instanceof Error ? err.message : '申报表智能体结果读取失败');
            } finally {
                if (alive) setIsLoadingApplicationDetail(false);
            }
        };

        void load();

        return () => {
            alive = false;
        };
    }, [selectedAgentPolicy?.policy_id]);

    const appendAssistantNotice = (content: string) => {
        setMessages((prev) => [
            ...prev,
            {
                id: `assistant-action-${Date.now()}-${Math.random().toString(16).slice(2)}`,
                role: 'assistant',
                content,
            },
        ]);
    };

    const sendMessage = async (text: string) => {
        const message = text.trim();
        if (!message || isLoading) return;

        setInput('');
        setError(null);
        setIsLoading(true);
        const userMessage: ChatMessage = {
            id: `user-${Date.now()}`,
            role: 'user',
            content: message,
        };
        setMessages((prev) => [...prev, userMessage]);

        try {
            const result = await AgentService.sendMessage({
                message,
                session_id: sessionId,
                context: {
                    source: 'policy_agent_page',
                    current_policy_id: selectedAgentPolicy?.policy_id,
                    current_policy_title: selectedAgentPolicy?.title,
                    selected_requirement_text: selectedRequirementText || undefined,
                    application_id: applicationDetail?.applicationId,
                },
            });
            setSessionId(result.session_id);
            localStorage.setItem(AGENT_SESSION_STORAGE_KEY, result.session_id);
            setMessages((prev) => [
                ...prev,
                {
                    id: `assistant-${Date.now()}`,
                    role: 'assistant',
                    content: result.response.content,
                    response: result.response,
                },
            ]);
        } catch (err) {
            const detail = err instanceof Error ? err.message : '智能体请求失败';
            setError(detail);
            setMessages((prev) => [
                ...prev,
                {
                    id: `assistant-error-${Date.now()}`,
                    role: 'assistant',
                    content: '我这边暂时没能完成分析，请确认后端服务已启动后再试。',
                },
            ]);
        } finally {
            setIsLoading(false);
        }
    };

    const startNewConversation = () => {
        localStorage.removeItem(AGENT_SESSION_STORAGE_KEY);
        setSessionId(null);
        setError(null);
        setActionMessage(null);
        setMessages([createWelcomeMessage()]);
    };

    const handleRunMatching = async () => {
        if (isRunningMatching) return;
        setIsRunningMatching(true);
        setActionMessage(null);
        try {
            const result = await AgentService.runMatching();
            const content = `匹配计算完成：新增 ${result.created} 条，更新 ${result.updated} 条，共处理 ${result.total} 条政策。现在可以继续问我“最适合申报什么政策”，我会基于最新匹配结果分析。`;
            setActionMessage({ type: 'success', text: content });
            appendAssistantNotice(content);
        } catch (err) {
            const detail = err instanceof Error ? err.message : '匹配计算失败';
            const content = `一键运行匹配失败：${detail}`;
            setActionMessage({ type: 'error', text: content });
            appendAssistantNotice(content);
        } finally {
            setIsRunningMatching(false);
        }
    };

    const handleGenerateMaterial = async (item: AgentRecommendation) => {
        if (creatingPolicyId) return;
        setCreatingPolicyId(item.policy_id);
        setSelectedAgentPolicyId(item.policy_id);
        setActionMessage(null);
        try {
            const result = await AgentService.generateApplicationMaterial(item.policy_id);
            const hasPackage = Boolean(result.material_package);
            if (result.id) {
                try {
                    const detail = await ApplicationService.getMaterialDetail(result.id);
                    setApplicationDetail(detail);
                    setApplicationDetailError(null);
                } catch {
                    void loadApplicationDetailForPolicy(item.policy_id);
                }
            }
            const content = hasPackage
                ? `已为《${item.title}》更新材料清单/材料包，当前状态：${result.status}。下一步请点击“智能填表”生成官网申报表文件。`
                : `已为《${item.title}》创建申报草稿，当前状态：${result.status}。下一步先补材料，再点击“智能填表”。`;
            setActionMessage({ type: 'success', text: content });
            appendAssistantNotice(content);
        } catch (err) {
            const detail = err instanceof Error ? err.message : '材料清单生成失败';
            const content = `生成《${item.title}》材料清单失败：${detail}`;
            setActionMessage({ type: 'error', text: content });
            appendAssistantNotice(content);
        } finally {
            setCreatingPolicyId(null);
        }
    };

    const pickEvidenceFiles = (accept = '.pdf,.doc,.docx,.xls,.xlsx,.png,.jpg,.jpeg,.bmp') => new Promise<File[]>((resolve) => {
        const input = document.createElement('input');
        input.type = 'file';
        input.accept = accept;
        input.multiple = true;
        let onFocus: (() => void) | null = null;
        const cleanup = () => {
            if (onFocus) window.removeEventListener('focus', onFocus);
        };
        const finish = () => {
            cleanup();
            resolve(Array.from(input.files || []));
        };
        onFocus = () => window.setTimeout(finish, 250);
        input.onchange = finish;
        window.addEventListener('focus', onFocus);
        input.click();
    });

    const handleAnalyzeAgentForm = async () => {
        if (!selectedAgentPolicy || isAnalyzingForm) return;
        setIsAnalyzingForm(true);
        setFormAnalysisError(null);
        setActionMessage(null);
        try {
            const result = await ApplicationService.analyzePolicyForm(selectedAgentPolicy.policy_id);
            setFormAnalysis(result);
            const parsedImageTargets = imageTargetsFromAnalysis(result);
            const imageCount = parsedImageTargets.length;
            if (parsedImageTargets[0]?.fieldLabel) {
                setSelectedRequirementText(userFacingRequirement(parsedImageTargets[0].fieldLabel));
            }
            const matrixSummary = result.field_evidence_matrix?.summary;
            const evidenceText = matrixSummary
                ? `已定位 ${matrixSummary.located || 0} 项，待确认 ${matrixSummary.needs_confirm || 0} 项，缺依据 ${matrixSummary.missing || 0} 项。`
                : '';
            const content = `已解析《${selectedAgentPolicy.title}》的官方申报表：识别字段 ${result.field_count} 个，图片字段 ${imageCount} 个。${evidenceText ? ` ${evidenceText}` : ''}`;
            setActionMessage({ type: 'success', text: content });
            setFormAnalysisDialog({
                type: 'success',
                policyTitle: selectedAgentPolicy.title,
                result,
                imageCount,
            });
            appendAssistantNotice(content);
        } catch (err: any) {
            const apiDetail = err?.response?.data?.detail;
            const detail = typeof apiDetail === 'string'
                ? apiDetail
                : apiDetail?.message || err?.message || '申报表字段解析失败';
            setFormAnalysis(null);
            setFormAnalysisError(detail);
            const content = `申报表字段解析失败：${detail}`;
            setActionMessage({ type: 'error', text: content });
            setFormAnalysisDialog({
                type: 'error',
                policyTitle: selectedAgentPolicy.title,
                message: detail,
            });
            appendAssistantNotice(content);
        } finally {
            setIsAnalyzingForm(false);
        }
    };

    const handleUploadAgentMaterial = async (files: File[]) => {
        if (isUploadingAgentMaterial) return;
        if (!files.length) return;
        setIsUploadingAgentMaterial(true);
        setActionMessage(null);
        try {
            const fileNames = files.map((file) => file.name).join('、');
            if (selectedAgentPolicy) {
                const selectedUploadOption = uploadOptions.find((item) => item.requirementText === selectedRequirementText);
                const requirementText = selectedUploadOption?.materialTemplateName
                    || selectedUploadOption?.label
                    || selectedRequirementText
                    || `其他补充资料：${selectedAgentPolicy.title}`;
                const uploaded = await ApplicationService.uploadPolicyEvidenceMaterials(
                    files,
                    selectedAgentPolicy.policy_id,
                    requirementText,
                    undefined,
                    {
                        materialTemplateId: selectedUploadOption?.targetId,
                        materialTemplateName: selectedUploadOption?.materialTemplateName || requirementText,
                        materialTemplateCategory: selectedUploadOption?.materialTemplateCategory || 'agent_selected_requirement',
                    },
                );
                const primary = uploaded[0];
                if (selectedUploadOption?.targetId && applicationDetail?.applicationId) {
                    await ApplicationService.submitFieldEvidenceFeedback(applicationDetail.applicationId, {
                        fieldLabel: selectedUploadOption.materialTemplateName || selectedUploadOption.label,
                        targetId: selectedUploadOption.targetId,
                        status: 'image_bound',
                        note: '用户在申报表填写智能体中上传材料并绑定到该字段。',
                        sourceName: fileNames,
                        evidence: `字段材料绑定：${fileNames}`,
                        materialId: primary?.id,
                        materialFileName: primary?.name,
                    });
                    setFieldFeedbackOverrides((prev) => ({
                        ...prev,
                        [selectedUploadOption.targetId as string]: 'image_bound',
                        [selectedUploadOption.materialTemplateName || selectedUploadOption.label]: 'image_bound',
                    }));
                }
                await loadApplicationDetailForPolicy(selectedAgentPolicy.policy_id);
            } else {
                await ApplicationService.uploadProjectMaterials(files);
            }
            const content = selectedAgentPolicy
                ? `已上传到《${selectedAgentPolicy.title}》｜材料项：${
                    uploadOptions.find((item) => item.requirementText === selectedRequirementText)?.label || selectedRequirementText || '其他补充资料'
                }｜文件：${fileNames}。`
                : `已上传企业资料：${fileNames}。你可以继续问我适合申报什么政策。`;
            setActionMessage({ type: 'success', text: content });
            appendAssistantNotice(content);
        } catch (err: any) {
            const apiDetail = err?.response?.data?.detail;
            const detail = typeof apiDetail === 'string'
                ? apiDetail
                : apiDetail?.message || err?.message || '上传失败';
            const content = `上传资料失败：${detail}`;
            setActionMessage({ type: 'error', text: content });
            appendAssistantNotice(content);
        } finally {
            setIsUploadingAgentMaterial(false);
        }
    };

    const handleUploadFieldMaterial = async (item: AgentFieldEvidenceItem) => {
        const policyId = selectedAgentPolicy?.policy_id || fieldEvidenceMatrix?.policy_id || '';
        if (!policyId) {
            const content = '请先选择要申报的政策，再上传字段材料。';
            setActionMessage({ type: 'error', text: content });
            appendAssistantNotice(content);
            return;
        }

        const isImageEvidenceField = item.status === 'image'
            || item.status_label.includes('图片')
            || /LOGO|logo|照片|图片|截图|图像|经营场所|主导产品/.test(item.field_label || '');
        const files = await pickEvidenceFiles(isImageEvidenceField ? '.pdf,.png,.jpg,.jpeg,.bmp' : undefined);
        if (!files.length) return;

        setUploadingFieldId(item.id);
        setActionMessage(null);
        try {
            const requirementText = item.field_label || item.suggested_material || selectedRequirementText || '申请表字段补充材料';
            const uploaded = await ApplicationService.uploadPolicyEvidenceMaterials(
                files,
                policyId,
                requirementText,
                undefined,
                {
                    materialTemplateId: item.target_id || item.id,
                    materialTemplateName: item.field_label || requirementText,
                    materialTemplateCategory: isImageEvidenceField ? 'image_field' : 'form_field',
                },
            );
            const fileNames = files.map((file) => file.name).join('、');
            const primary = uploaded[0];
            if (applicationDetail?.applicationId && item.target_id && isImageEvidenceField) {
                await ApplicationService.submitFieldEvidenceFeedback(applicationDetail.applicationId, {
                    fieldLabel: item.field_label,
                    targetId: item.target_id,
                    status: 'image_bound',
                    note: '用户在字段核验中上传材料并绑定到该字段。',
                    sourceName: fileNames,
                    evidence: `字段材料绑定：${fileNames}`,
                    materialId: primary?.id,
                    materialFileName: primary?.name,
                });
                setFieldFeedbackOverrides((prev) => ({
                    ...prev,
                    [item.id]: 'image_bound',
                    ...(item.target_id ? { [item.target_id]: 'image_bound' } : {}),
                    ...(item.field_label ? { [item.field_label]: 'image_bound' } : {}),
                }));
            }
            await loadApplicationDetailForPolicy(policyId);
            const content = `已把 ${fileNames} 上传到字段「${item.field_label}」，后续智能填表会把它作为该字段的候选来源。`;
            setActionMessage({ type: 'success', text: content });
            appendAssistantNotice(content);
        } catch (err: any) {
            const apiDetail = err?.response?.data?.detail;
            const detail = typeof apiDetail === 'string'
                ? apiDetail
                : apiDetail?.message || err?.message || '字段材料上传失败';
            const content = `字段材料上传失败：${detail}`;
            setActionMessage({ type: 'error', text: content });
            appendAssistantNotice(content);
        } finally {
            setUploadingFieldId(null);
        }
    };

    const handleSubmitFieldFeedback = async (
        item: AgentFieldEvidenceItem,
        status: FieldEvidenceFeedbackStatus,
    ) => {
        const applicationId = fieldEvidenceMatrix?.application_id || applicationDetail?.applicationId;
        if (!applicationId) {
            const content = '还没有可回写的申报记录，请先生成材料清单或执行智能填表。';
            setActionMessage({ type: 'error', text: content });
            appendAssistantNotice(content);
            return;
        }

        const feedbackKey = `${item.id}:${status}`;
        setSavingFeedbackKey(feedbackKey);
        setActionMessage(null);
        try {
            await ApplicationService.submitFieldEvidenceFeedback(applicationId, {
                fieldLabel: item.field_label,
                targetId: item.target_id,
                status,
                sourceName: item.source_name,
                evidence: item.evidence,
            });
            setFieldFeedbackOverrides((prev) => ({
                ...prev,
                [item.id]: status,
                ...(item.target_id ? { [item.target_id]: status } : {}),
                ...(item.field_label ? { [item.field_label]: status } : {}),
            }));
            const label = fieldFeedbackLabel(status) || '字段反馈已保存';
            const content = `${label}：${item.field_label}`;
            setActionMessage({ type: 'success', text: content });
            appendAssistantNotice(content);
            const policyId = selectedAgentPolicy?.policy_id || fieldEvidenceMatrix?.policy_id || '';
            if (policyId) {
                await loadApplicationDetailForPolicy(policyId);
            }
        } catch (err: any) {
            const apiDetail = err?.response?.data?.detail;
            const detail = typeof apiDetail === 'string'
                ? apiDetail
                : apiDetail?.message || err?.message || '字段反馈保存失败';
            const content = `字段反馈保存失败：${detail}`;
            setActionMessage({ type: 'error', text: content });
            appendAssistantNotice(content);
        } finally {
            setSavingFeedbackKey(null);
        }
    };

    const handleFillPolicyForm = async () => {
        if (!selectedAgentPolicy || fillingPolicyId) return;
        setFillingPolicyId(selectedAgentPolicy.policy_id);
        setActionMessage(null);
        try {
            const result = await ApplicationService.fillPolicyForm(selectedAgentPolicy.policy_id, {});
            const detail = await ApplicationService.getMaterialDetail(result.application_id);
            setApplicationDetail(detail);
            setApplicationDetailError(null);
            const content = `已完成《${result.template_title}》智能填写：已填 ${result.filled_fields_count} 项，待补/待确认 ${result.pending_fields_count} 项。右侧可查看字段核验并下载文件。`;
            setActionMessage({ type: 'success', text: content });
            appendAssistantNotice(content);
        } catch (err: any) {
            const apiDetail = err?.response?.data?.detail;
            const detail = typeof apiDetail === 'string'
                ? apiDetail
                : apiDetail?.message || err?.message || '智能填写失败';
            const content = `申报表智能填写失败：${detail}`;
            setApplicationDetailError(detail);
            setActionMessage({ type: 'error', text: content });
            appendAssistantNotice(content);
        } finally {
            setFillingPolicyId(null);
        }
    };

    const handleDownloadGeneratedFormFile = async (file: GeneratedFormFile) => {
        try {
            await ApplicationService.downloadGeneratedFile({
                name: file.name,
                file_id: file.fileId,
                file_type: file.fileType,
                download_url: file.downloadUrl,
                local_path: file.localPath,
                variant: file.variant,
            });
        } catch (err: any) {
            const apiDetail = err?.response?.data?.detail;
            const detail = typeof apiDetail === 'string' ? apiDetail : err?.message || '下载失败';
            setActionMessage({ type: 'error', text: detail });
        }
    };

    const handleExportMaterialPackage = async (applicationId: string) => {
        try {
            await ApplicationService.exportDocx(applicationId);
        } catch (err: any) {
            const apiDetail = err?.response?.data?.detail;
            const detail = typeof apiDetail === 'string' ? apiDetail : err?.message || '材料包下载失败';
            const content = `材料包下载失败：${detail}`;
            setActionMessage({ type: 'error', text: content });
            appendAssistantNotice(content);
        }
    };

    return (
        <div className="relative grid h-[calc(100vh-104px)] min-h-[660px] gap-4 xl:grid-cols-[minmax(0,1fr)_390px]">
            <section className="flex min-h-0 flex-col overflow-hidden rounded-3xl border border-white/80 bg-white/90 shadow-[0_24px_80px_rgba(15,23,42,0.08)] ring-1 ring-blue-100/60 backdrop-blur-xl">
                <div className="border-b border-white/70 bg-gradient-to-r from-white via-blue-50/50 to-cyan-50/40 px-5 py-4">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                        <div className="flex items-center gap-2">
                            <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-gradient-to-br from-blue-600 via-cyan-500 to-emerald-400 text-white shadow-md shadow-blue-200 ring-1 ring-white/80">
                                <Bot className="h-5 w-5" />
                            </div>
                            <div>
                                <h1 className="text-lg font-black text-slate-950">申报智能体</h1>
                                <p className="text-xs font-semibold text-slate-500">
                                    大模型规划 + 画像/材料/匹配/图谱工具链，输出可执行申报决策。
                                </p>
                            </div>
                        </div>
                        <div className="flex items-center gap-2">
                            <span className="inline-flex items-center gap-1 rounded-full border border-emerald-100 bg-emerald-50 px-2.5 py-1 text-xs font-black text-emerald-700 shadow-sm">
                                <Activity className="h-3.5 w-3.5 text-emerald-600" />
                                {isRestoring ? '恢复中' : latestResponse ? statusLabel(latestResponse.agent_trace?.at(-1)?.status || 'done') : '待命'}
                            </span>
                            <button
                                onClick={startNewConversation}
                                disabled={isLoading || isRestoring}
                                className="rounded-2xl border border-white/80 bg-white px-3 py-2 text-xs font-black text-slate-700 shadow-sm transition hover:-translate-y-0.5 hover:shadow-md disabled:cursor-not-allowed disabled:opacity-50"
                            >
                                新建对话
                            </button>
                            <button
                                onClick={() => navigate('/policies')}
                                className="rounded-2xl border border-white/80 bg-white px-3 py-2 text-xs font-black text-slate-700 shadow-sm transition hover:-translate-y-0.5 hover:shadow-md"
                            >
                                政策广场
                            </button>
                        </div>
                    </div>
                </div>

                {latestResponse ? (
                    <div className="border-b border-white/70 bg-gradient-to-b from-blue-50/70 to-white/75 p-4">
                        <DecisionBrief
                            response={latestResponse}
                            onOpenPolicy={(policyId) => navigate(`/policy/${policyId}`)}
                            onGenerateMaterial={handleGenerateMaterial}
                            onOpenApplications={() => navigate('/applications')}
                            isGenerating={Boolean(creatingPolicyId)}
                        />
                    </div>
                ) : null}

                <div className="min-h-0 flex-1 overflow-y-auto bg-[linear-gradient(180deg,#f8fbff_0%,#f6fafc_100%)] p-4">
                    <div className="space-y-4">
                        {isRestoring ? (
                            <div className="flex justify-start">
                                <div className="inline-flex items-center gap-2 rounded-2xl border border-white/80 bg-white/90 px-4 py-3 text-sm font-bold text-slate-500 shadow-sm backdrop-blur">
                                    <Loader2 className="h-4 w-4 animate-spin" />
                                    正在恢复历史对话...
                                </div>
                            </div>
                        ) : messages.map((message) => (
                            <div
                                key={message.id}
                                className={`flex ${message.role === 'user' ? 'justify-end' : 'justify-start'}`}
                            >
                                <div
                                    className={`max-w-[84%] rounded-2xl px-4 py-3 text-sm font-semibold leading-relaxed ${
                                        message.role === 'user'
                                            ? 'bg-gradient-to-r from-blue-600 to-cyan-600 text-white shadow-md shadow-blue-200'
                                            : 'border border-white/80 bg-white/90 text-slate-700 shadow-sm shadow-slate-200/70 backdrop-blur'
                                    }`}
                                >
                                    <p>{displayMessageContent(message)}</p>
                                    {message.response && (
                                        <div className="mt-3 space-y-3 border-t border-slate-100 pt-3">
                                            <div className="flex flex-wrap items-center gap-2 text-xs">
                                                <span className={`rounded-full px-2 py-1 font-black ${
                                                    message.response.llm_enabled
                                                        ? 'bg-emerald-50 text-emerald-700'
                                                        : 'bg-red-50 text-red-700'
                                                }`}>
                                                    {message.response.llm_enabled
                                                        ? `LLM ${message.response.model || '已启用'}`
                                                        : 'LLM 未启用'}
                                                </span>
                                                <span className="rounded-full bg-blue-50 px-2 py-1 font-black text-blue-700">
                                                    {message.response.intent.label}
                                                </span>
                                                <span className="font-semibold text-slate-500">
                                                    置信度 {Math.round(message.response.intent.confidence * 100)}%
                                                </span>
                                                {message.response.final_answer_fallback || isWeakAgentContent(message.content) ? (
                                                    <span className="rounded-full bg-amber-50 px-2 py-1 font-black text-amber-700">
                                                        工具结果兜底
                                                    </span>
                                                ) : null}
                                            </div>
                                            <CompactResponseNotes response={message.response} />
                                        </div>
                                    )}
                                </div>
                            </div>
                        ))}
                        {isLoading && (
                            <div className="flex justify-start">
                                <div className="inline-flex items-center gap-2 rounded-2xl border border-white/80 bg-white/90 px-4 py-3 text-sm font-bold text-slate-500 shadow-sm backdrop-blur">
                                    <Loader2 className="h-4 w-4 animate-spin" />
                                    正在调用大模型规划工具并分析申报数据...
                                </div>
                            </div>
                        )}
                    </div>
                </div>

                <div className="shrink-0 border-t border-white/70 bg-white/90 p-3 shadow-[0_-18px_48px_rgba(15,23,42,0.08)] backdrop-blur-xl">
                    <div className="mb-2 flex flex-wrap gap-2">
                        {QUICK_PROMPTS.map((prompt) => (
                            <button
                                key={prompt}
                                onClick={() => sendMessage(prompt)}
                                disabled={isLoading || isRestoring}
                                className="rounded-full border border-white/80 bg-white/90 px-3 py-1.5 text-xs font-bold text-slate-600 shadow-sm transition hover:-translate-y-0.5 hover:border-blue-200 hover:bg-blue-50 hover:text-blue-700 hover:shadow-md disabled:opacity-50"
                            >
                                {prompt}
                            </button>
                        ))}
                    </div>
                    <form
                        onSubmit={(event) => {
                            event.preventDefault();
                            void sendMessage(input);
                        }}
                        className="flex gap-2"
                    >
                        <input
                            value={input}
                            onChange={(event) => setInput(event.target.value)}
                            placeholder="例如：我现在缺哪些材料，先补什么"
                            disabled={isRestoring}
                            className="min-w-0 flex-1 rounded-2xl border border-white/80 bg-white/90 px-4 py-2.5 text-sm font-semibold text-slate-700 shadow-sm outline-none transition focus:border-blue-300 focus:bg-white focus:ring-4 focus:ring-blue-100/70"
                        />
                        <button
                            type="submit"
                            disabled={isLoading || isRestoring || !input.trim()}
                            className="inline-flex items-center gap-2 rounded-2xl bg-gradient-to-r from-blue-600 to-cyan-600 px-4 py-2.5 text-sm font-black text-white shadow-md shadow-blue-200 transition hover:-translate-y-0.5 hover:shadow-lg disabled:cursor-not-allowed disabled:opacity-50"
                        >
                            <Send className="h-4 w-4" />
                            发送
                        </button>
                    </form>
                    {error && <p className="mt-2 text-xs font-semibold text-red-600">{error}</p>}
                </div>
            </section>

            <aside className="hidden min-h-0 flex-col overflow-hidden xl:flex">
                <div className="shrink-0 rounded-3xl border border-white/80 bg-white/90 p-1.5 shadow-[0_16px_46px_rgba(15,23,42,0.08)] ring-1 ring-blue-100/50 backdrop-blur-xl">
                    <div className="grid grid-cols-5 gap-1.5">
                        {RIGHT_PANEL_TABS.map((tab) => (
                            <button
                                key={tab.key}
                                type="button"
                                onClick={() => setRightPanelTab(tab.key)}
                                className={`rounded-xl px-2 py-2 text-xs font-black transition ${
                                    rightPanelTab === tab.key
                                        ? 'bg-gradient-to-r from-blue-600 to-cyan-600 text-white shadow-md shadow-blue-200'
                                        : 'bg-white/70 text-slate-600 hover:bg-blue-50 hover:text-blue-700 hover:shadow-sm'
                                }`}
                            >
                                {tab.label}
                            </button>
                        ))}
                    </div>
                    {actionMessage ? (
                        <div className={`mt-2 rounded-xl px-3 py-2 text-xs font-bold leading-relaxed ${
                            actionMessage.type === 'success'
                                ? 'bg-emerald-50 text-emerald-700'
                                : 'bg-red-50 text-red-700'
                        }`}>
                            {actionMessage.text}
                        </div>
                    ) : null}
                </div>

                <div className="mt-3 min-h-0 flex-1 space-y-3 overflow-y-auto pr-1">
                    <div className={rightPanelTab === 'form' ? 'space-y-3' : 'hidden'}>
                <ApplicationFormAgentPanel
                    policies={recommendedPolicies}
                    policy={selectedAgentPolicy}
                    selectedRequirementText={selectedRequirementText}
                    uploadOptions={uploadOptions}
                    detail={applicationDetail}
                    formAnalysis={formAnalysis}
                    fieldEvidenceMatrix={fieldEvidenceMatrix}
                    isAnalyzingForm={isAnalyzingForm}
                    formAnalysisError={formAnalysisError}
                    isLoading={isLoadingApplicationDetail}
                    isFilling={Boolean(fillingPolicyId)}
                    savingFeedbackKey={savingFeedbackKey}
                    isUploading={isUploadingAgentMaterial}
                    isGeneratingMaterial={Boolean(creatingPolicyId)}
                    error={applicationDetailError}
                    onRefresh={() => {
                        if (selectedAgentPolicy?.policy_id) void loadApplicationDetailForPolicy(selectedAgentPolicy.policy_id);
                    }}
                    onUploadMaterial={handleUploadAgentMaterial}
                    onAnalyzeForm={handleAnalyzeAgentForm}
                    onPolicyChange={setSelectedAgentPolicyId}
                    onRequirementChange={setSelectedRequirementText}
                    onGenerateMaterial={handleGenerateMaterial}
                    onFillPolicyForm={handleFillPolicyForm}
                    onOpenDetail={(applicationId) => navigate(`/applications/${applicationId}/materials`)}
                    onExportPackage={handleExportMaterialPackage}
                    onDownloadFile={handleDownloadGeneratedFormFile}
                    onSubmitFieldFeedback={handleSubmitFieldFeedback}
                />

                <div className="rounded-3xl border border-white/80 bg-white/90 p-4 shadow-[0_16px_46px_rgba(15,23,42,0.07)] ring-1 ring-blue-100/50 backdrop-blur-xl">
                    <div className="mb-3 text-sm font-black text-slate-900">可执行动作</div>
                    <div className="space-y-2">
                        <button
                            onClick={handleRunMatching}
                            disabled={isRunningMatching}
                            className="flex w-full items-center justify-center gap-2 rounded-2xl bg-gradient-to-r from-blue-600 to-cyan-600 px-3 py-3 text-sm font-black text-white shadow-md shadow-blue-200 transition hover:-translate-y-0.5 hover:shadow-lg disabled:cursor-not-allowed disabled:opacity-60"
                        >
                            {isRunningMatching ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
                            {isRunningMatching ? '正在运行匹配' : '一键运行政策匹配'}
                        </button>
                        <button
                            onClick={() => navigate('/applications')}
                            className="flex w-full items-center justify-center gap-2 rounded-2xl border border-white/80 bg-white px-3 py-3 text-sm font-black text-slate-700 shadow-sm transition hover:-translate-y-0.5 hover:bg-slate-50 hover:shadow-md"
                        >
                            <FileCheck2 className="h-4 w-4" />
                            进入申报中心
                        </button>
                    </div>
                </div>
                    </div>

                {rightPanelTab === 'field' && fieldEvidenceMatrix ? (
                    <FieldEvidenceMatrixPanel
                        matrix={fieldEvidenceMatrix}
                        onUploadFieldMaterial={handleUploadFieldMaterial}
                        onSubmitFeedback={handleSubmitFieldFeedback}
                        uploadingFieldId={uploadingFieldId}
                        savingFeedbackKey={savingFeedbackKey}
                    />
                ) : null}

                {rightPanelTab === 'field' && latestResponse ? (
                    <EvidenceMatrixPanel matrix={latestResponse.evidence_matrix} />
                ) : null}

                {rightPanelTab === 'field' && !fieldEvidenceMatrix && !latestResponse?.evidence_matrix ? (
                    <RightPanelEmpty
                        title="暂无字段核验"
                        description="先解析申报表字段，或执行一次智能填表后，这里会显示字段来源、缺失依据和候选材料。"
                    />
                ) : null}

                {rightPanelTab === 'gap' && latestResponse?.material_gap_matrix ? (
                    <MaterialGapMatrixPanel matrix={latestResponse.material_gap_matrix} />
                ) : null}

                {rightPanelTab === 'gap' && latestResponse?.gap_analysis ? (
                    <GapAnalysisPanel
                        gapAnalysis={latestResponse.gap_analysis}
                        onOpenPolicy={(policyId) => navigate(`/policy/${policyId}`)}
                    />
                ) : null}

                {rightPanelTab === 'recommend' && latestResponse?.growth_path ? (
                    <GrowthPathPanel
                        growthPath={latestResponse.growth_path}
                        onOpenPolicy={(policyId) => navigate(`/policy/${policyId}`)}
                    />
                ) : null}

                {rightPanelTab === 'gap' && latestResponse?.next_steps?.length ? (
                    <div className="rounded-3xl border border-white/80 bg-white/90 p-4 shadow-[0_16px_46px_rgba(15,23,42,0.07)] ring-1 ring-blue-100/50 backdrop-blur-xl">
                        <div className="mb-3 text-sm font-black text-slate-900">下一步动作</div>
                        <div className="space-y-2">
                            {latestResponse.next_steps.map((step) => (
                                <button
                                    key={`${step.type}-${step.path}`}
                                    onClick={() => navigate(step.path)}
                                    className="flex w-full items-center justify-between rounded-2xl border border-white/80 bg-white px-3 py-3 text-left text-sm font-black text-slate-700 shadow-sm transition hover:-translate-y-0.5 hover:bg-blue-50 hover:text-blue-700 hover:shadow-md"
                                >
                                    {step.label}
                                    <ArrowRight className="h-4 w-4" />
                                </button>
                            ))}
                        </div>
                    </div>
                ) : null}

                {rightPanelTab === 'gap' && !latestResponse?.material_gap_matrix && !latestResponse?.gap_analysis && !latestResponse?.next_steps?.length ? (
                    <RightPanelEmpty
                        title="暂无缺口分析"
                        description="先发送申报问题或运行政策匹配，智能体会把材料缺口、下一步动作放到这里。"
                    />
                ) : null}

                <div className={rightPanelTab === 'recommend' ? 'space-y-3' : 'hidden'}>
                    {(latestResponse?.recommendations || []).slice(0, 3).map((item, index) => (
                        <RecommendationCard
                            key={item.policy_id}
                            item={item}
                            index={index}
                            onOpenPolicy={(policyId) => navigate(`/policy/${policyId}`)}
                            onGenerateMaterial={handleGenerateMaterial}
                            isCreating={creatingPolicyId === item.policy_id}
                        />
                    ))}
                </div>

                {rightPanelTab === 'recommend' && !latestResponse?.recommendations?.length && !latestResponse?.growth_path ? (
                    <RightPanelEmpty
                        title="暂无推荐结果"
                        description="运行政策匹配或询问适合申报的政策后，这里会显示推荐政策、成长路径和图谱关系。"
                    />
                ) : null}

                <div className={rightPanelTab === 'chain' ? 'rounded-3xl border border-white/80 bg-white/90 p-4 shadow-[0_16px_46px_rgba(15,23,42,0.07)] ring-1 ring-blue-100/50 backdrop-blur-xl' : 'hidden'}>
                    <div className="mb-3 flex items-center gap-2 text-sm font-black text-slate-900">
                        <Sparkles className="h-4 w-4 text-blue-600" />
                        智能体状态
                    </div>
                    {latestResponse ? (
                        <div className="space-y-3 text-xs font-semibold text-slate-600">
                            <div className={`rounded-lg p-3 ${
                                latestResponse.llm_enabled ? 'bg-emerald-50 text-emerald-800' : 'bg-red-50 text-red-800'
                            }`}>
                                <div className="font-black">
                                    {latestResponse.llm_enabled ? '大模型已介入' : '大模型未启用'}
                                </div>
                                <div className="mt-1">
                                    {latestResponse.llm_enabled
                                        ? `模型：${latestResponse.model || '未知'}`
                                        : '未读取到 QWEN_API_KEY，本轮不会伪装成智能体。'}
                                </div>
                            </div>
                            <div className="rounded-lg bg-blue-50 p-3 text-blue-800">
                                <div className="font-black">{latestResponse.intent.label}</div>
                                <div className="mt-1">{latestResponse.intent.description}</div>
                            </div>
                            <div className="rounded-lg bg-slate-50 p-3">
                                企业画像：
                                {latestResponse.profile.ready
                                    ? `${latestResponse.profile.enterprise_name || '已读取'} · 完整度 ${Math.round(latestResponse.profile.completeness_score || 0)}% · 材料 ${latestResponse.profile.material_count || 0} 份`
                                    : latestResponse.profile.message}
                            </div>
                        </div>
                    ) : (
                        <p className="text-sm font-semibold text-slate-500">发送问题后，这里会显示识别到的意图和读取到的数据。</p>
                    )}
                </div>

                {rightPanelTab === 'chain' && latestResponse ? <AgentPipeline response={latestResponse} /> : null}

                {rightPanelTab === 'chain' && latestResponse ? (
                    <MultiAgentExecutionChain steps={latestResponse.agent_execution_chain} />
                ) : null}

                {rightPanelTab === 'chain' && latestResponse?.agent_trace?.length ? (
                    <div className="rounded-3xl border border-white/80 bg-white/90 p-4 shadow-[0_16px_46px_rgba(15,23,42,0.07)] ring-1 ring-blue-100/50 backdrop-blur-xl">
                        <div className="mb-3 text-sm font-black text-slate-900">Agent 轨迹</div>
                        <TraceSteps response={latestResponse} />
                    </div>
                ) : null}

                {rightPanelTab === 'chain' && latestResponse?.tool_steps?.length ? (
                    <div className="rounded-3xl border border-white/80 bg-white/90 p-4 shadow-[0_16px_46px_rgba(15,23,42,0.07)] ring-1 ring-blue-100/50 backdrop-blur-xl">
                        <div className="mb-3 text-sm font-black text-slate-900">调用过程</div>
                        <ToolSteps steps={latestResponse.tool_steps} />
                    </div>
                ) : null}
                </div>
            </aside>
            <AnalyzeFormResultDialog
                dialog={formAnalysisDialog}
                onClose={() => setFormAnalysisDialog(null)}
                onViewFields={() => {
                    setRightPanelTab('field');
                    setFormAnalysisDialog(null);
                }}
                onFill={() => {
                    setFormAnalysisDialog(null);
                    void handleFillPolicyForm();
                }}
                isFilling={Boolean(fillingPolicyId)}
            />
        </div>
    );
}
