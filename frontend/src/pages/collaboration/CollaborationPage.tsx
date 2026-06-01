import { useCallback, useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import {
    AlertCircle,
    Building2,
    CheckCircle2,
    MessageSquare,
    Network,
    RefreshCw,
    TrendingUp,
    XCircle,
} from 'lucide-react';

import { CollaborationService } from '../../services/collaborationService';
import type { CollaborationTab, CollabOpportunity, CollabStatus } from '../../types/collaboration';

const statusColorMap: Record<CollabStatus, { color: string; bg: string; border: string }> = {
    suggested: { color: '#2563eb', bg: '#eff6ff', border: '#bfdbfe' },
    invited: { color: '#b45309', bg: '#fffbeb', border: '#fde68a' },
    received: { color: '#7c3aed', bg: '#f5f3ff', border: '#ddd6fe' },
    connected: { color: '#047857', bg: '#ecfdf5', border: '#a7f3d0' },
    rejected: { color: '#b91c1c', bg: '#fef2f2', border: '#fecaca' },
    pending_response: { color: '#b45309', bg: '#fffbeb', border: '#fde68a' },
    needs_info: { color: '#475569', bg: '#f8fafc', border: '#e2e8f0' },
};

const tabs: { key: CollaborationTab; label: string }[] = [
    { key: 'opportunities', label: '协同申报机会' },
    { key: 'needs', label: '收到的邀请' },
    { key: 'records', label: '协同记录' },
];

export default function CollaborationPage() {
    const navigate = useNavigate();
    const [activeTab, setActiveTab] = useState<CollaborationTab>('opportunities');
    const [opportunitiesData, setOpportunitiesData] = useState<CollabOpportunity[]>([]);
    const [needsData, setNeedsData] = useState<CollabOpportunity[]>([]);
    const [recordsData, setRecordsData] = useState<CollabOpportunity[]>([]);
    const [isLoading, setIsLoading] = useState(true);
    const [actionId, setActionId] = useState<string | null>(null);
    const [refreshing, setRefreshing] = useState(false);
    const [notice, setNotice] = useState<string | null>(null);

    const loadData = useCallback(async () => {
        const [opps, needs, records] = await Promise.all([
            CollaborationService.getOpportunities(),
            CollaborationService.getNeeds(),
            CollaborationService.getRecords(),
        ]);
        setOpportunitiesData(opps);
        setNeedsData(needs);
        setRecordsData(records);
    }, []);

    useEffect(() => {
        const run = async () => {
            setIsLoading(true);
            try {
                await loadData();
            } catch (error) {
                console.error('Failed to fetch collaboration opportunities', error);
            } finally {
                setIsLoading(false);
            }
        };
        void run();
    }, [loadData]);

    const handleRefresh = async () => {
        setRefreshing(true);
        setNotice(null);
        try {
            const result = await CollaborationService.refreshOpportunities();
            await loadData();
            if (result.created > 0) {
                setNotice(`已扫描 ${result.scanned} 条匹配结果，新增 ${result.created} 条协同机会。`);
            } else if (result.scanned > 0) {
                setNotice(`已扫描 ${result.scanned} 条匹配结果，暂未新增机会。可能是已生成过，或当前库里缺少可推荐的合作方。`);
            } else {
                setNotice('还没有可扫描的政策匹配结果。请先进入政策广场运行一次政策匹配。');
            }
        } catch (error) {
            console.error('Failed to refresh collaboration opportunities', error);
            setNotice('刷新失败，请先确认已完成政策匹配和画像填写。');
        } finally {
            setRefreshing(false);
        }
    };

    const handleConnect = async (id: string) => {
        setActionId(id);
        try {
            await CollaborationService.sendConnectRequest(id);
            await loadData();
            setNotice('协同邀请已发出，对方会在消息中心收到提醒。');
        } catch (error) {
            console.error('Failed to send collaboration invite', error);
            setNotice('邀请发送失败，请稍后重试。');
        } finally {
            setActionId(null);
        }
    };

    const handleAccept = async (id: string) => {
        setActionId(id);
        try {
            const result = await CollaborationService.acceptRequest(id);
            await loadData();
            setNotice(result.application_id ? '已接受邀请，并生成协同申报记录。' : '已接受邀请。');
        } catch (error) {
            console.error('Failed to accept collaboration invite', error);
            setNotice('接受失败，请稍后重试。');
        } finally {
            setActionId(null);
        }
    };

    const handleReject = async (id: string) => {
        setActionId(id);
        try {
            await CollaborationService.rejectRequest(id);
            await loadData();
            setNotice('已拒绝该协同邀请。');
        } catch (error) {
            console.error('Failed to reject collaboration invite', error);
            setNotice('拒绝失败，请稍后重试。');
        } finally {
            setActionId(null);
        }
    };

    const countByTab: Record<CollaborationTab, number> = {
        opportunities: opportunitiesData.length,
        needs: needsData.length,
        records: recordsData.length,
    };

    if (isLoading) {
        return (
            <div className="w-full max-w-[1200px] mx-auto space-y-6 animate-pulse p-8">
                <div className="h-10 w-48 bg-slate-100 rounded-lg" />
                <div className="h-12 bg-slate-100 rounded-xl" />
                {[1, 2, 3].map((item) => (
                    <div key={item} className="h-44 bg-slate-100 rounded-xl" />
                ))}
            </div>
        );
    }

    const activeRows =
        activeTab === 'opportunities' ? opportunitiesData : activeTab === 'needs' ? needsData : recordsData;

    return (
        <div className="w-full max-w-[1200px] mx-auto space-y-6 animate-fade-in pb-16 px-4 md:px-8">
            <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
                <div className="flex items-center gap-3">
                    <Network className="w-7 h-7 text-blue-600" />
                    <div>
                        <h1 className="text-2xl font-bold text-slate-800">产业协同</h1>
                        <p className="text-sm text-slate-500 mt-1">从政策匹配结果识别合作方，发起联合申报邀请。</p>
                    </div>
                </div>
                <button
                    onClick={() => { void handleRefresh(); }}
                    disabled={refreshing}
                    className="inline-flex items-center justify-center gap-2 px-4 py-2.5 text-sm font-bold text-white bg-blue-600 hover:bg-blue-700 rounded-lg shadow-sm shadow-blue-600/20 disabled:opacity-60"
                >
                    <RefreshCw className={`w-4 h-4 ${refreshing ? 'animate-spin' : ''}`} />
                    {refreshing ? '生成中...' : '刷新协同机会'}
                </button>
            </div>

            {notice && (
                <div className="rounded-lg border border-blue-100 bg-blue-50 px-4 py-3 text-sm font-semibold text-blue-700">
                    {notice}
                </div>
            )}

            <div className="flex items-center gap-6 border-b border-slate-200">
                {tabs.map((tab) => (
                    <button
                        key={tab.key}
                        onClick={() => setActiveTab(tab.key)}
                        className={`pb-3 text-[15px] font-bold transition-all duration-200 border-b-[3px] flex items-center gap-2 ${
                            activeTab === tab.key
                                ? 'border-blue-600 text-blue-600'
                                : 'border-transparent text-slate-500 hover:text-slate-800'
                        }`}
                    >
                        {tab.label}
                        <span
                            className={`text-[11px] px-1.5 py-0.5 rounded-full ${
                                activeTab === tab.key ? 'bg-blue-100 text-blue-600' : 'bg-slate-100 text-slate-500'
                            }`}
                        >
                            {countByTab[tab.key]}
                        </span>
                    </button>
                ))}
            </div>

            {activeRows.length === 0 && (
                <div className="bg-white rounded-xl border border-slate-200 p-12 text-center text-slate-500">
                    {activeTab === 'opportunities'
                        ? '暂无协同机会。先运行政策匹配，再点击刷新协同机会。'
                        : activeTab === 'needs'
                          ? '暂无收到的协同邀请。'
                          : '暂无已建立的协同记录。'}
                </div>
            )}

            <div className="space-y-4">
                {activeRows.map((item) => (
                    <OpportunityCard
                        key={item.id}
                        item={item}
                        tab={activeTab}
                        busy={actionId === item.id}
                        onDetail={() => navigate(`/collaboration/${item.id}`)}
                        onConnect={() => { void handleConnect(item.id); }}
                        onAccept={() => { void handleAccept(item.id); }}
                        onReject={() => { void handleReject(item.id); }}
                    />
                ))}
            </div>
        </div>
    );
}

function OpportunityCard({
    item,
    tab,
    busy,
    onDetail,
    onConnect,
    onAccept,
    onReject,
}: {
    item: CollabOpportunity;
    tab: CollaborationTab;
    busy: boolean;
    onDetail: () => void;
    onConnect: () => void;
    onAccept: () => void;
    onReject: () => void;
}) {
    const status = statusColorMap[item.status] || statusColorMap.suggested;
    const canInvite = item.status === 'suggested' || item.status === 'pending_response' || item.status === 'needs_info';
    const canRespond = item.status === 'received';

    return (
        <div className="bg-white rounded-xl border border-slate-200 shadow-sm hover:shadow-md transition-shadow p-6 flex flex-col gap-4">
            <div className="flex items-start justify-between gap-4">
                <div className="flex flex-wrap items-center gap-2">
                    <span
                        className={`px-2 py-0.5 text-xs font-bold rounded shadow-sm ${
                            item.level === 'strong' ? 'bg-red-500 text-white' : 'bg-blue-50 text-blue-600'
                        }`}
                    >
                        {item.level === 'strong' ? '强推荐' : '常规推荐'}
                    </span>
                    <span className="px-2 py-0.5 bg-blue-50 text-blue-600 border border-blue-100 text-xs font-bold rounded">
                        {item.type}
                    </span>
                    <h2 className="text-lg font-bold text-slate-800">{item.policyTitle}</h2>
                </div>
                <div
                    className="px-2.5 py-1 text-xs font-bold rounded-lg whitespace-nowrap border"
                    style={{ backgroundColor: status.bg, color: status.color, borderColor: status.border }}
                >
                    {item.statusLabel}
                </div>
            </div>

            <div className="flex items-center gap-2 text-sm text-slate-600 bg-slate-50 w-fit px-3 py-1.5 rounded-lg border border-slate-100">
                <Building2 className="w-4 h-4 text-slate-400" />
                <span className="font-semibold text-slate-700">{tab === 'needs' ? '邀请方：' : '合作方：'}</span>
                <span>{item.partnerName}</span>
                {item.partnerInfo && (
                    <>
                        <span className="text-slate-400 mx-1">|</span>
                        <span className="text-slate-500">{item.partnerInfo}</span>
                    </>
                )}
            </div>

            <div className="space-y-3">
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

            <div className="pt-4 mt-1 border-t border-slate-100 flex flex-wrap items-center justify-end gap-3">
                <button
                    onClick={onDetail}
                    className="px-4 py-2 text-sm font-bold text-slate-600 bg-white border border-slate-200 hover:bg-slate-50 rounded-lg transition-colors"
                >
                    查看详情
                </button>

                {canInvite && (
                    <button
                        onClick={onConnect}
                        disabled={busy}
                        className="px-4 py-2 text-sm font-bold text-white bg-blue-600 hover:bg-blue-700 rounded-lg shadow-sm shadow-blue-600/20 transition-all flex items-center gap-1.5 disabled:opacity-70"
                    >
                        <MessageSquare className="w-4 h-4" />
                        {busy ? '提交中...' : '发起协同邀请'}
                    </button>
                )}

                {item.status === 'invited' && (
                    <span className="px-4 py-2 text-sm font-bold text-amber-700 bg-amber-50 border border-amber-100 rounded-lg">
                        等待对方回应
                    </span>
                )}

                {canRespond && (
                    <>
                        <button
                            onClick={onReject}
                            disabled={busy}
                            className="px-4 py-2 text-sm font-bold text-slate-600 bg-white border border-slate-200 hover:bg-slate-50 rounded-lg transition-colors flex items-center gap-1.5 disabled:opacity-70"
                        >
                            <XCircle className="w-4 h-4" />
                            拒绝
                        </button>
                        <button
                            onClick={onAccept}
                            disabled={busy}
                            className="px-4 py-2 text-sm font-bold text-white bg-emerald-600 hover:bg-emerald-700 rounded-lg shadow-sm shadow-emerald-600/20 transition-all flex items-center gap-1.5 disabled:opacity-70"
                        >
                            <CheckCircle2 className="w-4 h-4" />
                            {busy ? '处理中...' : '接受并生成申报'}
                        </button>
                    </>
                )}
            </div>
        </div>
    );
}

function InfoRow({
    label,
    children,
}: {
    label: ReactNode;
    children: ReactNode;
}) {
    return (
        <div className="grid grid-cols-[88px_1fr] gap-2 items-start">
            <span className="text-sm text-slate-500 font-medium pt-0.5">{label}</span>
            <p className="text-sm text-slate-700 leading-relaxed">{children}</p>
        </div>
    );
}
