import { useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, Building2, AlertCircle, TrendingUp } from 'lucide-react';

import { CollaborationService } from '../../services/collaborationService';
import type { CollabOpportunity } from '../../types/collaboration';

export default function CollaborationDetailPage() {
    const { id } = useParams<{ id: string }>();
    const navigate = useNavigate();
    const [item, setItem] = useState<CollabOpportunity | null>(null);
    const [isLoading, setIsLoading] = useState(true);

    useEffect(() => {
        const load = async () => {
            setIsLoading(true);
            try {
                const list = await CollaborationService.getOpportunities();
                const found = list.find((x) => x.id === id) || null;
                setItem(found);
            } finally {
                setIsLoading(false);
            }
        };
        void load();
    }, [id]);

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
            </div>
        </div>
    );
}
