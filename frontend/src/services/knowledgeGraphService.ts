import { apiClient } from './apiClient';

export interface GraphNode {
  id: string;
  node_type: string;
  name: string;
  properties?: Record<string, unknown>;
  policy_id?: string;
  source_type?: string;
  degree?: number;
  min_hop?: number;
}

export interface GraphEdge {
  id: string;
  source_id: string;
  target_id: string;
  relationship_type: string;
  properties?: Record<string, unknown>;
  weight?: number;
  bidirectional?: boolean;
}

export interface GraphData {
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export interface NodeDetail {
  node: GraphNode;
  outbound_edges: GraphEdge[];
  inbound_edges: GraphEdge[];
  degree: number;
}

export interface PathResult {
  path: GraphNode[];
  edges: GraphEdge[];
  length: number;
}

export interface GraphStats {
  total_nodes: number;
  total_edges: number;
  node_type_counts: Record<string, number>;
  edge_type_counts: Record<string, number>;
  density: number;
  top_nodes: { id: string; name: string; node_type: string; degree: number }[];
}

const KG_PREFIX = '/api/v1/kg';

export const KnowledgeGraphService = {
  async getFullGraph(nodeTypes?: string[]): Promise<GraphData> {
    const params: Record<string, string> = {};
    if (nodeTypes?.length) params.node_types = nodeTypes.join(',');
    const res = await apiClient.get(`${KG_PREFIX}/graph`, { params });
    return res.data.data;
  },

  async searchNodes(q: string, nodeType?: string, page = 1, pageSize = 20) {
    const params: Record<string, unknown> = { q, page, page_size: pageSize };
    if (nodeType) params.node_type = nodeType;
    const res = await apiClient.get(`${KG_PREFIX}/graph/nodes`, { params });
    return res.data.data;
  },

  async getNodeDetail(nodeId: string): Promise<NodeDetail> {
    const res = await apiClient.get(`${KG_PREFIX}/graph/node/${nodeId}`);
    return res.data.data;
  },

  async getNodeNeighbors(nodeId: string, depth = 2, types?: string[], direction = 'both'): Promise<GraphData> {
    const params: Record<string, unknown> = { depth, direction };
    if (types?.length) params.types = types.join(',');
    const res = await apiClient.get(`${KG_PREFIX}/graph/node/${nodeId}/neighbors`, { params });
    return res.data.data;
  },

  async getSubgraph(nodeId: string, depth = 2): Promise<GraphData> {
    const res = await apiClient.get(`${KG_PREFIX}/graph/subgraph`, { params: { node_id: nodeId, depth } });
    return res.data.data;
  },

  async findPath(sourceId: string, targetId: string): Promise<PathResult> {
    const res = await apiClient.get(`${KG_PREFIX}/graph/path`, {
      params: { source_id: sourceId, target_id: targetId },
    });
    return res.data.data;
  },

  async getGraphStats(): Promise<GraphStats> {
    const res = await apiClient.get(`${KG_PREFIX}/graph/stats`);
    return res.data.data;
  },
};
