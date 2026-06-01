import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
    Activity,
    ArrowRight,
    Bot,
    CheckCircle2,
    CircleAlert,
    FileCheck2,
    GitBranch,
    Gauge,
    Loader2,
    Send,
    ShieldCheck,
    Sparkles,
    Target,
    Workflow,
} from 'lucide-react';

import { AgentService } from '../../services/agentService';
import type {
    AgentAnalysisBlock,
    AgentGapAnalysis,
    AgentGrowthPath,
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
    if (status === 'done') return 'text-emerald-700 bg-emerald-50';
    if (status === 'blocked') return 'text-red-700 bg-red-50';
    if (status === 'fallback') return 'text-amber-700 bg-amber-50';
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
    if (status === 'blocked') return '阻塞';
    if (status === 'failed') return '失败';
    if (status === 'empty') return '为空';
    if (status === 'fallback') return '兜底';
    return status || '待处理';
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
        <div className="rounded-lg border border-slate-200 bg-white p-4">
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
        <div className="rounded-lg border border-blue-100 bg-gradient-to-br from-white via-blue-50/60 to-emerald-50/40 p-4 shadow-sm">
            <div className="mb-4 flex items-start justify-between gap-3">
                <div className="min-w-0">
                    <div className="mb-2 flex flex-wrap items-center gap-2">
                        <span className={`rounded-full px-2 py-1 text-xs font-black ${
                            response.llm_enabled ? 'bg-emerald-600 text-white' : 'bg-red-600 text-white'
                        }`}>
                            {response.llm_enabled ? '大模型已介入' : '大模型未启用'}
                        </span>
                        <span className="rounded-full bg-blue-600 px-2 py-1 text-xs font-black text-white">
                            {response.intent.label}
                        </span>
                        {response.final_answer_fallback ? (
                            <span className="rounded-full bg-amber-50 px-2 py-1 text-xs font-black text-amber-700">
                                工具结果兜底
                            </span>
                        ) : null}
                        {generatedAt ? (
                            <span className="rounded-full bg-white px-2 py-1 text-xs font-black text-slate-500">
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
                    <span className={`shrink-0 rounded-lg px-3 py-2 text-sm font-black ${scoreClass(top.score)}`}>
                        {scoreLabel(top.score)}
                    </span>
                ) : null}
            </div>

            <div className="mb-4 grid grid-cols-4 gap-2">
                <div className="rounded-lg bg-white/80 px-3 py-2">
                    <div className="flex items-center gap-1 text-[11px] font-bold text-slate-500">
                        <Gauge className="h-3.5 w-3.5" />
                        置信度
                    </div>
                    <div className="mt-1 text-base font-black text-slate-950">{Math.round(response.intent.confidence * 100)}%</div>
                </div>
                <div className="rounded-lg bg-white/80 px-3 py-2">
                    <div className="flex items-center gap-1 text-[11px] font-bold text-slate-500">
                        <FileCheck2 className="h-3.5 w-3.5" />
                        材料
                    </div>
                    <div className="mt-1 text-base font-black text-slate-950">{materialCount}</div>
                </div>
                <div className="rounded-lg bg-white/80 px-3 py-2">
                    <div className="flex items-center gap-1 text-[11px] font-bold text-slate-500">
                        <CircleAlert className="h-3.5 w-3.5" />
                        缺口
                    </div>
                    <div className="mt-1 text-base font-black text-slate-950">{blockerCount}</div>
                </div>
                <div className="rounded-lg bg-white/80 px-3 py-2">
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
                        className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-3 py-2 text-xs font-black text-white hover:bg-blue-700"
                    >
                        查看首推政策
                        <ArrowRight className="h-3.5 w-3.5" />
                    </button>
                    <button
                        onClick={() => onGenerateMaterial(top)}
                        disabled={isGenerating}
                        className="inline-flex items-center gap-2 rounded-lg border border-emerald-200 bg-white px-3 py-2 text-xs font-black text-emerald-700 hover:bg-emerald-50 disabled:cursor-not-allowed disabled:opacity-60"
                    >
                        {isGenerating ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FileCheck2 className="h-3.5 w-3.5" />}
                        生成材料清单
                    </button>
                    <button
                        onClick={onOpenApplications}
                        className="inline-flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-black text-slate-700 hover:bg-slate-50"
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
        <div className="rounded-lg border border-slate-200 bg-white p-4">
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
                <div className="rounded-lg bg-slate-50 px-2 py-2">
                    <div className="text-base font-black text-slate-950">{gapAnalysis.summary?.blocker_count ?? blockers.length}</div>
                    <div className="text-[11px] font-bold text-slate-500">缺口</div>
                </div>
                <div className="rounded-lg bg-red-50 px-2 py-2">
                    <div className="text-base font-black text-red-700">{gapAnalysis.summary?.high_blocker_count ?? 0}</div>
                    <div className="text-[11px] font-bold text-red-600">高优先级</div>
                </div>
                <div className="rounded-lg bg-emerald-50 px-2 py-2">
                    <div className="text-base font-black text-emerald-700">{gapAnalysis.summary?.ready_item_count ?? 0}</div>
                    <div className="text-[11px] font-bold text-emerald-700">已具备</div>
                </div>
            </div>

            <div className="space-y-2">
                {blockers.slice(0, 4).map((blocker, index) => (
                    <div key={`${blocker.gap_desc}-${index}`} className={`rounded-lg border p-3 ${severityClass(blocker.severity)}`}>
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
                    <div className="rounded-lg bg-emerald-50 p-3 text-xs font-bold text-emerald-700">
                        当前没有识别到强阻塞缺口，可以进入材料包预审。
                    </div>
                ) : null}
            </div>

            {gapAnalysis.next_actions?.length ? (
                <div className="mt-3 rounded-lg bg-slate-50 p-3">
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
                className="mt-3 flex w-full items-center justify-center gap-2 rounded-lg border border-blue-200 bg-blue-50 px-3 py-2 text-xs font-black text-blue-700 hover:bg-blue-100"
            >
                查看政策详情
                <ArrowRight className="h-3.5 w-3.5" />
            </button>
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
                context: { source: 'policy_agent_page' },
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
        setActionMessage(null);
        try {
            const result = await AgentService.generateApplicationMaterial(item.policy_id);
            const hasPackage = Boolean(result.material_package);
            const content = hasPackage
                ? `已为《${item.title}》生成材料清单/材料包，当前状态：${result.status}。可以进入申报中心继续补材料和预审。`
                : `已为《${item.title}》创建申报草稿，当前状态：${result.status}。可以进入申报中心继续生成材料包。`;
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

    return (
        <div className="grid h-[calc(100vh-120px)] min-h-[640px] gap-5 xl:grid-cols-[minmax(0,1fr)_420px]">
            <section className="flex min-h-0 flex-col overflow-hidden rounded-lg border border-slate-200 bg-white">
                <div className="border-b border-slate-100 px-5 py-4">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                        <div className="flex items-center gap-2">
                            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-blue-600 text-white">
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
                            <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2 py-1 text-xs font-black text-slate-600">
                                <Activity className="h-3.5 w-3.5 text-emerald-600" />
                                {isRestoring ? '恢复中' : latestResponse ? statusLabel(latestResponse.agent_trace?.at(-1)?.status || 'done') : '待命'}
                            </span>
                            <button
                                onClick={startNewConversation}
                                disabled={isLoading || isRestoring}
                                className="rounded-lg border border-slate-200 px-3 py-2 text-xs font-black text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                            >
                                新建对话
                            </button>
                            <button
                                onClick={() => navigate('/policies')}
                                className="rounded-lg border border-slate-200 px-3 py-2 text-xs font-black text-slate-700 hover:bg-slate-50"
                            >
                                政策广场
                            </button>
                        </div>
                    </div>
                </div>

                {latestResponse ? (
                    <div className="border-b border-slate-100 bg-slate-50/70 p-4">
                        <DecisionBrief
                            response={latestResponse}
                            onOpenPolicy={(policyId) => navigate(`/policy/${policyId}`)}
                            onGenerateMaterial={handleGenerateMaterial}
                            onOpenApplications={() => navigate('/applications')}
                            isGenerating={Boolean(creatingPolicyId)}
                        />
                    </div>
                ) : null}

                <div className="min-h-0 flex-1 overflow-y-auto bg-slate-50 p-4">
                    <div className="space-y-4">
                        {isRestoring ? (
                            <div className="flex justify-start">
                                <div className="inline-flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-4 py-3 text-sm font-bold text-slate-500">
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
                                    className={`max-w-[86%] rounded-lg px-4 py-3 text-sm font-semibold leading-relaxed ${
                                        message.role === 'user'
                                            ? 'bg-blue-600 text-white'
                                            : 'border border-slate-200 bg-white text-slate-700 shadow-sm'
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
                                <div className="inline-flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-4 py-3 text-sm font-bold text-slate-500">
                                    <Loader2 className="h-4 w-4 animate-spin" />
                                    正在调用大模型规划工具并分析申报数据...
                                </div>
                            </div>
                        )}
                    </div>
                </div>

                <div className="shrink-0 border-t border-slate-100 bg-white p-3 shadow-[0_-10px_30px_rgba(15,23,42,0.04)]">
                    <div className="mb-2 flex flex-wrap gap-2">
                        {QUICK_PROMPTS.map((prompt) => (
                            <button
                                key={prompt}
                                onClick={() => sendMessage(prompt)}
                                disabled={isLoading || isRestoring}
                                className="rounded-full border border-slate-200 px-3 py-1.5 text-xs font-bold text-slate-600 hover:bg-slate-50 disabled:opacity-50"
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
                            className="min-w-0 flex-1 rounded-lg border border-slate-200 px-4 py-2.5 text-sm font-semibold text-slate-700 outline-none focus:border-blue-500"
                        />
                        <button
                            type="submit"
                            disabled={isLoading || isRestoring || !input.trim()}
                            className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2.5 text-sm font-black text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
                        >
                            <Send className="h-4 w-4" />
                            发送
                        </button>
                    </form>
                    {error && <p className="mt-2 text-xs font-semibold text-red-600">{error}</p>}
                </div>
            </section>

            <aside className="hidden min-h-0 flex-col gap-4 overflow-y-auto xl:flex">
                <div className="rounded-lg border border-slate-200 bg-white p-4">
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

                {latestResponse ? <AgentPipeline response={latestResponse} /> : null}

                <div className="rounded-lg border border-slate-200 bg-white p-4">
                    <div className="mb-3 text-sm font-black text-slate-900">可执行动作</div>
                    <div className="space-y-2">
                        <button
                            onClick={handleRunMatching}
                            disabled={isRunningMatching}
                            className="flex w-full items-center justify-center gap-2 rounded-lg bg-blue-600 px-3 py-3 text-sm font-black text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-60"
                        >
                            {isRunningMatching ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
                            {isRunningMatching ? '正在运行匹配' : '一键运行政策匹配'}
                        </button>
                        <button
                            onClick={() => navigate('/applications')}
                            className="flex w-full items-center justify-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-3 text-sm font-black text-slate-700 hover:bg-slate-50"
                        >
                            <FileCheck2 className="h-4 w-4" />
                            进入申报中心
                        </button>
                    </div>
                    {actionMessage && (
                        <div className={`mt-3 rounded-lg px-3 py-2 text-xs font-bold leading-relaxed ${
                            actionMessage.type === 'success'
                                ? 'bg-emerald-50 text-emerald-700'
                                : 'bg-red-50 text-red-700'
                        }`}>
                            {actionMessage.text}
                        </div>
                    )}
                </div>

                {latestResponse?.agent_trace?.length ? (
                    <div className="rounded-lg border border-slate-200 bg-slate-50 p-4">
                        <div className="mb-3 text-sm font-black text-slate-900">Agent 轨迹</div>
                        <TraceSteps response={latestResponse} />
                    </div>
                ) : null}

                {latestResponse?.tool_steps?.length ? (
                    <div className="rounded-lg border border-slate-200 bg-slate-50 p-4">
                        <div className="mb-3 text-sm font-black text-slate-900">调用过程</div>
                        <ToolSteps steps={latestResponse.tool_steps} />
                    </div>
                ) : null}

                {latestResponse?.gap_analysis ? (
                    <GapAnalysisPanel
                        gapAnalysis={latestResponse.gap_analysis}
                        onOpenPolicy={(policyId) => navigate(`/policy/${policyId}`)}
                    />
                ) : null}

                {latestResponse?.growth_path ? (
                    <GrowthPathPanel
                        growthPath={latestResponse.growth_path}
                        onOpenPolicy={(policyId) => navigate(`/policy/${policyId}`)}
                    />
                ) : null}

                {latestResponse?.next_steps?.length ? (
                    <div className="rounded-lg border border-slate-200 bg-white p-4">
                        <div className="mb-3 text-sm font-black text-slate-900">下一步动作</div>
                        <div className="space-y-2">
                            {latestResponse.next_steps.map((step) => (
                                <button
                                    key={`${step.type}-${step.path}`}
                                    onClick={() => navigate(step.path)}
                                    className="flex w-full items-center justify-between rounded-lg bg-slate-50 px-3 py-3 text-left text-sm font-black text-slate-700 hover:bg-blue-50 hover:text-blue-700"
                                >
                                    {step.label}
                                    <ArrowRight className="h-4 w-4" />
                                </button>
                            ))}
                        </div>
                    </div>
                ) : null}

                <div className="space-y-3">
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
            </aside>
        </div>
    );
}
