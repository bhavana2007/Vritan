import { useEffect, useState } from 'react';
import { apiClient } from "../api/client";
import { useAuth } from "../hooks/useAuth";
import { useNavigate } from "react-router-dom";
import { homeRouteForRole } from "../homeRoute";

const NotificationCenter = () => {
    const { token, user } = useAuth();
    const navigate = useNavigate();
    const [activeTab, setActiveTab] = useState('All');
    const [notifications, setNotifications] = useState([]);
    const [loading, setLoading] = useState(true);

    const tabs = ['All', 'Admin', 'Appointment', 'Pharmacy', 'Laboratory', 'System'];

    useEffect(() => {
        async function fetchNotifications() {
            if (!token) return;
            setLoading(true);
            try {
                const data = await apiClient.get(`/notifications/`);
                const rawList = Array.isArray(data) ? data : (data?.data?.items || []);
                const filtered = activeTab === 'All'
                    ? rawList
                    : rawList.filter((n) => String(n.category || '').toLowerCase() === activeTab.toLowerCase());
                setNotifications(filtered);
            } catch (err) {
                console.error("Fetch error", err);
            } finally {
                setLoading(false);
            }
        }
        fetchNotifications();
    }, [token, activeTab]);

    const markAllRead = async () => {
        try {
            await apiClient.post(`/notifications/read-all`);
            setNotifications(notifications.map(n => ({ ...n, is_read: true, read_at: new Date().toISOString() })));
        } catch (err) {
            console.error(err);
        }
    };

    const handleActionClick = async (notif) => {
        if (!notif.is_read && !notif.read_at) {
            try {
                await apiClient.post(`/notifications/${notif.id}/read`);
            } catch {
                // Continue navigation even if marking read fails.
            }
        }
        if (notif.action_url) {
            navigate(notif.action_url);
        }
    };

    const getPriorityStyles = (priority) => {
        switch (priority) {
            case 'Critical': return 'bg-red-50 border-red-200 text-red-900';
            case 'High': return 'bg-orange-50 border-orange-200 text-orange-900';
            default: return 'bg-white border-slate-200 text-slate-800';
        }
    };

    return (
        <div className="min-h-screen bg-slate-100 font-sans overflow-x-hidden">
            <div className="w-full max-w-5xl mx-auto px-4 sm:px-6 py-6 sm:py-8 flex flex-col min-h-screen">
                <header className="flex flex-wrap justify-between items-center gap-3 mb-6">
                    <div className="min-w-0">
                        <h1 className="text-2xl sm:text-3xl font-black text-slate-900">Notification Center</h1>
                        <p className="text-slate-600 mt-1 text-sm sm:text-base">Unified alerts and workflow actions across VRITAN.</p>
                    </div>
                    <button
                        type="button"
                        onClick={() => navigate(homeRouteForRole(user?.role))}
                        className="px-4 py-2 bg-white border border-slate-300 rounded-lg text-slate-600 font-bold hover:bg-slate-50 shrink-0"
                    >
                        ← Back to Portal
                    </button>
                </header>

                <div className="bg-white rounded-2xl shadow-sm border border-slate-200 flex-1 flex flex-col overflow-hidden">
                    <div className="border-b border-slate-200 px-4 sm:px-6 py-3 flex flex-wrap justify-between items-center gap-3 bg-slate-50">
                        <div className="flex flex-wrap gap-2">
                            {tabs.map(tab => (
                                <button 
                                    key={tab}
                                    onClick={() => setActiveTab(tab)}
                                    className={`px-3 py-1.5 rounded-lg text-xs sm:text-sm font-bold transition-all ${
                                        activeTab === tab ? 'bg-indigo-600 text-white shadow-sm' : 'text-slate-600 hover:bg-slate-200'
                                    }`}
                                >
                                    {tab}
                                </button>
                            ))}
                        </div>
                        <button onClick={markAllRead} className="text-xs sm:text-sm font-bold text-slate-500 hover:text-indigo-600 transition-colors shrink-0">
                            ✓ Mark all as read
                        </button>
                    </div>

                    <div className="flex-1 overflow-y-auto p-6 bg-slate-50/50">
                        {loading ? (
                            <div className="flex items-center justify-center h-full">
                                <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-indigo-600"></div>
                            </div>
                        ) : notifications.length === 0 ? (
                            <div className="flex flex-col items-center justify-center h-full text-slate-400">
                                <span className="text-6xl mb-4">📭</span>
                                <p className="text-lg font-medium">No notifications found.</p>
                            </div>
                        ) : (
                            <div className="space-y-4">
                                {notifications.map(notif => {
                                    const isRead = Boolean(notif.is_read || notif.read_at);
                                    return (
                                    <div key={notif.id} className={`p-4 sm:p-5 rounded-xl border flex gap-3 sm:gap-4 transition-all hover:shadow-md ${getPriorityStyles(notif.priority)} ${!isRead ? 'ring-2 ring-indigo-500/50' : 'opacity-80'}`}>
                                        <div className="shrink-0 pt-1">
                                            {notif.category === 'Laboratory' ? '🧪' : 
                                             notif.category === 'Pharmacy' ? '💊' : 
                                             notif.category === 'Appointment' ? '🩺' : '🔔'}
                                        </div>
                                        <div className="flex-1">
                                            <div className="flex justify-between items-start mb-1">
                                                <div className="flex flex-wrap items-center gap-2">
                                                    <h3 className="font-bold text-lg">{notif.title}</h3>
                                                    {notif.recipient_role && (
                                                        <span className="px-2 py-0.5 rounded-md bg-teal-50 border border-teal-200 text-teal-800 text-xs font-bold uppercase tracking-wide">
                                                            {notif.recipient_role.replaceAll('_', ' ')}
                                                        </span>
                                                    )}
                                                    {notif.entity_uid && (
                                                        <span className="px-2 py-0.5 rounded-md bg-slate-100 text-slate-700 text-xs font-mono font-semibold">
                                                            {notif.entity_uid}
                                                        </span>
                                                    )}
                                                </div>
                                                <span className="text-xs font-bold uppercase tracking-wider opacity-60">
                                                    {new Date(notif.created_at).toLocaleString()}
                                                </span>
                                            </div>
                                            <p className="opacity-80 mb-4">{notif.message}</p>
                                            
                                            {notif.action_url && (
                                                <button 
                                                    onClick={() => handleActionClick(notif)}
                                                    className={`px-4 py-2 rounded-lg text-sm font-bold transition-all shadow-sm ${
                                                        notif.priority === 'Critical' ? 'bg-red-600 text-white hover:bg-red-700' :
                                                        'bg-indigo-600 text-white hover:bg-indigo-700'
                                                    }`}
                                                >
                                                    {notif.priority === 'Critical' ? 'Review Immediately' : 'View Details'}
                                                </button>
                                            )}
                                        </div>
                                        {!isRead && (
                                            <div className="shrink-0 flex items-center">
                                                <div className="w-3 h-3 bg-indigo-500 rounded-full"></div>
                                            </div>
                                        )}
                                    </div>
                                    );
                                })}
                            </div>
                        )}
                    </div>
                </div>
            </div>
        </div>
    );
};

export default NotificationCenter;
