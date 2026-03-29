import React, { useEffect, useState } from 'react';
import { Bot, User, Loader2, AlertCircle, MessageSquare, Calendar, Clock, Hash } from 'lucide-react';
import { StructuredMarkdownMessage } from './StructuredMarkdownMessage';
import { FloatingSelectionSpeechButton } from './FloatingSelectionSpeechButton';

interface SharedChatViewProps {
    shareId: string;
}

interface PreviewData {
    first_question: string;
    last_message: string;
    message_count: number;
    shared_at: string;
    updated_at: string;
}

interface Message {
    id: string;
    role: 'user' | 'model';
    content: string;
    created_at?: string;
}

export function SharedChatView({ shareId }: SharedChatViewProps) {
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [preview, setPreview] = useState<PreviewData | null>(null);
    const [messages, setMessages] = useState<Message[]>([]);

    useEffect(() => {
        let isMounted = true;

        const fetchSharedChat = async () => {
            try {
                setLoading(true);
                setError(null);

                // 1. Fetch preview metadata
                const previewRes = await fetch(`${import.meta.env.VITE_API_BASE_URL}/history/shared/${shareId}/preview`);

                if (previewRes.status === 404) {
                    throw new Error('Link is invalid or revoked.');
                }

                if (!previewRes.ok) {
                    throw new Error('Failed to load shared conversation metadata.');
                }

                const previewData = await previewRes.json();

                // 2. Fetch full messages
                const messagesRes = await fetch(`${import.meta.env.VITE_API_BASE_URL}/history/shared/${shareId}`);

                if (!messagesRes.ok) {
                    throw new Error('Failed to load shared conversation messages.');
                }

                const messagesData = await messagesRes.json();

                if (isMounted) {
                    setPreview(previewData);
                    // The backend returns an object containing conversation_id and messages[]
                    const msgsArray = Array.isArray(messagesData) ? messagesData : (messagesData.messages || []);

                    setMessages(msgsArray.map((msg: any) => ({
                        id: msg.id?.toString() || Date.now().toString() + Math.random(),
                        role: msg.role === 'assistant' ? 'model' : 'user',
                        content: msg.content,
                        created_at: msg.created_at
                    })));
                }
            } catch (err: any) {
                if (isMounted) {
                    setError(err.message || 'An unexpected error occurred.');
                }
            } finally {
                if (isMounted) {
                    setLoading(false);
                }
            }
        };

        fetchSharedChat();

        // Clean up to prevent state updates if unmounted while fetching
        return () => {
            isMounted = false;
        };
    }, [shareId]);

    if (loading) {
        return (
            <div className="min-h-screen w-full flex flex-col items-center justify-center bg-gray-50 font-sans gap-4">
                <Loader2 className="w-8 h-8 animate-spin text-indigo-600" />
                <p className="text-gray-500 font-medium animate-pulse">Loading shared chat...</p>
            </div>
        );
    }

    if (error) {
        return (
            <div className="min-h-screen w-full flex flex-col items-center justify-center bg-gray-50 font-sans p-6">
                <div className="max-w-md w-full bg-white rounded-2xl shadow-sm border border-red-100 p-8 text-center flex flex-col items-center">
                    <div className="w-16 h-16 bg-red-50 text-red-500 rounded-full flex items-center justify-center mb-6">
                        <AlertCircle size={32} />
                    </div>
                    <h2 className="text-2xl font-bold text-gray-900 mb-2">Unavailable</h2>
                    <p className="text-gray-600 mb-8">{error}</p>
                    <a href="/" className="px-6 py-3 bg-indigo-600 text-white rounded-xl font-medium hover:bg-indigo-700 transition-colors w-full">
                        Return Home
                    </a>
                </div>
            </div>
        );
    }

    const parsedSharedAt = preview && preview.shared_at ? new Date(preview.shared_at) : new Date();

    return (
        <div className="min-h-screen w-full bg-gray-50 font-sans flex flex-col">
            {/* Shared Chat Header */}
            <header className="bg-white border-b border-gray-200 sticky top-0 z-10 px-6 py-4 flex flex-col md:flex-row md:items-center justify-between gap-4">
                <div className="flex items-center gap-4">
                    <div className="w-12 h-12 bg-indigo-50 text-indigo-600 rounded-xl flex items-center justify-center shrink-0">
                        <MessageSquare size={24} />
                    </div>
                    <div className="flex-1 min-w-0">
                        <h1 className="text-lg font-bold text-gray-900 truncate">
                            {preview?.first_question || 'Shared Conversation'}
                        </h1>
                        <div className="flex items-center gap-4 mt-1 text-sm text-gray-500">
                            <span className="flex items-center gap-1.5 whitespace-nowrap"><Clock size={14} /> Shared {parsedSharedAt.toLocaleDateString()}</span>
                            <span className="flex items-center gap-1.5 whitespace-nowrap"><Hash size={14} /> {preview?.message_count || messages.length} messages</span>
                        </div>
                    </div>
                </div>
                <a
                    href="/"
                    className="px-4 py-2 bg-indigo-50 text-indigo-600 hover:bg-indigo-100 rounded-lg text-sm font-semibold transition-colors whitespace-nowrap text-center"
                >
                    Start your own chat
                </a>
            </header>

            {/* Messages View (Read Only) */}
            <main className="flex-1 overflow-y-auto p-4 md:p-8">
                <FloatingSelectionSpeechButton containerSelector='[data-selectable-response="true"]' />
                <div className="max-w-4xl mx-auto space-y-6">
                    {messages.map((msg) => (
                        <div
                            key={msg.id}
                            className={`flex gap-4 ${msg.role === 'user' ? 'flex-row-reverse' : 'flex-row'}`}
                        >
                            <div className={`w-10 h-10 rounded-full flex items-center justify-center shrink-0 shadow-sm ${msg.role === 'user' ? 'bg-indigo-100 text-indigo-600' : 'bg-white border border-gray-200 text-gray-700'
                                }`}>
                                {msg.role === 'user' ? <User size={20} /> : <Bot size={20} />}
                            </div>

                            <div className={`group relative min-w-0 w-full ${msg.role === 'user' ? 'max-w-[85%] md:max-w-[75%]' : 'max-w-[calc(100%-3.5rem)]'} rounded-2xl px-5 py-3.5 shadow-sm break-words [overflow-wrap:anywhere] ${msg.role === 'user'
                                ? 'bg-indigo-600 text-white rounded-tr-none'
                                : 'bg-white border border-gray-100 text-gray-800 rounded-tl-none markdown-body'
                                }`}>
                                {msg.role === 'user' ? (
                                    <div className="whitespace-pre-wrap break-words leading-relaxed">{msg.content}</div>
                                ) : (
                                    <>
                                        <div data-selectable-response="true">
                                            <StructuredMarkdownMessage text={msg.content} />
                                        </div>
                                    </>
                                )}
                                {/* Clean timestamp */}
                                {msg.created_at && (
                                    <div className={`text-[10px] mt-2 opacity-60 ${msg.role === 'user' ? 'text-indigo-100 text-right' : 'text-gray-400'}`}>
                                        {new Date(msg.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                                    </div>
                                )}
                            </div>
                        </div>
                    ))}
                    {/* Bottom spacing */}
                    <div className="h-12 w-full"></div>
                </div>
            </main>
        </div>
    );
}
