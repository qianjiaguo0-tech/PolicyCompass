import { useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import {
    AlertCircle,
    ArrowLeft,
    Building2,
    CheckCircle2,
    FileText,
    Milestone,
    Send,
    ShieldAlert,
    Tags,
    TrendingUp,
    XCircle,
} from 'lucide-react';

import { CollaborationService } from '../../services/collaborationService';
import type { CollabOpportunityDetail } from '../../types/collaboration';

export default function CollaborationDetailPage() {
    const { id } = useParams<{ id: string }>();
    const navigate = useNavigate();
    const [item, setItem] = useState<CollabOpportunityDetail | null>(null);
    const [isLoading, setIsLoading] = useState(true);
    const [isSubmitting, setIsSubmitting] = useState(false);
    const [notice, setNotice] = useState<string | null>(null);

    const load = async () => {
        setIsLoading(true);
        try {
            if (!id) {
                setItem(null);
                return;
            }
            const detail = await CollaborationService.getOpportunityDetail(id);
            setItem(detail);
        } catch {
            setItem(null);
        } finally {
            setIsLoading(false);
        }
    };

    useEffect(() => {
        void load();
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [id]);

    const reloadDetail = async () => {
        if (!id) return;
        const detail = await CollaborationService.getOpportunityDetail(id);
        setItem(detail);
    };

    const handleConnect = async () => {
        if (!id || !item) return;
        setIsSubmitting(true);
        try {
            await CollaborationService.sendConnectRequest(id);
            await reloadDetail();
            setNotice('协同邀请已发出，对方会在消息中心收到提醒。');
        } finally {
            setIsSubmitting(false);
        }
    };

    const handleAccept = async () => {
        if (!id || !item) return;
        setIsSubmitting(true);
        try {
            const result = await CollaborationService.acceptRequest(id);
            await reloadDetail();
            setNotice(result.application_id ? '已接受邀请，并生成协同申报记录。' : '已接受邀请。');
        } finally {
            setIsSubmitting(false);
        }
    };

    const handleReject = async () => {
        if (!id || !item) return;
        setIsSubmitting(true);
        try {
            await CollaborationService.rejectRequest(id);
            await reloadDetail();
            setNotice('已拒绝该协同邀请。');
        } finally {
            setIsSubmitting(false);
        }
    };

    if (isLoading) {
        return (
            <div className="w-full max-w-[1200px] mx-auto p-8 animate-pulse">
                <div className="h-8 w-48 bg-slate-100 rounded mb-6" />
                <div className="h-64 bg-slate-100 rounded-xl" />
            </div>
        );
    }

    if (!item) {
        return (
            <div className="w-full max-w-[1200px] mx-auto p-8">
                <BackButton onClick={() => navigate('/collaboration')} />
                <div className="mt-6 bg-white rounded-xl border border-slate-200 p-10 text-center text-slate-500">
                    未找到该协同机会
                </div>
            </div>
        );
    }

    const canInvite = item.status === 'suggested' || item.status === 'pending_response' || item.status === 'needs_info';
    const canRespond = item.status === 'received';

    return (
        <div className="w-full max-w-[1200px] mx-auto space-y-6 pb-16 px-4 md:px-8 animate-fade-in">
            <BackButton onClick={() => navigate('/collaboration')} />

            {notice && (
                <div className="rounded-lg border border-blue-100 bg-blue-50 px-4 py-3 text-sm font-semibold text-blue-700">
                    {notice}
                </div>
            )}

            <div className="bg-white rounded-xl border border-slate-200 shadow-sm p-6 space-y-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex flex-wrap items-center gap-2">
                        <span className="px-2 py-0.5 bg-blue-50 text-blue-600 border border-blue-100 text-xs font-bold rounded">
                            {item.type}
                        </span>
                        <span className="px-2 py-0.5 bg-slate-50 text-slate-600 border border-slate-200 text-xs font-bold rounded">
                            {item.statusLabel}
                        </span>
                        <h1 className="text-2xl font-bold text-slate-800">{item.policyTitle}</h1>
                    </div>
                </div>

                <div className="flex items-center gap-2 text-sm text-slate-600 bg-slate-50 w-fit px-3 py-1.5 rounded-lg border border-slate-100">
                    <Building2 className="w-4 h-4 text-slate-400" />
                    <span className="font-semibold text-slate-700">合作方：</span>
                    <span>{item.partnerName}</span>
                    {item.partnerInfo && (
                        <>
                            <span className="text-slate-400 mx-1">|</span>
                            <span className="text-slate-500">{item.partnerInfo}</span>
                        </>
                    )}
                </div>

                <div className="space-y-3">
                    <InfoRow label="协同模式">{item.collaborationModeLabel || '待定义'}</InfoRow>
                    <InfoRow label="牵头主体">{item.leadParty || '待确认'}</InfoRow>
                    <InfoRow label="角色分工">
                        我方：{item.myRole || '待确认'}；合作方：{item.partnerRole || '待确认'}
                    </InfoRow>
                    <InfoRow label="需求描述">{item.description}</InfoRow>
                    {item.matchReason && <InfoRow label="匹配理由">{item.matchReason}</InfoRow>}
                    {item.blocker && (
                        <InfoRow
                            label={
                                <span className="flex items-center gap-1">
                                    <AlertCircle className="w-3.5 h-3.5 text-red-500" />
                                    卡点
                                </span>
                            }
                        >
                            <span className="font-bold text-red-600">{item.blocker}</span>
                        </InfoRow>
                    )}
                    <InfoRow
                        label={
                            <span className="flex items-center gap-1">
                                <TrendingUp className="w-3.5 h-3.5 text-green-500" />
                                预计收益
                            </span>
                        }
                    >
                        <span className="font-bold text-blue-600">{item.expectedReturn}</span>
                    </InfoRow>
                </div>

                {item.implicitTags.length > 0 && (
                    <div className="rounded-xl border border-slate-200 p-4 bg-slate-50 space-y-3">
                        <div className="text-sm font-semibold text-slate-700 flex items-center gap-2">
                            <Tags className="w-4 h-4 text-blue-600" />
                            命中标签
                        </div>
                        <div className="flex flex-wrap gap-2">
                            {item.implicitTags.map((tag) => (
                                <span key={tag} className="text-xs px-2.5 py-1 rounded-full bg-blue-50 border border-blue-200 text-blue-700">
                                    {tag}
                                </span>
                            ))}
                        </div>
                    </div>
                )}

                {item.milestones.length > 0 && (
                    <div className="rounded-xl border border-slate-200 p-4 bg-white space-y-3">
                        <div className="text-sm font-semibold text-slate-700 flex items-center gap-2">
                            <Milestone className="w-4 h-4 text-emerald-600" />
                            推进路径
                        </div>
                        <div className="space-y-2">
                            {item.milestones.map((m, idx) => (
                                <div key={`${m.step}-${idx}`} className="text-sm text-slate-700 rounded-lg border border-slate-100 bg-slate-50 px-3 py-2">
                                    <span className="font-semibold mr-2">{idx + 1}. {m.step}</span>
                                    <span className="text-slate-500">负责人：{m.owner || '待定'}；预计：{m.eta || '待定'}</span>
                                </div>
                            ))}
                        </div>
                    </div>
                )}

                {(item.riskSuggestions.length > 0 || item.recommendedActions.length > 0) && (
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                        <InfoPanel
                            icon={<ShieldAlert className="w-4 h-4" />}
                            title="风险与建议"
                            tone="orange"
                            items={item.riskSuggestions}
                        />
                        <InfoPanel
                            icon={<Send className="w-4 h-4" />}
                            title="推荐动作"
                            tone="blue"
                            items={item.recommendedActions}
                        />
                    </div>
                )}

                {item.consortiumMembers.length > 0 && (
                    <div className="rounded-xl border border-slate-200 p-4 bg-slate-50 space-y-2">
                        <div className="text-sm font-semibold text-slate-700">联合体成员</div>
                        <div className="text-sm text-slate-600">{item.consortiumMembers.join('、')}</div>
                    </div>
                )}

                <div className="pt-3 border-t border-slate-100 flex flex-wrap items-center justify-end gap-3">
                    <button
                        onClick={() => navigate('/collaboration')}
                        className="px-4 py-2 text-sm font-semibold text-slate-600 border border-slate-200 rounded-lg hover:bg-slate-50"
                    >
                        返回列表
                    </button>

                    {canInvite && (
                        <button
                            onClick={() => { void handleConnect(); }}
                            disabled={isSubmitting}
                            className="px-4 py-2 text-sm font-semibold rounded-lg text-white bg-blue-600 hover:bg-blue-700 disabled:opacity-70 inline-flex items-center gap-1.5"
                        >
                            <Send className="w-4 h-4" />
                            {isSubmitting ? '提交中...' : '发起协同邀请'}
                        </button>
                    )}

                    {item.status === 'invited' && (
                        <span className="px-4 py-2 text-sm font-semibold rounded-lg text-amber-700 bg-amber-50 border border-amber-100">
                            等待对方回应
                        </span>
                    )}

                    {canRespond && (
                        <>
                            <button
                                onClick={() => { void handleReject(); }}
                                disabled={isSubmitting}
                                className="px-4 py-2 text-sm font-semibold rounded-lg text-slate-600 border border-slate-200 hover:bg-slate-50 disabled:opacity-70 inline-flex items-center gap-1.5"
                            >
                                <XCircle className="w-4 h-4" />
                                拒绝
                            </button>
                            <button
                                onClick={() => { void handleAccept(); }}
                                disabled={isSubmitting}
                                className="px-4 py-2 text-sm font-semibold rounded-lg text-white bg-emerald-600 hover:bg-emerald-700 disabled:opacity-70 inline-flex items-center gap-1.5"
                            >
                                <CheckCircle2 className="w-4 h-4" />
                                {isSubmitting ? '处理中...' : '接受并生成申报'}
                            </button>
                        </>
                    )}

                    {item.status === 'connected' && (
                        <button
                            onClick={() => navigate(item.applicationId ? `/applications/${item.applicationId}/materials` : '/applications')}
                            className="px-4 py-2 text-sm font-semibold rounded-lg text-white bg-emerald-600 hover:bg-emerald-700 inline-flex items-center gap-1.5"
                        >
                            <FileText className="w-4 h-4" />
                            进入申报中心
                        </button>
                    )}
                </div>
            </div>
        </div>
    );
}

function BackButton({ onClick }: { onClick: () => void }) {
    return (
        <button
            onClick={onClick}
            className="inline-flex items-center gap-1 text-sm text-slate-600 hover:text-slate-800 mt-4"
        >
            <ArrowLeft className="w-4 h-4" />
            返回产业协同
        </button>
    );
}

function InfoRow({ label, children }: { label: ReactNode; children: ReactNode }) {
    return (
        <div className="grid grid-cols-[90px_1fr] gap-2 items-start">
            <span className="text-sm text-slate-500 font-medium pt-0.5">{label}</span>
            <p className="text-sm text-slate-700 leading-relaxed">{children}</p>
        </div>
    );
}

function InfoPanel({
    icon,
    title,
    tone,
    items,
}: {
    icon: ReactNode;
    title: string;
    tone: 'orange' | 'blue';
    items: string[];
}) {
    const styles =
        tone === 'orange'
            ? 'border-orange-200 bg-orange-50/40 text-orange-700'
            : 'border-blue-200 bg-blue-50/40 text-blue-700';
    return (
        <div className={`rounded-xl border p-4 space-y-2 ${styles}`}>
            <div className="text-sm font-semibold flex items-center gap-2">
                {icon}
                {title}
            </div>
            {items.length === 0 ? (
                <p className="text-sm opacity-80">暂无</p>
            ) : (
                <ul className="space-y-1 text-sm">
                    {items.map((item) => (
                        <li key={item}>- {item}</li>
                    ))}
                </ul>
            )}
        </div>
    );
}
