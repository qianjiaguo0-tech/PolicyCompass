import { useCallback, useEffect, useMemo, useState } from 'react';
import type { MouseEvent as ReactMouseEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import {
    ArrowRight,
    CircleDot,
    GitBranch,
    Layers3,
    Network,
    Search,
    X,
} from 'lucide-react';
import {
    Background,
    Controls,
    Handle,
    MarkerType,
    MiniMap,
    Position,
    ReactFlow,
    useEdgesState,
    useNodesState,
} from '@xyflow/react';
import type {
    Edge as FlowEdge,
    Node as FlowNode,
    NodeProps,
    NodeTypes,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';

import { apiClient } from '../../services/apiClient';
import { KnowledgeGraphService } from '../../services/knowledgeGraphService';
import type { GraphEdge, GraphNode } from '../../services/knowledgeGraphService';

type GraphMode = 'focus' | 'global';
type RelationFilter = 'all' | 'prerequisite' | 'complement' | 'upgrade' | 'entity' | 'other';
type NodeRole = 'focus' | 'neighbor' | 'entity' | 'global';
type HandleSide = 'top' | 'right' | 'bottom' | 'left';

type PolicyNodeData = Record<string, unknown> & {
    graphNode: GraphNode;
    role: NodeRole;
    relationType?: string;
    relationLabel?: string;
    relationDirection?: 'in' | 'out';
    degree: number;
};

type PolicyFlowNode = FlowNode<PolicyNodeData, 'policyNode'>;
type PolicyFlowEdge = FlowEdge<Record<string, unknown>, 'smoothstep'>;

const NODE_TYPE_META: Record<string, { label: string; color: string; bg: string; border: string }> = {
    policy: { label: '政策', color: '#2563eb', bg: '#eff6ff', border: '#93c5fd' },
    qualification: { label: '资质', color: '#059669', bg: '#ecfdf5', border: '#86efac' },
    support_item: { label: '资助', color: '#d97706', bg: '#fffbeb', border: '#fcd34d' },
    condition: { label: '条件', color: '#dc2626', bg: '#fef2f2', border: '#fca5a5' },
    material: { label: '材料', color: '#0284c7', bg: '#f0f9ff', border: '#7dd3fc' },
    agency: { label: '机构', color: '#7c3aed', bg: '#f5f3ff', border: '#c4b5fd' },
    industry: { label: '行业', color: '#0891b2', bg: '#ecfeff', border: '#67e8f9' },
    region: { label: '区域', color: '#65a30d', bg: '#f7fee7', border: '#bef264' },
    enterprise_type: { label: '企业类型', color: '#ea580c', bg: '#fff7ed', border: '#fdba74' },
    certification: { label: '证书', color: '#db2777', bg: '#fdf2f8', border: '#f9a8d4' },
    service: { label: '服务', color: '#0d9488', bg: '#f0fdfa', border: '#5eead4' },
};

const FALLBACK_NODE_META = { label: '节点', color: '#64748b', bg: '#f8fafc', border: '#cbd5e1' };

const RELATION_META: Record<
    RelationFilter,
    { label: string; shortLabel: string; color: string; description: string }
> = {
    all: { label: '全部关系', shortLabel: '全部', color: '#334155', description: '当前政策的一跳关系' },
    prerequisite: { label: '前置条件', shortLabel: '前置', color: '#d97706', description: '需要先满足或先办理' },
    complement: { label: '互补政策', shortLabel: '互补', color: '#059669', description: '可组合申报或共同支撑' },
    upgrade: { label: '升级路径', shortLabel: '升级', color: '#4f46e5', description: '后续成长或进阶申报' },
    entity: { label: '政策要素', shortLabel: '要素', color: '#0284c7', description: '资质、材料、机构、行业等实体' },
    other: { label: '其他关联', shortLabel: '其他', color: '#64748b', description: '其他政策关系' },
};

const RELATION_LABELS: Record<string, string> = {
    prerequisite: '前置条件',
    complement: '互补政策',
    upgrade: '升级路径',
    replaces: '替代政策',
    conflicts_with: '冲突政策',
    requires_qualification: '资质要求',
    provides_subsidy: '资金支持',
    has_condition: '申报条件',
    requires_material: '申报材料',
    issued_by: '发布机构',
    applicable_to_industry: '适用行业',
    applies_to_region: '适用地区',
    targets_enterprise_type: '企业类型',
    requires_certification: '证书要求',
    provides_service: '服务事项',
};

const ENTITY_RELATIONS = new Set([
    'requires_qualification',
    'provides_subsidy',
    'has_condition',
    'requires_material',
    'issued_by',
    'applicable_to_industry',
    'applies_to_region',
    'targets_enterprise_type',
    'requires_certification',
    'provides_service',
]);

const HANDLE_SIDES: HandleSide[] = ['top', 'right', 'bottom', 'left'];
const HANDLE_POSITION: Record<HandleSide, Position> = {
    top: Position.Top,
    right: Position.Right,
    bottom: Position.Bottom,
    left: Position.Left,
};

const MAX_FOCUS_RELATIONS = 10;
const MAX_GLOBAL_NODES = 32;

function asText(value: unknown): string {
    if (value === null || value === undefined) return '';
    return String(value).trim();
}

function shortText(value: string, maxLength: number) {
    if (value.length <= maxLength) return value;
    return `${value.slice(0, maxLength - 1)}…`;
}

function nodeMeta(node: GraphNode) {
    return NODE_TYPE_META[node.node_type] || FALLBACK_NODE_META;
}

function nodeTypeLabel(node: GraphNode) {
    return nodeMeta(node).label;
}

function propertyText(node: GraphNode, keys: string[]) {
    for (const key of keys) {
        const text = asText(node.properties?.[key]);
        if (text) return text;
    }
    return '';
}

function nodeSubText(node: GraphNode) {
    const type = nodeTypeLabel(node);
    const region = propertyText(node, ['region', 'area', 'city', 'district']);
    const support = propertyText(node, ['support_type', 'supportType', 'category', 'policy_type', 'level']);
    return [type, support, region].filter(Boolean).join(' · ');
}

function edgeLabel(edge: GraphEdge) {
    const propertyLabel = asText(edge.properties?.label);
    return propertyLabel || RELATION_LABELS[edge.relationship_type] || edge.relationship_type.replace(/_/g, ' ');
}

function relationBucket(edge: Pick<GraphEdge, 'relationship_type'> & { properties?: Record<string, unknown> }): RelationFilter {
    const type = edge.relationship_type;
    const label = 'properties' in edge ? asText(edge.properties?.label) : '';
    if (type === 'prerequisite' || label.includes('前置')) return 'prerequisite';
    if (type === 'complement' || label.includes('互补')) return 'complement';
    if (type === 'upgrade' || label.includes('升级')) return 'upgrade';
    if (ENTITY_RELATIONS.has(type)) return 'entity';
    return 'other';
}

function relationColor(edge: GraphEdge) {
    return RELATION_META[relationBucket(edge)].color;
}

function buildDegreeMap(edges: GraphEdge[]) {
    const degree = new Map<string, number>();
    for (const edge of edges) {
        degree.set(edge.source_id, (degree.get(edge.source_id) || 0) + 1);
        degree.set(edge.target_id, (degree.get(edge.target_id) || 0) + 1);
    }
    return degree;
}

function otherNodeId(edge: GraphEdge, nodeId: string) {
    return edge.source_id === nodeId ? edge.target_id : edge.source_id;
}

function sideBetween(source: { x: number; y: number }, target: { x: number; y: number }): HandleSide {
    const dx = target.x - source.x;
    const dy = target.y - source.y;
    if (Math.abs(dx) > Math.abs(dy)) return dx > 0 ? 'right' : 'left';
    return dy > 0 ? 'bottom' : 'top';
}

function oppositeSide(side: HandleSide): HandleSide {
    if (side === 'left') return 'right';
    if (side === 'right') return 'left';
    if (side === 'top') return 'bottom';
    return 'top';
}

function makeEdge(edge: GraphEdge, positions: Map<string, { x: number; y: number }>, compact = false): PolicyFlowEdge {
    const color = relationColor(edge);
    const sourcePosition = positions.get(edge.source_id) || { x: 0, y: 0 };
    const targetPosition = positions.get(edge.target_id) || { x: 0, y: 0 };
    const sourceSide = sideBetween(sourcePosition, targetPosition);
    const targetSide = oppositeSide(sourceSide);

    return {
        id: edge.id,
        source: edge.source_id,
        target: edge.target_id,
        sourceHandle: `${sourceSide}-source`,
        targetHandle: `${targetSide}-target`,
        type: 'smoothstep',
        markerEnd: { type: MarkerType.ArrowClosed, color },
        style: {
            stroke: color,
            strokeWidth: compact ? 1.5 : 2.4,
            opacity: compact ? 0.45 : 0.9,
        },
    };
}

function makeNode(
    node: GraphNode,
    role: NodeRole,
    position: { x: number; y: number },
    degree: number,
    relationEdge?: GraphEdge,
): PolicyFlowNode {
    const direction =
        relationEdge && relationEdge.target_id === node.id
            ? 'out'
            : relationEdge && relationEdge.source_id === node.id
              ? 'in'
              : undefined;

    return {
        id: node.id,
        type: 'policyNode',
        position,
        draggable: true,
        data: {
            graphNode: node,
            role,
            relationType: relationEdge?.relationship_type,
            relationLabel: relationEdge ? edgeLabel(relationEdge) : undefined,
            relationDirection: direction,
            degree,
        },
    };
}

function lanePosition(bucket: RelationFilter, index: number) {
    if (bucket === 'prerequisite') return { x: 30, y: 115 + index * 150 };
    if (bucket === 'upgrade') return { x: 820, y: 115 + index * 150 };
    if (bucket === 'entity') return { x: 720 + (index % 2) * 270, y: 455 + Math.floor(index / 2) * 142 };
    if (bucket === 'other') return { x: 30 + (index % 2) * 270, y: 455 + Math.floor(index / 2) * 142 };
    return { x: 230 + (index % 2) * 350, y: 590 + Math.floor(index / 2) * 142 };
}

function buildFocusGraph(
    focusNode: GraphNode,
    nodesById: Map<string, GraphNode>,
    edges: GraphEdge[],
    degreeMap: Map<string, number>,
    relationFilter: RelationFilter,
) {
    const focusEdges = edges.filter((edge) => edge.source_id === focusNode.id || edge.target_id === focusNode.id);
    const filteredEdges =
        relationFilter === 'all'
            ? focusEdges
            : focusEdges.filter((edge) => relationBucket(edge) === relationFilter);

    const sortedEdges = [...filteredEdges].sort((a, b) => {
        const bucketOrder: RelationFilter[] = ['prerequisite', 'complement', 'upgrade', 'entity', 'other'];
        const bucketDelta = bucketOrder.indexOf(relationBucket(a)) - bucketOrder.indexOf(relationBucket(b));
        if (bucketDelta) return bucketDelta;
        return (degreeMap.get(otherNodeId(b, focusNode.id)) || 0) - (degreeMap.get(otherNodeId(a, focusNode.id)) || 0);
    });

    const neighborEntries: { node: GraphNode; edge: GraphEdge; bucket: RelationFilter }[] = [];
    const seen = new Set<string>();
    for (const edge of sortedEdges) {
        const neighborId = otherNodeId(edge, focusNode.id);
        if (seen.has(neighborId)) continue;
        const neighbor = nodesById.get(neighborId);
        if (!neighbor) continue;
        seen.add(neighborId);
        neighborEntries.push({ node: neighbor, edge, bucket: relationBucket(edge) });
        if (neighborEntries.length >= MAX_FOCUS_RELATIONS) break;
    }

    const positions = new Map<string, { x: number; y: number }>();
    const graphNodes: PolicyFlowNode[] = [];
    const focusPosition = { x: 390, y: 260 };
    positions.set(focusNode.id, focusPosition);
    graphNodes.push(makeNode(focusNode, 'focus', focusPosition, degreeMap.get(focusNode.id) || 0));

    const laneCounts: Partial<Record<RelationFilter, number>> = {};
    for (const entry of neighborEntries) {
        const index = laneCounts[entry.bucket] || 0;
        laneCounts[entry.bucket] = index + 1;
        const position = lanePosition(entry.bucket, index);
        positions.set(entry.node.id, position);
        graphNodes.push(
            makeNode(
                entry.node,
                entry.node.node_type === 'policy' ? 'neighbor' : 'entity',
                position,
                degreeMap.get(entry.node.id) || 0,
                entry.edge,
            ),
        );
    }

    const graphEdges = neighborEntries.map((entry) => makeEdge(entry.edge, positions));

    return {
        nodes: graphNodes,
        edges: graphEdges,
        omitted: Math.max(0, filteredEdges.length - graphEdges.length),
    };
}

function buildGlobalGraph(
    allNodes: GraphNode[],
    edges: GraphEdge[],
    degreeMap: Map<string, number>,
    query: string,
    relationFilter: RelationFilter,
) {
    const q = query.trim().toLowerCase();
    const matchingIds = new Set<string>();

    if (q) {
        for (const node of allNodes) {
            const searchable = `${node.name} ${node.node_type} ${JSON.stringify(node.properties || {})}`.toLowerCase();
            if (searchable.includes(q)) matchingIds.add(node.id);
        }
        for (const edge of edges) {
            if (matchingIds.has(edge.source_id)) matchingIds.add(edge.target_id);
            if (matchingIds.has(edge.target_id)) matchingIds.add(edge.source_id);
        }
    }

    const candidates = [...allNodes]
        .filter((node) => (q ? matchingIds.has(node.id) : true))
        .sort((a, b) => (degreeMap.get(b.id) || 0) - (degreeMap.get(a.id) || 0))
        .slice(0, MAX_GLOBAL_NODES);

    const columns = 5;
    const positions = new Map<string, { x: number; y: number }>();
    const graphNodes = candidates.map((node, index) => {
        const position = {
            x: 60 + (index % columns) * 225,
            y: 80 + Math.floor(index / columns) * 112,
        };
        positions.set(node.id, position);
        return makeNode(node, 'global', position, degreeMap.get(node.id) || 0);
    });

    const visibleIds = new Set(candidates.map((node) => node.id));
    const graphEdges = edges
        .filter((edge) => visibleIds.has(edge.source_id) && visibleIds.has(edge.target_id))
        .filter((edge) => relationFilter === 'all' || relationBucket(edge) === relationFilter)
        .slice(0, 90)
        .map((edge) => makeEdge(edge, positions, true));

    return { nodes: graphNodes, edges: graphEdges, omitted: Math.max(0, allNodes.length - candidates.length) };
}

function relationCounts(edges: GraphEdge[]) {
    const counts: Record<RelationFilter, number> = {
        all: edges.length,
        prerequisite: 0,
        complement: 0,
        upgrade: 0,
        entity: 0,
        other: 0,
    };
    for (const edge of edges) {
        counts[relationBucket(edge)] += 1;
    }
    return counts;
}

function PolicyNode({ data, selected }: NodeProps<PolicyFlowNode>) {
    const node = data.graphNode;
    const meta = nodeMeta(node);
    const isFocus = data.role === 'focus';
    const isGlobal = data.role === 'global';
    const isEntity = data.role === 'entity';
    const relationColor = data.relationType
        ? RELATION_META[relationBucket({ relationship_type: data.relationType })].color
        : meta.color;

    if (isGlobal) {
        return (
            <div
                className={`w-[178px] rounded-full border bg-white px-3 py-2 shadow-sm transition ${
                    selected ? 'ring-2 ring-blue-500 ring-offset-2' : ''
                }`}
                style={{ borderColor: meta.border }}
            >
                {HANDLE_SIDES.map((side) => (
                    <Handle
                        key={`${side}-source`}
                        id={`${side}-source`}
                        type="source"
                        position={HANDLE_POSITION[side]}
                        style={{ width: 6, height: 6, opacity: 0 }}
                    />
                ))}
                {HANDLE_SIDES.map((side) => (
                    <Handle
                        key={`${side}-target`}
                        id={`${side}-target`}
                        type="target"
                        position={HANDLE_POSITION[side]}
                        style={{ width: 6, height: 6, opacity: 0 }}
                    />
                ))}
                <div className="flex items-center gap-2">
                    <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ backgroundColor: meta.color }} />
                    <div className="min-w-0">
                        <div className="truncate text-xs font-black text-slate-900">{shortText(node.name, 18)}</div>
                        <div className="text-[10px] font-bold text-slate-400">
                            {meta.label} · {data.degree}
                        </div>
                    </div>
                </div>
            </div>
        );
    }

    const width = isFocus ? 'w-[340px]' : isEntity ? 'w-[230px]' : 'w-[260px]';

    return (
        <div
            className={`${width} rounded-lg border bg-white px-4 py-3 shadow-sm transition ${
                selected ? 'ring-2 ring-blue-500 ring-offset-2' : ''
            } ${isFocus ? 'border-blue-500 shadow-xl' : ''}`}
            style={{
                borderColor: isFocus ? '#2563eb' : meta.border,
                background: isFocus ? 'linear-gradient(180deg, #ffffff 0%, #eff6ff 100%)' : '#ffffff',
            }}
        >
            {HANDLE_SIDES.map((side) => (
                <Handle
                    key={`${side}-source`}
                    id={`${side}-source`}
                    type="source"
                    position={HANDLE_POSITION[side]}
                    style={{ width: 8, height: 8, opacity: 0 }}
                />
            ))}
            {HANDLE_SIDES.map((side) => (
                <Handle
                    key={`${side}-target`}
                    id={`${side}-target`}
                    type="target"
                    position={HANDLE_POSITION[side]}
                    style={{ width: 8, height: 8, opacity: 0 }}
                />
            ))}

            <div className="mb-2 flex items-center justify-between gap-2">
                <span
                    className="inline-flex items-center gap-1 rounded-full px-2 py-1 text-[11px] font-bold"
                    style={{ color: meta.color, backgroundColor: meta.bg }}
                >
                    <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: meta.color }} />
                    {isFocus ? '核心政策' : meta.label}
                </span>
                <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-bold text-slate-500">
                    {data.degree} 关联
                </span>
            </div>

            {data.relationLabel && (
                <div className="mb-2 flex items-center gap-1 text-[11px] font-bold" style={{ color: relationColor }}>
                    <GitBranch className="h-3 w-3" />
                    {data.relationDirection === 'in' ? '指向当前政策' : '当前政策指向'} · {data.relationLabel}
                </div>
            )}

            <div className={`${isFocus ? 'text-lg' : 'text-sm'} font-black leading-snug text-slate-900`}>
                {shortText(node.name, isFocus ? 58 : 42)}
            </div>
            <div className="mt-2 truncate text-xs font-semibold text-slate-500">{nodeSubText(node) || meta.label}</div>
        </div>
    );
}

