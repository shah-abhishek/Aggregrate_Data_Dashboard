import React, { useState, useEffect } from 'react';
import { Share2, Copy, Check, Link as LinkIcon, AlertCircle, Loader2, X, Trash2 } from 'lucide-react';

interface ShareModalProps {
    conversationId: string;
    onClose: () => void;
}

type ShareState = 'loading' | 'idle' | 'creating' | 'created' | 'revoking' | 'error';

export function ShareModal({ conversationId, onClose }: ShareModalProps) {
    const [state, setState] = useState<ShareState>('loading');
    const [shareUrl, setShareUrl] = useState<string | null>(null);
    const [errorMsg, setErrorMsg] = useState<string | null>(null);
    const [copied, setCopied] = useState(false);

    useEffect(() => {
        let isMounted = true;

        const fetchExistingShare = async () => {
            try {
                const token = localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
                const response = await fetch(`${import.meta.env.VITE_API_BASE_URL}/history/conversations/${conversationId}/share`, {
                    headers: {
                        'Authorization': `Bearer ${token}`
                    }
                });

                if (response.status === 404) {
                    if (isMounted) setState('idle');
                    return;
                }

                if (!response.ok) {
                    throw new Error('Failed to fetch share status');
                }

                const data = await response.json();
                if (data && data.is_active && data.share_url) {
                    if (isMounted) {
                        setShareUrl(data.share_url);
                        setState('created');
                    }
                } else {
                    if (isMounted) setState('idle');
                }
            } catch (err: any) {
                if (isMounted) {
                    setErrorMsg(err.message || 'Error loading share status');
                    setState('error');
                }
            }
        };

        fetchExistingShare();

        return () => {
            isMounted = false;
        };
    }, [conversationId]);

    const handleCreateShare = async () => {
        setState('creating');
        setErrorMsg(null);
        try {
            const token = localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
            const response = await fetch(`${import.meta.env.VITE_API_BASE_URL}/history/conversations/${conversationId}/share`, {
                method: 'POST',
                headers: {
                    'Authorization': `Bearer ${token}`
                }
            });

            if (!response.ok) {
                const errData = await response.json().catch(() => null);
                throw new Error(errData?.detail || 'Failed to create share link');
            }

            const data = await response.json();
            setShareUrl(data.share_url);
            setState('created');
        } catch (err: any) {
            setErrorMsg(err.message || 'An error occurred while sharing');
            setState('error');
        }
    };

    const handleRevokeShare = async () => {
        setState('revoking');
        setErrorMsg(null);
        try {
            const token = localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
            const response = await fetch(`${import.meta.env.VITE_API_BASE_URL}/history/conversations/${conversationId}/share`, {
                method: 'DELETE',
                headers: {
                    'Authorization': `Bearer ${token}`
                }
            });

            if (!response.ok) {
                if (response.status !== 404) { // Treat 404 on revoke as success (already revoked)
                    const errData = await response.json().catch(() => null);
                    throw new Error(errData?.detail || 'Failed to revoke share link');
                }
            }

            setShareUrl(null);
            setState('idle');
        } catch (err: any) {
            setErrorMsg(err.message || 'An error occurred while revoking');
            setState('error');
        }
    };

    const copyToClipboard = async () => {
        if (!shareUrl) return;
        try {
            await navigator.clipboard.writeText(shareUrl);
            setCopied(true);
            setTimeout(() => setCopied(false), 2000);
        } catch (err) {
            console.error('Failed to copy text: ', err);
        }
    };

    return (
        <div className="fixed inset-0 bg-gray-900/40 backdrop-blur-sm z-50 flex items-center justify-center p-4">
            <div className="bg-white rounded-2xl shadow-xl w-full max-w-md overflow-hidden relative animate-in fade-in zoom-in-95 duration-200">

                {/* Header */}
                <div className="flex items-center justify-between px-6 py-4 border-b border-gray-100">
                    <div className="flex items-center gap-2 text-gray-900">
                        <Share2 size={20} className="text-indigo-600" />
                        <h2 className="text-lg font-bold">Share Conversation</h2>
                    </div>
                    <button
                        onClick={onClose}
                        className="p-1.5 text-gray-400 hover:text-gray-600 hover:bg-gray-100 rounded-lg transition-colors"
                    >
                        <X size={20} />
                    </button>
                </div>

                {/* Content */}
                <div className="p-6">
                    {state === 'loading' && (
                        <div className="flex flex-col items-center justify-center py-8 gap-3">
                            <Loader2 className="w-8 h-8 animate-spin text-indigo-600" />
                            <p className="text-sm text-gray-500">Checking share status...</p>
                        </div>
                    )}

                    {state === 'error' && (
                        <div className="flex flex-col items-center justify-center py-6 text-center">
                            <div className="w-12 h-12 bg-red-50 text-red-500 rounded-full flex items-center justify-center mb-4">
                                <AlertCircle size={24} />
                            </div>
                            <p className="text-sm text-red-600 font-medium mb-4">{errorMsg}</p>
                            <button
                                onClick={() => setState('idle')}
                                className="text-sm text-gray-500 hover:text-gray-700 underline"
                            >
                                Try again
                            </button>
                        </div>
                    )}

                    {state === 'idle' && (
                        <div className="flex flex-col items-center text-center py-4">
                            <div className="w-16 h-16 bg-gray-50 text-gray-400 rounded-full flex items-center justify-center mb-4">
                                <LinkIcon size={28} />
                            </div>
                            <h3 className="text-base font-semibold text-gray-900 mb-2">Create a public link</h3>
                            <p className="text-sm text-gray-500 mb-6">
                                Anyone with this link will be able to view this conversation's history. They will not be able to send new messages.
                            </p>
                            <button
                                onClick={handleCreateShare}
                                className="w-full py-2.5 px-4 bg-indigo-600 hover:bg-indigo-700 text-white font-medium rounded-xl transition-colors"
                            >
                                Create Share Link
                            </button>
                        </div>
                    )}

                    {state === 'creating' && (
                        <div className="flex flex-col items-center text-center py-4">
                            <div className="w-16 h-16 bg-indigo-50 text-indigo-600 rounded-full flex items-center justify-center mb-4">
                                <Loader2 className="w-8 h-8 animate-spin" />
                            </div>
                            <h3 className="text-base font-semibold text-gray-900 mb-2">Generating link...</h3>
                            <p className="text-sm text-gray-500 mb-6">
                                Please wait while we prepare your secure public link.
                            </p>
                        </div>
                    )}

                    {state === 'revoking' && (
                        <div className="flex flex-col items-center text-center py-4">
                            <div className="w-16 h-16 bg-red-50 text-red-500 rounded-full flex items-center justify-center mb-4">
                                <Loader2 className="w-8 h-8 animate-spin" />
                            </div>
                            <h3 className="text-base font-semibold text-gray-900 mb-2">Revoking link...</h3>
                            <p className="text-sm text-gray-500 mb-6">
                                This link will no longer be accessible.
                            </p>
                        </div>
                    )}

                    {state === 'created' && shareUrl && (
                        <div className="flex flex-col animate-in fade-in slide-in-from-bottom-2 duration-300">
                            <h3 className="text-sm font-semibold text-gray-900 mb-3 text-center">Your public link is ready</h3>

                            <div className="flex items-center gap-2 p-2 bg-gray-50 border border-gray-200 rounded-xl mb-6">
                                <input
                                    type="text"
                                    value={shareUrl}
                                    readOnly
                                    className="flex-1 bg-transparent border-none text-sm text-gray-600 focus:ring-0 px-2 truncate"
                                />
                                <button
                                    onClick={copyToClipboard}
                                    className={`shrink-0 flex items-center justify-center w-10 h-10 rounded-lg transition-colors ${copied ? 'bg-green-100 text-green-700' : 'bg-white text-gray-600 border border-gray-200 hover:border-indigo-300 hover:text-indigo-600 shadow-sm'}`}
                                    title="Copy link"
                                >
                                    {copied ? <Check size={18} /> : <Copy size={18} />}
                                </button>
                            </div>

                            <button
                                onClick={() => window.open(shareUrl, '_blank')}
                                className="w-full py-2.5 px-4 bg-indigo-600 border border-transparent hover:bg-indigo-700 text-white font-medium rounded-xl transition-colors mb-3"
                            >
                                Open Link in New Tab
                            </button>

                            <button
                                onClick={handleRevokeShare}
                                className="flex items-center justify-center gap-2 w-full py-2 px-4 bg-white border border-red-200 text-red-600 hover:bg-red-50 font-medium rounded-xl transition-colors"
                            >
                                <Trash2 size={16} /> Revoke Link
                            </button>
                        </div>
                    )}
                </div>
            </div>
        </div>
    );
}
