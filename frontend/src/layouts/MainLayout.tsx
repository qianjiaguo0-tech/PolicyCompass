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
        <div className="flex h-screen overflow-hidden bg-[linear-gradient(180deg,#f8fbff_0%,#f4f7fb_46%,#eef5f8_100%)] font-sans text-adaptive-text">
            <aside className="relative z-20 flex w-60 flex-col border-r border-white/80 bg-white/90 shadow-[8px_0_36px_rgba(15,23,42,0.05)] backdrop-blur-xl">
                <div
                    className="flex h-16 cursor-pointer items-center border-b border-slate-100/80 bg-gradient-to-r from-white to-blue-50/40 px-4"
                    onClick={() => navigate('/dashboard')}
                >
                    <img src="/logo.svg" alt="政策罗盘 PolicyCompass" className="h-11 w-auto" />
                </div>

                <nav className="custom-scrollbar flex-1 space-y-1.5 overflow-y-auto px-3 py-5">
                    {menuItems.map((item) => {
                        const Icon = item.icon;
                        const isActive = location.pathname.startsWith(item.path);
                        return (
                            <button
                                key={item.path}
                                onClick={() => navigate(item.path)}
                                className={`group flex w-full items-center rounded-xl px-3 py-2.5 text-sm font-semibold transition-all duration-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-200 ${
                                    isActive
                                        ? 'bg-gradient-to-r from-blue-50 to-cyan-50 text-blue-700 shadow-[0_10px_28px_rgba(37,99,235,0.12)] ring-1 ring-blue-100'
                                        : 'text-slate-500 hover:bg-white hover:text-slate-900 hover:shadow-sm'
                                }`}
                            >
                                <Icon
                                    className={`mr-3 h-5 w-5 ${
                                        isActive
                                            ? 'text-blue-600'
                                            : 'text-slate-400 group-hover:text-slate-500'
                                    }`}
                                />
                                {item.label}
                            </button>
                        );
                    })}
                </nav>

                <div className="border-t border-slate-100/80 bg-gradient-to-b from-white/40 to-slate-50/80 p-4">
                    <button className="mb-2 flex w-full items-center rounded-xl px-3 py-2 text-sm font-semibold text-slate-500 transition-all hover:bg-white hover:text-slate-900 hover:shadow-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-200">
                        <Settings className="mr-3 h-5 w-5 text-slate-400" />
                        系统设置
                    </button>

                    <div className="group mt-4 flex cursor-pointer items-center rounded-xl border border-white/80 bg-white/70 px-3 py-2 shadow-sm transition-all hover:-translate-y-0.5 hover:bg-white">
                        <div className="mr-3 h-8 w-8 rounded-full bg-gradient-to-tr from-blue-600 via-cyan-500 to-emerald-400 p-[2px] shadow-sm">
                            <div className="flex h-full w-full items-center justify-center rounded-full border-2 border-white bg-white">
                                <span className="text-xs font-bold text-adaptive-text">OPC</span>
                            </div>
                        </div>
                        <div className="min-w-0 flex-1">
                            <p className="truncate text-sm font-medium text-adaptive-text">超级个体测试账户</p>
                            <p className="truncate text-xs text-adaptive-text-muted">科技人才</p>
                        </div>
                        <button
                            onClick={handleLogout}
                            className="p-1 text-slate-400 transition-colors hover:text-red-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-red-100"
                            title="退出登录"
                        >
                            <LogOut className="h-4 w-4" />
                        </button>
                    </div>
                </div>
            </aside>

            <main className="relative flex min-w-0 flex-1 flex-col overflow-hidden bg-transparent before:pointer-events-none before:absolute before:inset-0 before:bg-[linear-gradient(to_right,rgba(37,99,235,0.045)_1px,transparent_1px),linear-gradient(to_bottom,rgba(20,184,166,0.04)_1px,transparent_1px)] before:bg-[size:44px_44px] before:[mask-image:linear-gradient(to_bottom,black,transparent_72%)]">
                <header className="sticky top-0 z-10 flex h-16 items-center justify-between border-b border-white/70 bg-white/75 px-8 shadow-sm shadow-slate-200/50 backdrop-blur-xl">
                    <div className="flex w-96 items-center rounded-2xl border border-white/80 bg-white/80 px-3 py-2 shadow-sm transition-all focus-within:border-blue-300 focus-within:bg-white focus-within:ring-4 focus-within:ring-blue-100/70">
                        <Search className="mr-2 h-4 w-4 text-slate-400" />
                        <input
                            type="text"
                            placeholder="搜索政策、材料或园区..."
                            className="w-full border-none bg-transparent text-sm font-semibold text-slate-700 placeholder:text-slate-400 focus:outline-none"
                        />
                    </div>

                    <div className="flex items-center gap-4">
                        <button className="relative rounded-full p-2 text-slate-500 transition-colors hover:bg-slate-100 hover:text-slate-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-200">
                            <AlertCircle className="h-5 w-5" />
                            <span className="absolute right-1.5 top-1.5 h-2 w-2 rounded-full border border-white bg-amber-500" />
                        </button>
                    </div>
                </header>

                <div className="custom-scrollbar relative z-0 flex-1 overflow-auto p-6">
                    <Outlet />
                </div>
            </main>
        </div>
    );
}