const nodeTypes: NodeTypes = {
    policyNode: PolicyNode,
};

async function loadFallbackRelationships(): Promise<{ nodes: GraphNode[]; edges: GraphEdge[] }> {
    const res = await apiClient.get('/api/v1/policies/relationships');
    const body = res.data as Record<string, unknown>;
    const inner = (body.data || body) as Record<string, unknown>;
    const oldNodes = (inner.nodes || []) as Record<string, unknown>[];
    const oldEdges = (inner.edges || []) as Record<string, unknown>[];

    return {
        nodes: oldNodes.map((node) => {
            const id = asText(node.id);
            return {
                id,
                node_type: asText(node.node_type) || 'policy',
                name: asText(node.name) || asText(node.label) || asText(node.fullTitle) || asText(node.title) || id,
                properties: node,
                policy_id: id,
            };
        }),
        edges: oldEdges.map((edge, index) => {
            const source = asText(edge.source_id) || asText(edge.source);
            const target = asText(edge.target_id) || asText(edge.target);
            const relationshipType = asText(edge.relationship_type) || asText(edge.type) || 'complement';
            return {
                id: asText(edge.id) || `${source}-${target}-${relationshipType}-${index}`,
                source_id: source,
                target_id: target,
                relationship_type: relationshipType,
                properties: { label: edge.label },
            };
        }),
    };
}

