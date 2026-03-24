import type { DashboardStats, DashboardTask, ParkStats } from '../types/dashboard';
import { apiClient } from './apiClient';
import type { ParkInsightsData, ParkInvestmentResponse } from '../types/park';

export const DashboardService = {
    getEnterpriseStats: async (): Promise<DashboardStats> => {
        const response = await apiClient.get<{ success: boolean; data: DashboardStats; message: string }>(
            '/api/v1/dashboard/enterprise/overview',
        );
        if (!response.data || !response.data.data || typeof response.data.data !== 'object') {
            throw new Error('Invalid dashboard overview payload');
        }
        return response.data.data;
    },

    getParkStats: async (): Promise<ParkStats> => {
        const [insightsRes, targetsRes] = await Promise.all([
            apiClient.get<{ success: boolean; data: ParkInsightsData; message: string }>('/api/v1/insights/park/insights'),
            apiClient.get<{ success: boolean; data: ParkInvestmentResponse; message: string }>(
                '/api/v1/insights/park/investment-targets',
            ),
        ]);

        const insights = insightsRes.data?.data;
        const targets = targetsRes.data?.data;
        if (!insights || !targets) {
            throw new Error('Invalid park stats payload');
        }

        const trendData = (insights.time_trends || []).map((item) => ({
            name: (item.month || '').slice(5) || item.month,
            aiCount: item.total || 0,
            value: item.total || 0,
        }));

        const investmentTargets = (targets.recommended || []).map((item, idx) => ({
            id: idx + 1,
            name: item.name,
            matchScore: item.matchScore,
            industry: item.industry,
            size: item.size,
            location: item.location,
            valuePoints: item.valuePoints,
            strategy: item.strategy,
        }));

        return {
            newLeads: insights.overview.outside_enterprises || 0,
            leadsGrowth: 0,
            opcPoolCount: targets.summary.total || 0,
            convertedCount: insights.overview.in_park_enterprises || 0,
            convertedGrowth: 0,
            investmentTargets,
            trendData,
        };
    },

    getEnterpriseTasks: async (): Promise<DashboardTask[]> => {
        const response = await apiClient.get<{ success: boolean; data: DashboardTask[]; message: string }>(
            '/api/v1/dashboard/enterprise/tasks',
        );
        if (!response.data || !Array.isArray(response.data.data)) {
            throw new Error('Invalid dashboard tasks payload');
        }
        return response.data.data;
    },
};
