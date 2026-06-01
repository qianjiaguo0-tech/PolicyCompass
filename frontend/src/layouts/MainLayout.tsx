import { useEffect } from 'react';
import { Outlet, useLocation, useNavigate } from 'react-router-dom';
import {
    AlertCircle,
    Bell,
    Bot,
    FolderOpen,
    LayoutDashboard,
    Library,
    LogOut,
    Network,
    Search,
    Settings,
} from 'lucide-react';

import { useAuth } from '../contexts/AuthContext';

export default function MainLayout() {
    const navigate = useNavigate();
    const location = useLocation();
    const { logout } = useAuth();

    useEffect(() => {
        document.documentElement.classList.remove('dark');
    }, []);

    const menuItems = [
        { path: '/dashboard', label: '工作台', icon: LayoutDashboard },
        { path: '/agent', label: '申报智能体', icon: Bot },
        { path: '/policies', label: '政策广场', icon: Library },
        { path: '/applications', label: '申报中心', icon: FolderOpen },
        { path: '/collaboration', label: '产业协同', icon: Network },
        { path: '/messages', label: '消息中心', icon: Bell },
    ];

    const handleLogout = () => {
        logout();
        navigate('/login');
    };

    return (
        <div className="flex h-screen overflow-hidden bg-adaptive-panel font-sans text-adaptive-text">
            <aside className="relative z-20 flex w-64 flex-col border-r border-adaptive-border bg-adaptive-panel shadow-2xl">
                <div
                    className="flex h-16 cursor-pointer items-center border-b border-adaptive-border px-4"
                    onClick={() => navigate('/dashboard')}
                >
                    <img src="/logo.svg" alt="政策罗盘 PolicyCompass" className="h-11 w-auto" />
                </div>

                <nav className="custom-scrollbar flex-1 space-y-1 overflow-y-auto px-3 py-6">
                    {menuItems.map((item) => {
                        const Icon = item.icon;
                        const isActive = location.pathname.startsWith(item.path);
                        return (
                            <button
                                key={item.path}
                                onClick={() => navigate(item.path)}
                                className={`group flex w-full items-center rounded-lg px-3 py-2.5 transition-all duration-200 ${
                                    isActive
                                        ? 'bg-primary-500/10 font-medium text-primary-400'
                                        : 'text-adaptive-text-muted hover:bg-adaptive-panel-hover hover:text-adaptive-text'
                                }`}
                            >
                                <Icon
                                    className={`mr-3 h-5 w-5 ${
                                        isActive
                                            ? 'text-primary-400'
                                            : 'text-adaptive-text-muted group-hover:text-adaptive-text-muted'
                                    }`}
                                />
                                {item.label}
                                {isActive && <div className="ml-auto h-4 w-1 rounded-full bg-primary-500" />}
                            </button>
                        );
                    })}
                </nav>

                <div className="border-t border-adaptive-border p-4">
                    <button className="mb-2 flex w-full items-center rounded-lg px-3 py-2 text-adaptive-text-muted transition-colors hover:bg-adaptive-panel-hover hover:text-adaptive-text">
                        <Settings className="mr-3 h-5 w-5 text-adaptive-text-muted" />
                        系统设置
                    </button>

                    <div className="group mt-4 flex cursor-pointer items-center px-3 py-2">
                        <div className="mr-3 h-8 w-8 rounded-full bg-gradient-to-tr from-primary-500 to-secondary-500 p-[2px]">
                            <div className="flex h-full w-full items-center justify-center rounded-full border-2 border-adaptive-border bg-adaptive-panel">
                                <span className="text-xs font-bold text-adaptive-text">OPC</span>
                            </div>
                        </div>
                        <div className="min-w-0 flex-1">
                            <p className="truncate text-sm font-medium text-adaptive-text">超级个体测试账户</p>
                            <p className="truncate text-xs text-adaptive-text-muted">科技人才</p>
                        </div>
                        <button
                            onClick={handleLogout}
                            className="p-1 text-adaptive-text-muted transition-colors hover:text-red-400"
                            title="退出登录"
                        >
                            <LogOut className="h-4 w-4" />
                        </button>
                    </div>
                </div>
            </aside>

            <main className="relative flex min-w-0 flex-1 flex-col bg-adaptive-bg">
                <header className="sticky top-0 z-10 flex h-16 items-center justify-between border-b border-adaptive-border bg-adaptive-panel/50 px-8 backdrop-blur-md">
                    <div className="flex w-96 items-center rounded-lg border border-adaptive-border-light/50 bg-adaptive-panel/50 px-3 py-1.5 transition-all focus-within:border-primary-500/50 focus-within:ring-1 focus-within:ring-primary-500/50">
                        <Search className="mr-2 h-4 w-4 text-adaptive-text-muted" />
                        <input
                            type="text"
                            placeholder="搜索政策、材料或园区..."
                            className="w-full border-none bg-transparent text-sm text-adaptive-text placeholder:text-adaptive-text-muted focus:outline-none"
                        />
                    </div>

                    <div className="flex items-center gap-4">
                        <button className="relative rounded-full p-2 text-adaptive-text-muted transition-colors hover:bg-adaptive-panel-hover hover:text-adaptive-text">
                            <AlertCircle className="h-5 w-5" />
                            <span className="absolute right-1.5 top-1.5 h-2 w-2 rounded-full border border-adaptive-panel bg-cta-500" />
                        </button>
                    </div>
                </header>

                <div className="custom-scrollbar flex-1 overflow-auto p-8">
                    <Outlet />
                </div>
            </main>
        </div>
    );
}