export default function PolicyGraphPage() {
    const navigate = useNavigate();

    const [rawNodes, setRawNodes] = useState<GraphNode[]>([]);
    const [rawEdges, setRawEdges] = useState<GraphEdge[]>([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [focusNodeId, setFocusNodeId] = useState<string | null>(null);
    const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
    const [query, setQuery] = useState('');
    const [mode, setMode] = useState<GraphMode>('focus');
    const [relationFilter, setRelationFilter] = useState<RelationFilter>('all');
    const [showDetail, setShowDetail] = useState(false);
    const [rfNodes, setRfNodes, onNodesChange] = useNodesState<PolicyFlowNode>([]);
    const [rfEdges, setRfEdges, onEdgesChange] = useEdgesState<PolicyFlowEdge>([]);

    useEffect(() => {
        let alive = true;

        async function loadGraph() {
            try {
                setLoading(true);
                const graph = await KnowledgeGraphService.getFullGraph();
                if (!alive) return;
                setRawNodes(graph.nodes || []);
                setRawEdges(graph.edges || []);
                setError(null);
            } catch {
                try {
                    const fallback = await loadFallbackRelationships();
                    if (!alive) return;
                    setRawNodes(fallback.nodes);
                    setRawEdges(fallback.edges);
                    setError(null);
                } catch {
                    if (alive) setError('知识图谱数据加载失败，请确认后端服务和图谱接口已启动。');
                }
            } finally {
                if (alive) setLoading(false);
            }
        }

        loadGraph();
        return () => {
            alive = false;
        };
    }, []);

    const nodesById = useMemo(() => new Map(rawNodes.map((node) => [node.id, node])), [rawNodes]);
    const degreeMap = useMemo(() => buildDegreeMap(rawEdges), [rawEdges]);

    const rankedPolicies = useMemo(() => {
        const policies = rawNodes.filter((node) => node.node_type === 'policy');
        const fallback = policies.length ? policies : rawNodes;
        return [...fallback].sort((a, b) => {
            const degreeDelta = (degreeMap.get(b.id) || 0) - (degreeMap.get(a.id) || 0);
            if (degreeDelta) return degreeDelta;
            return a.name.localeCompare(b.name, 'zh-CN');
        });
    }, [rawNodes, degreeMap]);

    useEffect(() => {
        if (!focusNodeId && rankedPolicies[0]) {
            setFocusNodeId(rankedPolicies[0].id);
            setSelectedNodeId(rankedPolicies[0].id);
        }
    }, [focusNodeId, rankedPolicies]);

    const focusNode = useMemo(() => {
        if (focusNodeId) return nodesById.get(focusNodeId) || rankedPolicies[0] || null;
        return rankedPolicies[0] || null;
    }, [focusNodeId, nodesById, rankedPolicies]);

    const detailNode = useMemo(() => {
        if (selectedNodeId) return nodesById.get(selectedNodeId) || focusNode;
        return focusNode;
    }, [focusNode, nodesById, selectedNodeId]);

    const focusEdges = useMemo(() => {
        if (!focusNode) return [];
        return rawEdges.filter((edge) => edge.source_id === focusNode.id || edge.target_id === focusNode.id);
    }, [focusNode, rawEdges]);

    const counts = useMemo(() => relationCounts(focusEdges), [focusEdges]);

    const filteredPolicies = useMemo(() => {
        const q = query.trim().toLowerCase();
        if (!q) return rankedPolicies;
        return rankedPolicies.filter((node) => `${node.name} ${JSON.stringify(node.properties || {})}`.toLowerCase().includes(q));
    }, [query, rankedPolicies]);

    const graphElements = useMemo(() => {
        if (!focusNode) return { nodes: [] as PolicyFlowNode[], edges: [] as PolicyFlowEdge[], omitted: 0 };
        if (mode === 'global') {
            return buildGlobalGraph(rawNodes, rawEdges, degreeMap, query, relationFilter);
        }
        return buildFocusGraph(focusNode, nodesById, rawEdges, degreeMap, relationFilter);
    }, [degreeMap, focusNode, mode, nodesById, query, rawEdges, rawNodes, relationFilter]);

    useEffect(() => {
        setRfNodes(graphElements.nodes);
        setRfEdges(graphElements.edges);
    }, [graphElements, setRfEdges, setRfNodes]);

    const selectedRelations = useMemo(() => {
        if (!detailNode) return [];
        return rawEdges
            .filter((edge) => edge.source_id === detailNode.id || edge.target_id === detailNode.id)
            .sort((a, b) => relationBucket(a).localeCompare(relationBucket(b)));
    }, [detailNode, rawEdges]);

    const onNodeClick = useCallback((_: ReactMouseEvent, node: PolicyFlowNode) => {
        setSelectedNodeId(node.id);
        setShowDetail(true);
    }, []);

    const handleFocusPolicy = useCallback((nodeId: string) => {
        setFocusNodeId(nodeId);
        setSelectedNodeId(nodeId);
        setShowDetail(false);
        setRelationFilter('all');
        setMode('focus');
    }, []);

    const handleModeChange = useCallback((nextMode: GraphMode) => {
        setMode(nextMode);
        setShowDetail(false);
        setRelationFilter('all');
    }, []);

    const openPolicyDetail = useCallback(
        (node: GraphNode) => {
            const policyId = node.policy_id || node.id;
            navigate(`/policy/${policyId}`);
        },
        [navigate],
    );

    if (loading) {
        return (
            <div className="flex h-[calc(100vh-120px)] items-center justify-center text-sm font-semibold text-slate-500">
                正在加载知识图谱...
            </div>
        );
    }

    if (error) {
        return (
            <div className="flex h-[calc(100vh-120px)] items-center justify-center text-sm font-semibold text-slate-600">
                {error}
            </div>
        );
    }

    if (!rawNodes.length || !focusNode) {
        return (
            <div className="flex h-[calc(100vh-120px)] items-center justify-center text-sm font-semibold text-slate-500">
                暂无知识图谱数据，请先生成政策关系数据。
            </div>
        );
    }

    const relationOptions: RelationFilter[] = ['all', 'prerequisite', 'complement', 'upgrade', 'entity', 'other'];
    const detailMeta = detailNode ? nodeMeta(detailNode) : FALLBACK_NODE_META;

    return (
        <div className="grid h-[calc(100vh-120px)] min-h-[720px] grid-cols-[300px_minmax(0,1fr)] gap-4 bg-slate-50 p-4">
            <aside className="flex min-h-0 flex-col rounded-lg border border-slate-200 bg-white">
                <div className="border-b border-slate-100 p-4">
                    <div className="flex items-center gap-2 text-lg font-black text-slate-900">
                        <Network className="h-5 w-5 text-blue-600" />
                        政策知识图谱
                    </div>
                    <div className="mt-3 flex items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2">
                        <Search className="h-4 w-4 text-slate-400" />
                        <input
                            value={query}
                            onChange={(event) => setQuery(event.target.value)}
                            placeholder="搜索政策节点"
                            className="w-full bg-transparent text-sm font-semibold text-slate-700 outline-none placeholder:text-slate-400"
                        />
                        {query && (
                            <button onClick={() => setQuery('')} className="text-slate-400 hover:text-slate-700">
                                <X className="h-4 w-4" />
                            </button>
                        )}
                    </div>
                </div>

                <div className="min-h-0 flex-1 overflow-y-auto p-3">
                    <div className="mb-2 px-1 text-xs font-bold text-slate-400">
                        政策节点 · {filteredPolicies.length}
                    </div>
                    <div className="space-y-2">
                        {filteredPolicies.map((node) => {
                            const active = node.id === focusNode.id;
                            return (
                                <button
                                    key={node.id}
                                    onClick={() => handleFocusPolicy(node.id)}
                                    className={`w-full rounded-lg border px-3 py-3 text-left transition ${
                                        active
                                            ? 'border-blue-400 bg-blue-50 text-blue-950 shadow-sm'
                                            : 'border-slate-100 bg-white text-slate-700 hover:border-slate-200 hover:bg-slate-50'
                                    }`}
                                >
                                    <div className="text-sm font-black leading-snug">{shortText(node.name, 44)}</div>
                                    <div className="mt-1 flex items-center justify-between text-xs font-bold text-slate-400">
                                        <span>{nodeSubText(node) || nodeTypeLabel(node)}</span>
                                        <span>{degreeMap.get(node.id) || 0} 关联</span>
                                    </div>
                                </button>
                            );
                        })}
                    </div>
                </div>
            </aside>

            <main className="flex min-w-0 flex-col overflow-hidden rounded-lg border border-slate-200 bg-white">
                <div className="flex shrink-0 items-center justify-between gap-3 border-b border-slate-100 px-4 py-3">
                    <div className="min-w-0">
                        <div className="flex items-center gap-2">
                            <CircleDot className="h-4 w-4 text-blue-600" />
                            <h1 className="truncate text-lg font-black text-slate-900">{focusNode.name}</h1>
                        </div>
                        <div className="mt-1 text-xs font-semibold text-slate-500">
                            {mode === 'focus'
                                ? `${nodeSubText(focusNode) || '核心政策'} · ${focusEdges.length} 条直接关系`
                                : `全局总览 · ${Math.min(rawNodes.length, MAX_GLOBAL_NODES)} 个高关联节点`}
                        </div>
                    </div>

                    <div className="flex shrink-0 items-center gap-2">
                        <button
                            onClick={() => setShowDetail((value) => !value)}
                            className={`inline-flex items-center gap-1 rounded-lg border px-3 py-2 text-xs font-bold ${
                                showDetail
                                    ? 'border-blue-500 bg-blue-50 text-blue-700'
                                    : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'
                            }`}
                        >
                            节点详情
                        </button>
                        <button
                            onClick={() => handleModeChange('focus')}
                            className={`inline-flex items-center gap-1 rounded-lg border px-3 py-2 text-xs font-bold ${
                                mode === 'focus'
                                    ? 'border-blue-500 bg-blue-600 text-white'
                                    : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'
                            }`}
                        >
                            <GitBranch className="h-3.5 w-3.5" />
                            核心关系
                        </button>
                        <button
                            onClick={() => handleModeChange('global')}
                            className={`inline-flex items-center gap-1 rounded-lg border px-3 py-2 text-xs font-bold ${
                                mode === 'global'
                                    ? 'border-slate-800 bg-slate-900 text-white'
                                    : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'
                            }`}
                        >
                            <Layers3 className="h-3.5 w-3.5" />
                            全局图谱
                        </button>
                    </div>
                </div>

                <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-slate-100 px-4 py-3">
                    {relationOptions.map((type) => {
                        const meta = RELATION_META[type];
                        const active = relationFilter === type;
                        return (
                            <button
                                key={type}
                                onClick={() => setRelationFilter(type)}
                                className="inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-black transition"
                                title={meta.description}
                                style={{
                                    borderColor: active ? meta.color : '#e2e8f0',
                                    backgroundColor: active ? meta.color : '#ffffff',
                                    color: active ? '#ffffff' : '#475569',
                                }}
                            >
                                {meta.shortLabel}
                                <span
                                    className="rounded-full px-1.5 py-0.5"
                                    style={{
                                        backgroundColor: active ? 'rgba(255,255,255,0.2)' : '#f1f5f9',
                                        color: active ? '#ffffff' : meta.color,
                                    }}
                                >
                                    {type === 'all' ? counts.all : counts[type]}
                                </span>
                            </button>
                        );
                    })}
                    {graphElements.omitted > 0 && (
                        <span className="ml-auto text-xs font-semibold text-slate-400">
                            已隐藏 {graphElements.omitted} 个低关联节点
                        </span>
                    )}
                </div>

                <div className="relative min-h-0 flex-1 bg-[linear-gradient(#eef4ff_1px,transparent_1px),linear-gradient(90deg,#eef4ff_1px,transparent_1px)] bg-[size:32px_32px]">
                    <ReactFlow<PolicyFlowNode, PolicyFlowEdge>
                        key={`${mode}-${focusNode.id}-${relationFilter}-${query}`}
                        nodes={rfNodes}
                        edges={rfEdges}
                        nodeTypes={nodeTypes}
                        onNodesChange={onNodesChange}
                        onEdgesChange={onEdgesChange}
                        onNodeClick={onNodeClick}
                        fitView
                        fitViewOptions={{ padding: mode === 'global' ? 0.16 : 0.1 }}
                        minZoom={0.25}
                        maxZoom={1.6}
                        nodesDraggable
                        attributionPosition="bottom-left"
                    >
                        <Background color="#dbeafe" gap={32} />
                        <Controls position="bottom-left" />
                        {mode === 'global' && (
                            <MiniMap
                                pannable
                                zoomable
                                nodeColor={(node) => {
                                    const graphNode = node.data?.graphNode as GraphNode | undefined;
                                    return graphNode ? nodeMeta(graphNode).color : '#64748b';
                                }}
                            />
                        )}
                    </ReactFlow>

                    {mode === 'global' && (
                        <div className="absolute left-4 top-4 rounded-lg border border-slate-200 bg-white/90 px-3 py-2 text-xs font-semibold text-slate-500 shadow-sm backdrop-blur">
                            全局图只展示结构分布；点击节点查看关系详情。
                        </div>
                    )}

                    {showDetail && detailNode && (
                        <div className="pointer-events-none absolute right-4 top-4 z-10 flex max-h-[calc(100%-32px)] w-80 flex-col rounded-lg border border-slate-200 bg-white/95 shadow-xl backdrop-blur">
                            <div className="border-b border-slate-100 p-4">
                                <div className="flex items-center justify-between">
                                    <div className="text-sm font-black text-slate-900">节点详情</div>
                                    <button
                                        onClick={() => setShowDetail(false)}
                                        className="pointer-events-auto rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                                    >
                                        <X className="h-4 w-4" />
                                    </button>
                                </div>
                                <div className="pointer-events-auto mt-3 rounded-lg border px-3 py-3" style={{ borderColor: detailMeta.border }}>
                                    <div
                                        className="mb-2 inline-flex rounded-full px-2 py-1 text-xs font-black"
                                        style={{ color: detailMeta.color, backgroundColor: detailMeta.bg }}
                                    >
                                        {nodeTypeLabel(detailNode)}
                                    </div>
                                    <div className="text-base font-black leading-snug text-slate-950">{detailNode.name}</div>
                                    <div className="mt-2 text-xs font-semibold text-slate-500">
                                        {nodeSubText(detailNode) || `${degreeMap.get(detailNode.id) || 0} 条关联`}
                                    </div>
                                    <div className="mt-3 flex gap-2">
                                        {(detailNode.node_type === 'policy' || detailNode.policy_id) && (
                                            <button
                                                onClick={() => openPolicyDetail(detailNode)}
                                                className="rounded-lg bg-blue-600 px-3 py-2 text-xs font-black text-white hover:bg-blue-700"
                                            >
                                                查看政策详情
                                            </button>
                                        )}
                                        {detailNode.node_type === 'policy' && detailNode.id !== focusNode.id && (
                                            <button
                                                onClick={() => handleFocusPolicy(detailNode.id)}
                                                className="rounded-lg border border-slate-200 px-3 py-2 text-xs font-black text-slate-700 hover:bg-slate-50"
                                            >
                                                作为中心展开
                                            </button>
                                        )}
                                    </div>
                                </div>
                            </div>

                            <div className="pointer-events-auto min-h-0 flex-1 overflow-y-auto p-4">
                                <div className="mb-3 flex items-center justify-between">
                                    <div className="text-sm font-black text-slate-900">关联关系</div>
                                    <div className="text-xs font-bold text-slate-400">{selectedRelations.length} 条</div>
                                </div>
                                <div className="space-y-2">
                                    {selectedRelations.map((edge) => {
                                        if (!detailNode) return null;
                                        const other = nodesById.get(otherNodeId(edge, detailNode.id));
                                        const color = relationColor(edge);
                                        const outgoing = edge.source_id === detailNode.id;
                                        return (
                                            <button
                                                key={edge.id}
                                                onClick={() => {
                                                    if (other) setSelectedNodeId(other.id);
                                                }}
                                                className="w-full rounded-lg border border-slate-100 bg-slate-50 px-3 py-3 text-left hover:border-slate-200 hover:bg-white"
                                            >
                                                <div
                                                    className="mb-2 inline-flex rounded-full px-2 py-0.5 text-[11px] font-black text-white"
                                                    style={{ backgroundColor: color }}
                                                >
                                                    {edgeLabel(edge)}
                                                </div>
                                                <div className="flex items-center gap-2 text-xs font-bold text-slate-500">
                                                    <span className="truncate">{outgoing ? '当前节点' : other?.name || '关联节点'}</span>
                                                    <ArrowRight className="h-3.5 w-3.5 shrink-0" style={{ color }} />
                                                    <span className="truncate">{outgoing ? other?.name || '关联节点' : '当前节点'}</span>
                                                </div>
                                            </button>
                                        );
                                    })}
                                    {!selectedRelations.length && (
                                        <div className="rounded-lg border border-dashed border-slate-200 py-10 text-center text-sm font-semibold text-slate-400">
                                            暂无直接关联
                                        </div>
                                    )}
                                </div>
                            </div>
                        </div>
                    )}
                </div>
            </main>
        </div>
    );
}
