import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import LoginPage from './pages/auth/LoginPage';
import RegisterPage from './pages/auth/RegisterPage';
import MainLayout from './layouts/MainLayout';
import DashboardPage from './pages/dashboard/DashboardPage';
import ProfilePage from './pages/profile/ProfilePage';
import MatchingPage from './pages/matching/MatchingPage';
import ApplicationsPage from './pages/applications/ApplicationsPage';
import MaterialDetailPage from './pages/applications/MaterialDetailPage';
import MessagesPage from './pages/messages/MessagesPage';
import CollaborationPage from './pages/collaboration/CollaborationPage';
import CollaborationDetailPage from './pages/collaboration/CollaborationDetailPage';
import PolicyDetailPage from './pages/policy/PolicyDetailPage';
import PolicyBlockerPage from './pages/policy/PolicyBlockerPage';
import PolicyGraphPage from './pages/policies/PolicyGraphPage';
import PolicyAgentPage from './pages/agent/PolicyAgentPage';
import ParkLayout from './layouts/ParkLayout';
import ParkSpacePage from './pages/park/ParkSpacePage';
import { useAuth } from './contexts/AuthContext';

function App() {
  const { role, token, isAuthReady } = useAuth();
  const isAuthenticated = Boolean(token);

  if (!isAuthReady) {
    return (
      <div className="min-h-screen bg-adaptive-bg flex items-center justify-center text-sm font-medium text-adaptive-text-muted">
        正在恢复登录状态...
      </div>
    );
  }

  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={
          !isAuthenticated || role === null
            ? <LoginPage />
            : role === 'park'
              ? <Navigate to="/park/insights" replace />
              : <Navigate to="/dashboard" replace />
        } />
        <Route path="/login" element={<LoginPage />} />
        <Route path="/register" element={<RegisterPage />} />

        {/* Enterprise / Talent Routes */}
        {role === 'enterprise' && isAuthenticated && (
          <Route element={<MainLayout />}>
            <Route path="/dashboard" element={<DashboardPage />} />
            <Route path="/dashboard/profile-edit" element={<ProfilePage />} />
            <Route path="/profile" element={<Navigate to="/dashboard/profile-edit" replace />} />
            <Route path="/policies" element={<MatchingPage />} />
            <Route path="/agent" element={<PolicyAgentPage />} />
            <Route path="/policy/:id" element={<PolicyDetailPage />} />
            <Route path="/policy/:id/blockers" element={<PolicyBlockerPage />} />
            <Route path="/policies/graph" element={<PolicyGraphPage />} />
            <Route path="/applications" element={<ApplicationsPage />} />
            <Route path="/applications/:id/materials" element={<MaterialDetailPage />} />
            <Route path="/messages" element={<MessagesPage />} />
            <Route path="/collaboration" element={<CollaborationPage />} />
            <Route path="/collaboration/:id" element={<CollaborationDetailPage />} />
            {/* Redirect /park to enterprise dashboard if not park */}
            <Route path="/park/*" element={<Navigate to="/dashboard" replace />} />
          </Route>
        )}

        {/* Park Routes */}
        {role === 'park' && isAuthenticated && (
          <Route element={<ParkLayout />}>
            <Route path="/park/dashboard" element={<Navigate to="/park/insights" replace />} />
            <Route path="/park/investment" element={<ParkSpacePage />} />
            <Route path="/park/policies" element={<ParkSpacePage />} />
            <Route path="/park/insights" element={<ParkSpacePage />} />
            <Route path="/park/profile-edit" element={<ProfilePage />} />
            <Route path="/park/messages" element={<MessagesPage />} />
            {/* Redirect other routes to park insights */}
            <Route path="/dashboard" element={<Navigate to="/park/insights" replace />} />
            <Route path="/dashboard/profile-edit" element={<Navigate to="/park/profile-edit" replace />} />
            <Route path="/profile" element={<Navigate to="/park/insights" replace />} />
            <Route path="/policies" element={<Navigate to="/park/insights" replace />} />
            <Route path="/applications" element={<Navigate to="/park/insights" replace />} />
            <Route path="/collaboration" element={<Navigate to="/park/insights" replace />} />
            <Route path="/messages" element={<Navigate to="/park/messages" replace />} />
          </Route>
        )}

        {/* Fallback */}
        <Route path="*" element={
          !isAuthenticated || role === null
            ? <Navigate to="/login" replace />
            : role === 'park'
              ? <Navigate to="/park/insights" replace />
              : <Navigate to="/dashboard" replace />
        } />
      </Routes>
    </BrowserRouter>
  );
}

export default App;
