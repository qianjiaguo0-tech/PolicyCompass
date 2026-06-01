import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
    Target,
    Search,
    Building2,
    Users,
    Tag,
    Star,
    GitBranch,
} from 'lucide-react';

import { PolicyService } from '../../services/policyService';
import type { MatchPolicy, RagMatchResult } from '../../types/policy';

type FilterValue = '全部' | string;
type ScoreTheme = {
    color: string;
    barGradient: string;
    glow: string;
    edge: string;
    pillBg: string;
    pillBorder: string;
    levelLabel: string;
    ringBorder: string;
    badgeBg: string;
    badgeText: string;
};

const filterConfig = {
    policyLevel: ['全部', '国家', '省', '市', '区', '园区'],
    supportType: ['全部', '资金补贴', '资质认定', '税收优惠', '人才补贴', '设备补贴', '场景开放'],
    supportDomain: ['全部', '算力', '技术', '场景', '人才', '生态'],
    applicableTarget: ['全部', '人才', '科技企业', '转型企业', '园区', 'OPC创业者'],
    departmentCategory: ['全部', '工信部', '网信办', '数据局', '人社部', '财政部', '发改委', '科技部', '市监局', '园区/OPC社区'],
    policyStatus: ['全部', '开放申报', '即将开始', '已截止', '已失效'],
    policySource: ['全部', '政府发布', '园区发布'],
    opcRelated: ['全部', '仅OPC政策'],
    region: ['全部', '全国', '深圳', '苏州', '北京', '上海', '南京', '杭州', '其他'],
} as const;

