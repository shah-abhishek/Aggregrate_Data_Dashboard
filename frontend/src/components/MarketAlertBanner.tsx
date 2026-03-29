import React, { useState, useEffect, useRef } from 'react';
import { X, TrendingUp } from 'lucide-react';

interface Alert {
    thread_id: string;
    summary: string;
    created_at: string;
}

const POLL_INTERVAL_MS = 5 * 60 * 1000; // 5 min

export function MarketAlertBanner() {
    const [alert, setAlert] = useState<Alert | null>(null);
    const dismissed = useRef<Set<string>>(new Set());

    useEffect(() => {
        const token =
            localStorage.getItem('access_token') ||
            sessionStorage.getItem('access_token');
        if (!token) return;

        const poll = async () => {
            try {
                const r = await fetch(
                    `${import.meta.env.VITE_API_BASE_URL}/memory/alerts`,
                    { headers: { Authorization: `Bearer ${token}` } }
                );
                if (!r.ok) return;
                const data = await r.json();
                if (data?.alert && !dismissed.current.has(data.alert.thread_id)) {
                    setAlert(data.alert);
                }
            } catch {
                /* silent */
            }
        };

        poll();
        const id = setInterval(poll, POLL_INTERVAL_MS);
        return () => clearInterval(id);
    }, []);

    const dismiss = () => {
        if (alert) dismissed.current.add(alert.thread_id);
        setAlert(null);
    };

    if (!alert) return null;

    return (
        <div
            className="fixed bottom-6 right-6 z-50 max-w-sm bg-white border border-indigo-200 rounded-2xl shadow-xl p-4"
            style={{ animation: 'slideUp 0.3s ease-out' }}
        >
            <style>{`
        @keyframes slideUp {
          from { opacity: 0; transform: translateY(12px); }
          to   { opacity: 1; transform: translateY(0); }
        }
      `}</style>

            <div className="flex items-start gap-3">
                <div className="w-8 h-8 rounded-full bg-indigo-100 flex items-center justify-center shrink-0">
                    <TrendingUp size={16} className="text-indigo-600" />
                </div>

                <div className="flex-1 min-w-0">
                    <p className="text-[10px] font-bold text-indigo-700 uppercase tracking-wide mb-1">
                        Market Alert — Proactive Analysis Ready
                    </p>
                    <p className="text-sm text-gray-700 leading-snug line-clamp-3">
                        {alert.summary}
                    </p>
                    <p className="text-[10px] text-gray-400 mt-1">
                        {new Date(alert.created_at).toLocaleString()}
                    </p>
                </div>

                <button
                    onClick={dismiss}
                    className="p-1 rounded-md hover:bg-gray-100 text-gray-400 hover:text-gray-600 transition-colors shrink-0"
                    aria-label="Dismiss alert"
                >
                    <X size={14} />
                </button>
            </div>
        </div>
    );
}
