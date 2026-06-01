import { apiClient } from './apiClient';
import type { CollabOpportunity, CollabOpportunityDetail } from '../types/collaboration';

interface ApiResponse<T> {
    success: boolean;
    data: T;
    message: string;
}

interface CollabOpportunityApi {
    id: string;
    level: 'strong' | 'normal';
    type: string;
    policyTitle: string;
    partnerName: string;
    partnerInfo?: string | null;
    description: string;
    matchReason?: string | null;
    blocker?: string | null;
    expectedReturn: string;
    status: CollabOpportunity['status'];
    statusLabel: string;
    updatedAt: string;
}

interface CollabMilestoneApi {
    step: string;
    owner?: string | null;
    eta?: string | null;
    status?: string | null;
}

interface CollabOpportunityDetailApi extends CollabOpportunityApi {
    collaborationMode?: string | null;
    collaborationModeLabel?: string | null;
    leadParty?: string | null;
    myRole?: string | null;
    partnerRole?: string | null;
    consortiumMembers?: string[] | null;
    implicitTags?: string[] | null;
    milestones?: CollabMilestoneApi[] | null;
    riskSuggestions?: string[] | null;
    recommendedActions?: string[] | null;
    applicationId?: string | null;
    updatedAt: string;
}

interface CollaborationActionResponse {
    status: CollabOpportunity['status'];
    opportunity_id: string;
    recipient_opportunity_id?: string;
    application_id?: string | null;
}

const mapOpportunity = (row: CollabOpportunityApi): CollabOpportunity => ({
    id: row.id,
    level: row.level,
    type: row.type,
    policyTitle: row.policyTitle,
    partnerName: row.partnerName,
    partnerInfo: row.partnerInfo || '',
    description: row.description,
    matchReason: row.matchReason || undefined,
    blocker: row.blocker || undefined,
    expectedReturn: row.expectedReturn,
    status: row.status,
    statusLabel: row.statusLabel,
    updatedAt: row.updatedAt,
});

const mapOpportunityDetail = (row: CollabOpportunityDetailApi): CollabOpportunityDetail => ({
    ...mapOpportunity(row),
    collaborationMode: row.collaborationMode || null,
    collaborationModeLabel: row.collaborationModeLabel || null,
    leadParty: row.leadParty || null,
    myRole: row.myRole || null,
    partnerRole: row.partnerRole || null,
    consortiumMembers: row.consortiumMembers || [],
    implicitTags: row.implicitTags || [],
    milestones: row.milestones || [],
    riskSuggestions: row.riskSuggestions || [],
    recommendedActions: row.recommendedActions || [],
    applicationId: row.applicationId || null,
    updatedAt: row.updatedAt,
});

export const CollaborationService = {
    refreshOpportunities: async (): Promise<{ scanned: number; created: number; skipped: number }> => {
        const res = await apiClient.post<ApiResponse<{ scanned: number; created: number; skipped: number }>>(
            '/api/v1/collaboration/opportunities/refresh'
        );
        return res.data.data;
    },

    getOpportunities: async (): Promise<CollabOpportunity[]> => {
        const res = await apiClient.get<ApiResponse<CollabOpportunityApi[]>>('/api/v1/collaboration/opportunities');
        return (res.data.data || []).map(mapOpportunity);
    },

    getOpportunityDetail: async (id: string): Promise<CollabOpportunityDetail> => {
        const res = await apiClient.get<ApiResponse<CollabOpportunityDetailApi>>(`/api/v1/collaboration/opportunities/${id}`);
        return mapOpportunityDetail(res.data.data);
    },

    getNeeds: async (): Promise<CollabOpportunity[]> => {
        const res = await apiClient.get<ApiResponse<CollabOpportunityApi[]>>('/api/v1/collaboration/needs');
        return (res.data.data || []).map(mapOpportunity);
    },

    getRecords: async (): Promise<CollabOpportunity[]> => {
        const res = await apiClient.get<ApiResponse<CollabOpportunityApi[]>>('/api/v1/collaboration/records');
        return (res.data.data || []).map(mapOpportunity);
    },

    sendConnectRequest: async (id: string): Promise<CollaborationActionResponse> => {
        const res = await apiClient.post<ApiResponse<CollaborationActionResponse>>(`/api/v1/collaboration/opportunities/${id}/connect`);
        return res.data.data;
    },

    acceptRequest: async (id: string): Promise<CollaborationActionResponse> => {
        const res = await apiClient.post<ApiResponse<CollaborationActionResponse>>(`/api/v1/collaboration/opportunities/${id}/accept`);
        return res.data.data;
    },

    rejectRequest: async (id: string): Promise<CollaborationActionResponse> => {
        const res = await apiClient.post<ApiResponse<CollaborationActionResponse>>(`/api/v1/collaboration/opportunities/${id}/reject`);
        return res.data.data;
    },
};