export default function MatchingPage() {
    const navigate = useNavigate();
    const [activeTab, setActiveTab] = useState<'all' | '100' | 'opc'>('all');
    const [searchMode, setSearchMode] = useState<'keyword' | 'semantic' | 'rag'>('keyword');
    const [searchText, setSearchText] = useState('');
    const [policiesData, setPoliciesData] = useState<MatchPolicy[]>([]);
    const [ragResult, setRagResult] = useState<RagMatchResult | null>(null);
    const [ragLoading, setRagLoading] = useState(false);
    const [ragDescription, setRagDescription] = useState('');
    const [ragError, setRagError] = useState<string | null>(null);
    const ragResultRef = useRef<HTMLDivElement | null>(null);
    const [semanticRequestStatus, setSemanticRequestStatus] = useState<'idle' | 'loading' | 'success' | 'error'>('idle');
    const [semanticApiCount, setSemanticApiCount] = useState<number>(0);
    const [semanticErrorDetail, setSemanticErrorDetail] = useState<string | null>(null);
    const [showAdvancedFilters, setShowAdvancedFilters] = useState(false);
    const [showSemanticDebug, setShowSemanticDebug] = useState(false);
    const [filters, setFilters] = useState<{
        policyLevel: FilterValue;
        supportType: FilterValue;
        supportDomain: FilterValue;
        applicableTarget: FilterValue;
        departmentCategory: FilterValue;
        policyStatus: FilterValue;
        policySource: FilterValue;
        opcRelated: FilterValue;
        region: FilterValue;
    }>({
        policyLevel: '全部',
        supportType: '全部',
        supportDomain: '全部',
        applicableTarget: '全部',
        departmentCategory: '全部',
        policyStatus: '全部',
        policySource: '全部',
        opcRelated: '全部',
        region: '全部',
    });

    useEffect(() => {
        let cancelled = false;
        const load = async () => {
            try {
                if (searchMode === 'semantic' && searchText.trim()) {
                    setSemanticRequestStatus('loading');
                    setSemanticErrorDetail(null);
                    const mapPolicyStatus = (v: string): string | undefined => {
                        if (v === '开放申报') return 'active';
                        if (v === '已截止') return 'closed';
                        if (v === '已失效') return 'expired';
                        return undefined;
                    };
                    const mapPolicySource = (v: string): string | undefined => {
                        if (v === '政府发布') return 'government';
                        if (v === '园区发布') return 'park';
                        return undefined;
                    };
                    const data = await PolicyService.semanticSearchPolicies({
                        query: searchText.trim(),
                        level: filters.policyLevel === '全部' ? undefined : filters.policyLevel,
                        policy_type: filters.supportType === '全部' ? undefined : filters.supportType,
                        support_domain: filters.supportDomain === '全部' ? undefined : filters.supportDomain,
                        applicable_target: filters.applicableTarget === '全部' ? undefined : filters.applicableTarget,
                        department_category: filters.departmentCategory === '全部' ? undefined : filters.departmentCategory,
                        source_type: mapPolicySource(filters.policySource),
                        status: mapPolicyStatus(filters.policyStatus),
                        is_opc_policy: filters.opcRelated === '仅OPC政策' ? true : undefined,
                        region: filters.region === '全部' ? undefined : filters.region,
                        page: 1,
                        page_size: 100,
                    });
                    if (!cancelled) {
                        setPoliciesData(data);
                        setSemanticApiCount(data.length);
                        setSemanticRequestStatus('success');
                    }
                } else if (searchMode === 'rag') {
                    // RAG mode: don't load default list, user triggers match manually
                    setSemanticRequestStatus('idle');
                } else {
                    setSemanticRequestStatus('idle');
                    setSemanticApiCount(0);
                    setSemanticErrorDetail(null);
                    const data = await PolicyService.getMatchedPolicies((updated) => {
                        if (!cancelled) setPoliciesData(updated);
                    });
                    if (!cancelled) setPoliciesData(data);
                }
            } catch (error) {
                console.error('Failed to fetch policies:', error);
                if (!cancelled && searchMode === 'semantic') {
                    setSemanticRequestStatus('error');
                    const e = error as { response?: { status?: number; data?: { detail?: string } }; message?: string };
                    const status = e?.response?.status;
                    const detail = e?.response?.data?.detail || e?.message || 'unknown error';
                    setSemanticErrorDetail(status ? `HTTP ${status}: ${detail}` : detail);
                }
            } finally {
                // no-op
            }
        };
        void load();
        return () => {
            cancelled = true;
        };
    }, [searchMode, searchText, filters]);

    const handleToggleFavorite = async (policyId: string) => {
        const before = policiesData;
        const current = policiesData.find((p) => p.id === policyId)?.isFavorited ?? false;
        setPoliciesData((prev) => prev.map((p) => (p.id === policyId ? { ...p, isFavorited: !current } : p)));
        try {
            await PolicyService.toggleFavorite(policyId, current);
        } catch (e) {
            console.error('Failed to toggle favorite:', e);
            setPoliciesData(before);
        }
    };

    const filteredPolicies = useMemo(() => {
        const base = policiesData.filter((p) => {
            if (searchText.trim()) {
                const q = searchText.trim().toLowerCase();
                const keywordHaystack = `${p.title} ${p.agency} ${p.matchReason || ''}`.toLowerCase();
                if (searchMode === 'keyword' && !keywordHaystack.includes(q)) return false;
            }
            if (activeTab === '100' && p.matchScore !== 100) return false;
            if (activeTab === 'opc' && !p.isOpcExclusive) return false;
            if (filters.policyStatus !== '全部' && p.policyStatus !== filters.policyStatus) return false;

            if (searchMode !== 'semantic') {
                if (filters.policyLevel !== '全部' && p.policyLevel !== filters.policyLevel) return false;
                if (filters.supportType !== '全部' && p.supportType !== filters.supportType) return false;
                if (filters.supportDomain !== '全部' && p.supportDomain !== filters.supportDomain) return false;
                if (filters.applicableTarget !== '全部' && p.applicableTarget !== filters.applicableTarget) return false;
                if (filters.departmentCategory !== '全部' && p.departmentCategory !== filters.departmentCategory) return false;
                if (filters.policySource !== '全部' && p.policySource !== filters.policySource) return false;
                if (filters.region !== '全部' && p.region !== filters.region) return false;
                if (filters.opcRelated === '仅OPC政策' && !p.isOpcPolicy) return false;
            }
            return true;
        });
        if (searchMode === 'semantic') {
            return base.slice(0, 2);
        }
        return base;
    }, [policiesData, searchText, searchMode, activeTab, filters]);

    const getScoreTheme = (score: number): ScoreTheme => {
        if (score >= 85) {
            return {
                color: '#006c47',
                barGradient: 'linear-gradient(180deg, #8df7c1 0%, #00a76f 65%, #006c47 100%)',
                glow: 'rgba(0, 167, 111, 0.25)',
                edge: 'rgba(0, 113, 75, 0.3)',
                pillBg: 'rgba(141, 247, 193, 0.18)',
                pillBorder: 'rgba(0, 113, 75, 0.18)',
                levelLabel: '高匹配',
                ringBorder: 'rgba(0, 113, 75, 0.25)',
                badgeBg: 'rgba(141, 247, 193, 0.28)',
                badgeText: '#00714b',
            };
        }
        if (score >= 70) {
            return {
                color: '#003d9b',
                barGradient: 'linear-gradient(180deg, #b2c5ff 0%, #0c56d0 65%, #003d9b 100%)',
                glow: 'rgba(12, 86, 208, 0.25)',
                edge: 'rgba(0, 61, 155, 0.25)',
                pillBg: 'rgba(218, 226, 255, 0.8)',
                pillBorder: 'rgba(0, 61, 155, 0.15)',
                levelLabel: '较高匹配',
                ringBorder: 'rgba(12, 86, 208, 0.22)',
                badgeBg: 'rgba(178, 197, 255, 0.55)',
                badgeText: '#0040a2',
            };
        }
        if (score >= 50) {
            return {
                color: '#7d5200',
                barGradient: 'linear-gradient(180deg, #ffddb3 0%, #ffb950 65%, #7d5200 100%)',
                glow: 'rgba(255, 185, 80, 0.25)',
                edge: 'rgba(125, 82, 0, 0.25)',
                pillBg: 'rgba(255, 221, 179, 0.55)',
                pillBorder: 'rgba(125, 82, 0, 0.2)',
                levelLabel: '中等匹配',
                ringBorder: 'rgba(125, 82, 0, 0.2)',
                badgeBg: 'rgba(255, 221, 179, 0.8)',
                badgeText: '#624000',
            };
        }
        return {
            color: '#ba1a1a',
            barGradient: 'linear-gradient(180deg, #ffdad6 0%, #ff5449 65%, #ba1a1a 100%)',
            glow: 'rgba(255, 84, 73, 0.2)',
            edge: 'rgba(186, 26, 26, 0.2)',
            pillBg: 'rgba(255, 218, 214, 0.7)',
            pillBorder: 'rgba(186, 26, 26, 0.2)',
            levelLabel: '低匹配',
            ringBorder: 'rgba(186, 26, 26, 0.2)',
            badgeBg: 'rgba(255, 218, 214, 0.9)',
            badgeText: '#93000a',
        };
    };

    const activeAdvancedCount = useMemo(() => {
        let count = 0;
        if (filters.policyLevel !== '全部') count++;
        if (filters.departmentCategory !== '全部') count++;
        if (filters.policySource !== '全部') count++;
        if (filters.opcRelated !== '全部') count++;
        return count;
    }, [filters]);

    return (
        <div className="w-full max-w-[1400px] mx-auto space-y-6 animate-fade-in pb-16 px-4 md:px-8">
            <div className="space-y-2">
                <div className="flex items-center justify-between">
                    <div>
                        <h1 className="text-2xl md:text-3xl font-bold text-slate-800 flex items-center gap-3">
                            政策广场
                            <Target className="w-6 h-6 text-blue-500" />
                        </h1>
                        <p className="text-slate-500 text-sm mt-1">
                            支持关键词搜索、语义搜索，以及按 PRD 2.4.1 维度进行分类筛选。
                        </p>
                    </div>
                </div>
            </div>

            <div className="bg-white rounded-xl border border-slate-200 shadow-sm p-4 flex flex-col md:flex-row md:items-center gap-3">
                <div className="flex-1 flex items-center gap-2 px-3 py-2 rounded-lg border border-slate-200 bg-slate-50">
                    <Search className="w-4 h-4 text-slate-400" />
                    <input
                        value={searchText}
                        onChange={(e) => setSearchText(e.target.value)}
                        placeholder={searchMode === 'semantic' ? '语义搜索：描述你的政策需求' : '关键词搜索：输入政策名称、部门、标签'}
                        className="w-full bg-transparent text-sm text-slate-700 placeholder:text-slate-400 outline-none"
                    />
                </div>
                <div className="inline-flex rounded-lg border border-slate-200 overflow-hidden">
                    <button
                        onClick={() => setSearchMode('keyword')}
                        className={`px-3 py-2 text-xs font-semibold transition-colors ${searchMode === 'keyword' ? 'bg-blue-600 text-white' : 'bg-white text-slate-600 hover:bg-slate-50'}`}
                    >
                        关键词搜索
                    </button>
                    <button
                        onClick={() => setSearchMode('semantic')}
                        className={`px-3 py-2 text-xs font-semibold transition-colors ${searchMode === 'semantic' ? 'bg-blue-600 text-white' : 'bg-white text-slate-600 hover:bg-slate-50'}`}
                    >
                        语义搜索
                    </button>
                    <button
                        onClick={() => setSearchMode('rag')}
                        className={`px-3 py-2 text-xs font-semibold transition-colors ${searchMode === 'rag' ? 'bg-indigo-600 text-white' : 'bg-white text-slate-600 hover:bg-slate-50'}`}
                    >
                        智能匹配
                    </button>
                </div>
            </div>

            {/* RAG description box */}
            {searchMode === 'rag' && (
                <div className="bg-gradient-to-r from-indigo-50 to-purple-50 border border-indigo-200 rounded-xl p-5 space-y-4">
                    <div className="flex items-center gap-2">
                        <Target className="w-5 h-5 text-indigo-600" />
                        <span className="font-bold text-indigo-900">AI 智能政策匹配</span>
                        <span className="text-xs text-indigo-500">描述你的企业情况，AI 自动匹配最合适的政策</span>
                    </div>
                    <textarea
                        value={ragDescription}
                        onChange={(e) => setRagDescription(e.target.value)}
                        placeholder="例如：我们是一家深圳的科技企业，主做智能网联汽车L3自动驾驶，去年营收5000万，有20人研发团队，已经拿到高新技术企业认定，想找资金补贴类政策..."
                        className="w-full h-28 p-4 rounded-xl border border-indigo-200 bg-white text-sm text-slate-700 placeholder:text-slate-400 outline-none focus:ring-2 focus:ring-indigo-300 resize-none"
                    />
                    <button
                        onClick={async () => {
                            if (!ragDescription.trim() || ragLoading) return;
                            setRagLoading(true);
                            setRagResult(null);
                            setRagError(null);
                            try {
                                const result = await PolicyService.ragMatchPolicies(ragDescription.trim(), 5);
                                setRagResult(result);
                                setTimeout(() => {
                                    ragResultRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
                                }, 100);
                            } catch (e: any) {
                                const msg = e?.response?.data?.detail || e?.message || '未知错误';
                                console.error('RAG match failed:', e);
                                setRagError(msg);
                            } finally {
                                setRagLoading(false);
                            }
                        }}
                        disabled={!ragDescription.trim() || ragLoading}
                        className="flex items-center gap-2 px-5 py-2.5 rounded-xl text-sm font-bold text-white bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
                    >
                        <Search className="w-4 h-4" />
                        {ragLoading ? 'AI 正在分析政策库...' : '开始智能匹配'}
                    </button>
                    {ragError && (
                        <div className="bg-red-50 border border-red-200 rounded-lg p-3 text-sm text-red-700">{ragError}</div>
                    )}

                    {/* RAG results */}
                    {ragResult && (
                        <div ref={ragResultRef} className="space-y-4 mt-4">
                            <div className="bg-white border border-indigo-100 rounded-xl p-4">
                                <p className="text-sm text-slate-700">{ragResult.summary}</p>
                            </div>
                            {ragResult.policies.map((item, idx) => (
                                <div
                                    key={item.policyId}
                                    className="bg-white rounded-xl border border-indigo-100 p-5 hover:shadow-md transition-shadow cursor-pointer"
                                    onClick={() => navigate(`/policy/${item.policyId}`)}
                                >
                                    <div className="flex items-start justify-between gap-4 mb-3">
                                        <div className="flex-1">
                                            <div className="flex items-center gap-2 mb-1">
                                                <span className="text-[10px] font-bold px-2 py-0.5 rounded bg-indigo-100 text-indigo-700">
                                                    #{idx + 1} 推荐
                                                </span>
                                                <span className="text-xs text-slate-400">{item.agency}</span>
                                            </div>
                                            <h3 className="text-base font-bold text-slate-800">{item.title}</h3>
                                            <div className="flex items-center gap-3 mt-1.5 text-xs text-slate-500">
                                                <span>{item.policyType}</span>
                                                <span>·</span>
                                                <span>{item.region}</span>
                                            </div>
                                        </div>
                                        <div className="shrink-0 text-center">
                                            <div className="text-2xl font-black text-indigo-600">{Math.round(item.matchScore)}</div>
                                            <div className="text-[10px] text-slate-400">匹配分</div>
                                        </div>
                                    </div>

                                    <p className="text-sm text-slate-600 mb-3">{item.matchReason}</p>

                                    {item.keyEvidence.length > 0 && (
                                        <div className="mb-2">
                                            <span className="text-[10px] text-slate-400 font-medium">关键证据</span>
                                            <div className="flex flex-wrap gap-1.5 mt-1">
                                                {item.keyEvidence.map((e, i) => (
                                                    <span key={i} className="text-[11px] bg-green-50 text-green-700 px-2 py-0.5 rounded-full">{e}</span>
                                                ))}
                                            </div>
                                        </div>
                                    )}

                                    {item.gaps.length > 0 && (
                                        <div className="mb-2">
                                            <span className="text-[10px] text-slate-400 font-medium">待补齐</span>
                                            <div className="flex flex-wrap gap-1.5 mt-1">
                                                {item.gaps.map((g, i) => (
                                                    <span key={i} className="text-[11px] bg-red-50 text-red-600 px-2 py-0.5 rounded-full">{g}</span>
                                                ))}
                                            </div>
                                        </div>
                                    )}

                                    <div className="flex items-center gap-2 mt-3 pt-3 border-t border-slate-100">
                                        <span className="text-[10px] text-slate-400">预计金额：</span>
                                        <span className="text-xs font-bold text-slate-700">{item.estimatedAmount}</span>
                                        {item.suggestedActions.length > 0 && (
                                            <span className="text-[11px] text-indigo-600 ml-auto">
                                                建议：{item.suggestedActions[0]}
                                            </span>
                                        )}
                                    </div>
                                </div>
                            ))}
                        </div>
                    )}
                </div>
            )}

            <div className="bg-indigo-50/60 border border-indigo-100 rounded-xl px-4 py-2.5 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
                <button onClick={() => navigate('/policies/graph')} className="flex items-center gap-1 text-indigo-600 hover:text-indigo-800 font-semibold">
                    <GitBranch className="w-3.5 h-3.5" /> 知识图谱
                </button>
                <span className="text-slate-400">|</span>
                <span className="font-semibold text-slate-600">共 <span className="text-slate-900">{filteredPolicies.length}</span> 条</span>
                <span className="text-slate-400">|</span>
                <span className="font-semibold text-slate-600">收藏 <span className="text-emerald-700">{policiesData.filter((p) => p.isFavorited).length}</span> 条</span>
                {searchMode === 'semantic' && (
                    <>
                        <span className="text-slate-400">|</span>
                        <span className={`inline-flex items-center gap-1.5 font-semibold ${semanticRequestStatus === 'error' ? 'text-red-600' : semanticRequestStatus === 'loading' ? 'text-blue-600' : 'text-slate-600'}`}>
                            <span className={`w-1.5 h-1.5 rounded-full ${semanticRequestStatus === 'error' ? 'bg-red-500' : semanticRequestStatus === 'loading' ? 'bg-blue-500 animate-pulse' : 'bg-slate-400'}`}></span>
                            {semanticRequestStatus === 'loading' ? '语义检索中' : semanticRequestStatus === 'error' ? '语义检索异常' : '语义检索就绪'}
                        </span>
                        {searchText.trim() && (
                            <button
                                onClick={() => setShowSemanticDebug((v) => !v)}
                                className="ml-auto text-[11px] px-2.5 py-1 rounded-full border border-indigo-200 text-indigo-700 hover:bg-indigo-100 transition-colors"
                            >
                                {showSemanticDebug ? '收起调试' : '调试信息'}
                            </button>
                        )}
                    </>
                )}
            </div>
            {searchMode === 'semantic' && searchText.trim() && showSemanticDebug && (
                <div className="bg-white border border-indigo-100 rounded-lg px-3 py-2 text-xs text-slate-600">
                    请求状态 {semanticRequestStatus}；API返回 {semanticApiCount} 条；页面展示 {filteredPolicies.length} 条
                    {semanticErrorDetail ? `；错误：${semanticErrorDetail}` : ''}
                </div>
            )}

            <div className="rounded-[1.75rem] border border-indigo-100/80 bg-gradient-to-br from-white via-indigo-50/30 to-blue-50/25 shadow-[0_10px_24px_rgba(37,99,235,0.08)] p-4 lg:p-6">
                <div className="flex flex-col lg:flex-row gap-6 lg:gap-0">
                <aside className="w-full lg:w-72 shrink-0 lg:pr-6 lg:border-r lg:border-indigo-100/90">
                    <div className="lg:sticky lg:top-24 space-y-6">
                        <div className="p-2">
                            <div className="flex items-center justify-between mb-4">
                                <h3 className="text-sm font-black tracking-tight text-slate-800">筛选条件</h3>
                                <button
                                    onClick={() =>
                                        setFilters({
                                            policyLevel: '全部',
                                            supportType: '全部',
                                            supportDomain: '全部',
                                            applicableTarget: '全部',
                                            departmentCategory: '全部',
                                            policyStatus: '全部',
                                            policySource: '全部',
                                            opcRelated: '全部',
                                            region: '全部',
                                        })
                                    }
                                    className="text-[11px] px-2.5 py-1 rounded-full border border-slate-200 text-slate-500 hover:bg-slate-50 transition-colors"
                                >
                                    清空
                                </button>
                            </div>

                            <div className="space-y-6">
                                <div>
                                    <p className="text-xs font-extrabold text-slate-700 mb-3 tracking-wide">政策层级</p>
                                    <div className="space-y-2">
                                        {filterConfig.policyLevel.map((opt) => (
                                            <label key={opt} className="flex items-center gap-2 cursor-pointer group">
                                                <input
                                                    type="checkbox"
                                                    checked={filters.policyLevel === opt}
                                                    onChange={() => setFilters((f) => ({ ...f, policyLevel: opt }))}
                                                    className="rounded border-slate-300 text-blue-700 focus:ring-blue-200"
                                                />
                                                <span className="text-sm text-slate-600 group-hover:text-blue-700 transition-colors">{opt}</span>
                                            </label>
                                        ))}
                                    </div>
                                </div>

                                <div>
                                    <p className="text-xs font-extrabold text-slate-700 mb-3 tracking-wide">扶持类型</p>
                                    <div className="flex flex-wrap gap-2">
                                        {filterConfig.supportType.map((opt) => (
                                            <button
                                                key={opt}
                                                onClick={() => setFilters((f) => ({ ...f, supportType: opt }))}
                                                className={`px-3 py-1.5 rounded-full text-xs font-bold transition-colors ${
                                                    filters.supportType === opt
                                                        ? 'bg-blue-700 text-white'
                                                        : 'bg-indigo-50 text-slate-600 hover:bg-indigo-100'
                                                }`}
                                            >
                                                {opt}
                                            </button>
                                        ))}
                                    </div>
                                </div>

                                <div>
                                    <p className="text-xs font-extrabold text-slate-700 mb-3 tracking-wide">所属领域</p>
                                    <select
                                        value={filters.supportDomain}
                                        onChange={(e) => setFilters((f) => ({ ...f, supportDomain: e.target.value }))}
                                        className="w-full rounded-xl border border-indigo-100 bg-indigo-50/60 px-3 py-2.5 text-sm text-slate-700 focus:border-blue-300 focus:ring-0"
                                    >
                                        {filterConfig.supportDomain.map((opt) => (
                                            <option key={opt} value={opt}>
                                                {opt}
                                            </option>
                                        ))}
                                    </select>
                                </div>
                            </div>

                            <button
                                onClick={() => setShowAdvancedFilters((v) => !v)}
                                className={`mt-5 w-full text-xs px-3 py-2 rounded-xl border transition-colors ${
                                    showAdvancedFilters
                                        ? 'bg-slate-800 text-white border-slate-800'
                                        : 'bg-white text-slate-600 border-slate-200 hover:bg-slate-50'
                                }`}
                            >
                                {showAdvancedFilters ? '收起进阶筛选' : '展开进阶筛选'}
                                {activeAdvancedCount > 0 ? ` (${activeAdvancedCount})` : ''}
                            </button>

                            {showAdvancedFilters && (
                                <div className="space-y-5 pt-5 mt-5 border-t border-slate-100">
                                    <FilterRow label="适用对象" options={filterConfig.applicableTarget} value={filters.applicableTarget} onChange={(v) => setFilters((f) => ({ ...f, applicableTarget: v }))} />
                                    <FilterRow label="政策状态" options={filterConfig.policyStatus} value={filters.policyStatus} onChange={(v) => setFilters((f) => ({ ...f, policyStatus: v }))} />
                                    <FilterRow label="地区" options={filterConfig.region} value={filters.region} onChange={(v) => setFilters((f) => ({ ...f, region: v }))} />
                                    <FilterRow label="部门归口" options={filterConfig.departmentCategory} value={filters.departmentCategory} onChange={(v) => setFilters((f) => ({ ...f, departmentCategory: v }))} />
                                    <FilterRow label="政策来源" options={filterConfig.policySource} value={filters.policySource} onChange={(v) => setFilters((f) => ({ ...f, policySource: v }))} />
                                    <FilterRow label="OPC相关" options={filterConfig.opcRelated} value={filters.opcRelated} onChange={(v) => setFilters((f) => ({ ...f, opcRelated: v }))} />
                                </div>
                            )}
                        </div>
                    </div>
                </aside>

                <div className="flex-1 space-y-4 lg:pl-6">
                    <div className="flex items-center gap-3">
                        <button
                            onClick={() => setActiveTab('all')}
                            className={`px-4 py-2 rounded-full text-sm font-semibold transition-all duration-200 ${activeTab === 'all' ? 'shadow-sm' : 'bg-white text-slate-600 hover:bg-slate-50 border border-slate-200'}`}
                            style={activeTab === 'all' ? { backgroundColor: '#2563eb', color: '#ffffff' } : {}}
                        >
                            全部
                        </button>
                        <button
                            onClick={() => setActiveTab('100')}
                            className={`px-4 py-2 rounded-full text-sm font-semibold transition-all duration-200 ${activeTab === '100' ? 'text-white bg-emerald-600 shadow-sm' : 'bg-white text-slate-600 hover:bg-slate-50 border border-slate-200'}`}
                        >
                            100% 极度吻合
                        </button>
                        <button
                            onClick={() => setActiveTab('opc')}
                            className={`px-4 py-2 rounded-full text-sm font-semibold transition-all duration-200 flex items-center gap-2 ${activeTab === 'opc' ? 'text-white bg-slate-700 shadow-sm' : 'bg-white text-slate-600 hover:bg-slate-50 border border-slate-200'}`}
                        >
                            <Building2 className="w-4 h-4" />
                            OPC 专属
                        </button>
                    </div>

                    <div className="space-y-5">
                {filteredPolicies.map((policy) => {
                    const scoreTheme = getScoreTheme(policy.matchScore);
                    return (
                    <div
                        key={policy.id}
                        className="bg-gradient-to-br from-[#f1f3ff] via-[#faf9ff] to-[#e9edff] rounded-[1.5rem] border border-[#d8e2ff] shadow-[0_3px_12px_rgba(12,86,208,0.10)] hover:shadow-[0_14px_26px_rgba(12,86,208,0.15)] transition-all duration-300 overflow-hidden"
                    >
                        <div className="flex flex-col md:flex-row">
                            <div
                                className="relative h-1.5 md:h-auto md:w-2.5 shrink-0 rounded-t-[1.5rem] md:rounded-l-[1.5rem] md:rounded-tr-none overflow-hidden"
                                style={{
                                    background: scoreTheme.barGradient,
                                    boxShadow: `inset -1px 0 0 ${scoreTheme.edge}, 0 0 16px ${scoreTheme.glow}`,
                                }}
                            >
                                <div className="absolute top-0 left-0 right-0 h-8 bg-white/40 blur-[1px]" />
                            </div>
                            <div className="flex-1 p-6">
                                <div className="flex items-start justify-between gap-4 mb-4">
                                    <div className="flex-1">
                                        <div className="flex items-center gap-2 mb-2 flex-wrap">
                                            {policy.policyStatus && (
                                                <span className="text-[10px] font-black uppercase tracking-wider px-2.5 py-1 rounded-md" style={{ backgroundColor: scoreTheme.badgeBg, color: scoreTheme.badgeText }}>
                                                    {policy.policyStatus}
                                                </span>
                                            )}
                                            <span className="text-xs font-medium text-slate-500">
                                                发文：{policy.agency}
                                            </span>
                                        </div>
                                        <h3 className="text-xl font-bold tracking-tight text-slate-900 leading-snug">{policy.title}</h3>
                                    </div>
                                </div>

                                <p className="text-sm text-slate-600 leading-relaxed mb-5">
                                    {policy.matchReason || `该政策预计可获得 ${policy.amount}，适用于${policy.applicableTarget || '科技企业'}，建议优先评估申报窗口与材料完整度。`}
                                </p>

                                <div className="flex flex-wrap items-center gap-6">
                                    <div className="flex items-center gap-2">
                                        <div
                                            className="w-10 h-10 rounded-full border-2 flex items-center justify-center"
                                            style={{ borderColor: scoreTheme.ringBorder }}
                                        >
                                            <span className="text-xs font-black" style={{ color: scoreTheme.color }}>
                                                {policy.matchScore}%
                                            </span>
                                        </div>
                                        <span className="text-xs font-bold text-slate-600">精准匹配度</span>
                                    </div>
                                    <div className="flex flex-wrap gap-2">
                                        {policy.tags.slice(0, 3).map((tag) => (
                                            <span key={tag} className="px-3 py-1 bg-white/70 text-blue-700 text-[11px] font-bold rounded-full border border-blue-100">
                                                {tag}
                                            </span>
                                        ))}
                                    </div>
                                    <div className="flex items-center gap-1.5 text-xs text-slate-500">
                                        <Tag className="w-3.5 h-3.5 opacity-60" />
                                        <span>{policy.amount}</span>
                                    </div>
                                    <div className="flex items-center gap-1.5 text-xs text-slate-500">
                                        <Users className="w-3.5 h-3.5 opacity-60" />
                                        <span>{policy.applicableTarget || '科技企业'}</span>
                                    </div>
                                </div>
                            </div>

                            <div className="shrink-0 md:w-44 border-t md:border-t-0 md:border-l border-indigo-100 bg-white/45 flex md:flex-col items-center justify-center p-4 gap-3">
                                <button
                                    onClick={() => { void handleToggleFavorite(policy.id); }}
                                    className={`w-11 h-11 flex items-center justify-center rounded-full border transition-colors duration-200 ${
                                        policy.isFavorited
                                            ? 'bg-amber-50 border-amber-200 text-amber-700'
                                            : 'bg-white border-slate-200 text-slate-600 hover:bg-slate-50'
                                    }`}
                                >
                                    <Star className={`w-4 h-4 ${policy.isFavorited ? 'fill-amber-500 text-amber-500' : ''}`} />
                                </button>
                                <button
                                    onClick={() => navigate(`/policy/${policy.id}`)}
                                    className="px-6 py-2.5 bg-blue-700 text-white rounded-full font-bold text-sm shadow-sm hover:bg-blue-800 transition-colors"
                                >
                                    查看详情
                                </button>
                            </div>
                        </div>
                    </div>
                );
                })}
                {filteredPolicies.length === 0 && (
                    <div className="bg-white rounded-xl border border-slate-200 p-12 text-center text-slate-500 text-sm">
                        暂无符合筛选条件的政策
                    </div>
                )}
            </div>
                </div>
                </div>
            </div>
        </div>
    );
}

function FilterRow({
    label,
    options,
    value,
    onChange,
}: {
    label: string;
    options: readonly string[];
    value: string;
    onChange: (v: string) => void;
}) {
    return (
        <div className="space-y-2">
            <p className="text-xs font-extrabold text-slate-700 tracking-wide">{label}</p>
            <div className="flex flex-wrap gap-2">
                {options.map((opt) => (
                    <button
                        key={opt}
                        onClick={() => onChange(opt)}
                        className={`text-xs px-3 py-1.5 rounded-full border transition-colors ${
                            value === opt
                                ? 'bg-blue-700 border-blue-700 text-white'
                                : 'bg-indigo-50/80 border-indigo-100 text-slate-600 hover:bg-indigo-100'
                        }`}
                    >
                        {opt}
                    </button>
                ))}
            </div>
        </div>
    );
}
