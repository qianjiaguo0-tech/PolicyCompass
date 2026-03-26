import { useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, Building2, AlertCircle, TrendingUp, Tags, Milestone, ShieldAlert, Send } from 'lucide-react';

import { CollaborationService } from '../../services/collaborationService';
import type { CollabOpportunityDetail } from '../../types/collaboration';

export default function CollaborationDetailPage() {
    const { id } = useParams<{ id: string }>();
    const navigate = useNavigate();
    const [item, setItem] = useState<CollabOpportunityDetail | null>(null);
    const [isLoading, setIsLoading] = useState(true);
    const [isSubmitting, setIsSubmitting] = useState(false);

    useEffect(() => {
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
        void load();
    }, [id]);

    const handleConnect = async () => {
        if (!id || !item || item.status === 'connected') return;
        setIsSubmitting(true);
        try {
            await CollaborationService.sendConnectRequest(id);
            setItem({ ...item, status: 'connected', statusLabel: '已对接' });
        } finally {
            setIsSubmitting(false);
        }
    };

    if (isLoading) {
        return (
            <div className="w-full max-w-[1200px] mx-auto p-8 animate-pulse">
                <div className="h-8 w-48 bg-slate-100 rounded mb-6"></div>
                <div className="h-64 bg-slate-100 rounded-xl"></div>
            </div>
        );
    }

    if (!item) {
        return (
            <div className="w-full max-w-[1200px] mx-auto p-8">
                <button
                    onClick={() => navigate('/collaboration')}
                    className="inline-flex items-center gap-1 text-sm text-slate-600 hover:text-slate-800"
                >
                    <ArrowLeft className="w-4 h-4" />
                    返回产业协同
                </button>
                <div className="mt-6 bg-white rounded-xl border border-slate-200 p-10 text-center text-slate-500">
                    未找到该协同机会
                </div>
            </div>
        );
    }

    return (
        <div className="w-full max-w-[1200px] mx-auto space-y-6 pb-16 px-4 md:px-8 animate-fade-in">
            <button
                onClick={() => navigate('/collaboration')}
                className="inline-flex items-center gap-1 text-sm text-slate-600 hover:text-slate-800 mt-4"
            >
                <ArrowLeft className="w-4 h-4" />
                返回产业协同
            </button>

            <div className="bg-white rounded-xl border border-slate-200 shadow-sm p-6 space-y-5">
                <div className="flex flex-wrap items-center gap-2">
                    <span className="px-2 py-0.5 bg-blue-50 text-blue-600 border border-blue-100 text-xs font-bold rounded">
                        {item.type}
                    </span>
                    <h1 className="text-2xl font-bold text-slate-800">{item.policyTitle}</h1>
                </div>

                <div className="flex items-center gap-2 text-sm text-slate-600 bg-slate-50 w-fit px-3 py-1.5 rounded-lg border border-slate-100">
                    <Building2 className="w-4 h-4 text-slate-400" />
                    <span className="font-semibold text-slate-700">合作方：</span>
                    <span>{item.partnerName}</span>
                    <span className="text-slate-400 mx-1">|</span>
                    <span className="text-slate-500">{item.partnerInfo}</span>
                </div>

                <div className="space-y-3">
                    <div className="grid grid-cols-[90px_1fr] gap-2 items-start">
                        <span className="text-sm text-slate-500 font-medium pt-0.5">协同模式</span>
                        <p className="text-sm text-slate-700 leading-relaxed">{item.collaborationModeLabel || '未定义'}</p>
                    </div>

                    <div className="grid grid-cols-[90px_1fr] gap-2 items-start">
                        <span className="text-sm text-slate-500 font-medium pt-0.5">牵头主体</span>
                        <p className="text-sm text-slate-700 leading-relaxed">{item.leadParty || '待确认'}</p>
                    </div>

                    <div className="grid grid-cols-[90px_1fr] gap-2 items-start">
                        <span className="text-sm text-slate-500 font-medium pt-0.5">角色分工</span>
                        <p className="text-sm text-slate-700 leading-relaxed">
                            我方：{item.myRole || '待确认'}；合作方：{item.partnerRole || '待确认'}
                        </p>
                    </div>

                    <div className="grid grid-cols-[90px_1fr] gap-2 items-start">
                        <span className="text-sm text-slate-500 font-medium pt-0.5">需求描述</span>
                        <p className="text-sm text-slate-700 leading-relaxed">{item.description}</p>
                    </div>

                    {item.matchReason && (
                        <div className="grid grid-cols-[90px_1fr] gap-2 items-start">
                            <span className="text-sm text-slate-500 font-medium pt-0.5">匹配理由</span>
                            <p className="text-sm text-slate-700 leading-relaxed">{item.matchReason}</p>
                        </div>
                    )}

                    {item.blocker && (
                        <div className="grid grid-cols-[90px_1fr] gap-2 items-start">
                            <span className="text-sm text-slate-500 font-medium pt-0.5 flex items-center gap-1">
                                <AlertCircle className="w-3.5 h-3.5 text-red-500" />
                                卡点
                            </span>
                            <p className="text-sm font-bold text-red-600 leading-relaxed">{item.blocker}</p>
                        </div>
                    )}

                    <div className="grid grid-cols-[90px_1fr] gap-2 items-center">
                        <span className="text-sm text-slate-500 font-medium flex items-center gap-1">
                            <TrendingUp className="w-3.5 h-3.5 text-green-500" />
                            预估收益
                        </span>
                        <p className="text-sm font-bold text-blue-600">{item.expectedReturn}</p>
                    </div>
                </div>

                {item.implicitTags.length > 0 && (
                    <div className="rounded-xl border border-slate-200 p-4 bg-slate-50 space-y-3">
                        <div className="text-sm font-semibold text-slate-700 flex items-center gap-2">
                            <Tags className="w-4 h-4 text-blue-600" />
                            隐性标签命中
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
                        <div className="rounded-xl border border-orange-200 p-4 bg-orange-50/40 space-y-2">
                            <div className="text-sm font-semibold text-orange-700 flex items-center gap-2">
                                <ShieldAlert className="w-4 h-4" />
                                风险与建议
                            </div>
                            <ul className="space-y-1 text-sm text-orange-700">
                                {item.riskSuggestions.map((x) => (
                                    <li key={x}>- {x}</li>
                                ))}
                            </ul>
                        </div>
                        <div className="rounded-xl border border-blue-200 p-4 bg-blue-50/40 space-y-2">
                            <div className="text-sm font-semibold text-blue-700 flex items-center gap-2">
                                <Send className="w-4 h-4" />
                                推荐动作
                            </div>
                            <ul className="space-y-1 text-sm text-blue-700">
                                {item.recommendedActions.map((x) => (
                                    <li key={x}>- {x}</li>
                                ))}
                            </ul>
                        </div>
                    </div>
                )}

                {item.consortiumMembers.length > 0 && (
                    <div className="rounded-xl border border-slate-200 p-4 bg-slate-50 space-y-2">
                        <div className="text-sm font-semibold text-slate-700">联合体成员</div>
                        <div className="text-sm text-slate-600">{item.consortiumMembers.join('、')}</div>
                    </div>
                )}

                <div className="pt-3 border-t border-slate-100 flex items-center justify-end gap-3">
                    <button
                        onClick={() => navigate('/collaboration')}
                        className="px-4 py-2 text-sm font-semibold text-slate-600 border border-slate-200 rounded-lg hover:bg-slate-50"
                    >
                        返回列表
                    </button>
                    <button
                        onClick={() => { void handleConnect(); }}
                        disabled={isSubmitting || item.status === 'connected'}
                        className={`px-4 py-2 text-sm font-semibold rounded-lg text-white ${
                            item.status === 'connected' ? 'bg-emerald-600/70 cursor-not-allowed' : 'bg-blue-600 hover:bg-blue-700'
                        }`}
                    >
                        {item.status === 'connected' ? '已对接' : isSubmitting ? '提交中...' : '发起对接'}
                    </button>
                </div>
            </div>
        </div>
    );
}
