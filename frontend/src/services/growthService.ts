import type { GrowthNavigatorData } from '../types/growth';
import { apiClient } from './apiClient';

export const GrowthService = {
    getGrowthNavigatorData: async (): Promise<GrowthNavigatorData> => {
        const response = await apiClient.get<{ success: boolean; data: GrowthNavigatorData; message: string }>(
            '/api/v1/dashboard/enterprise/growth',
        );
        if (!response.data || !response.data.data || typeof response.data.data !== 'object') {
            throw new Error('Invalid growth payload');
        }
        return response.data.data;
    }
};
