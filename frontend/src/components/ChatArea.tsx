import { useRef, useEffect, useState } from 'react';
import { User, Bot, Bookmark, BookmarkCheck, ThumbsUp, ThumbsDown, ExternalLink, ChevronDown, ChevronUp, RefreshCw } from 'lucide-react';
import { AgentReasoningTrace } from './AgentReasoningTrace';
import { StructuredMarkdownMessage } from './StructuredMarkdownMessage';
import { ChatWidgetRenderer, type ChatWidgetData } from './ChatWidgetRenderer';
import { PropertyListingsPanel, type PropertyMatch } from './PropertyListingsPanel';
import { FloatingSelectionSpeechButton } from './FloatingSelectionSpeechButton';

interface Citation {
    title: string;
    url?: string;
    source_org?: string;
    last_updated_at?: string;
}

interface Message {
    id: string;
    role: 'user' | 'model';
    text: string;
    isBookmarked?: boolean;
    messageId?: number;
    bookmarkId?: number;
    isRetryable?: boolean;
    suggestedQuestions?: string[];
    citations?: Citation[];
    safeNotice?: string;
    feedback?: 'up' | 'down' | null;
    actionCards?: any[];
    widgets?: ChatWidgetData[];
    reasoningTrace?: string[];
    agentIntent?: string;
    propertyMatches?: PropertyMatch[];
}

function MessageCitations({ citations }: { citations?: Citation[] }) {
    const [isOpen, setIsOpen] = useState(false);
    if (!citations || citations.length === 0) return null;

    return (
        <div className={`mt-3 border border-indigo-100 rounded-xl overflow-hidden bg-indigo-50/60 transition-all duration-300 ${isOpen ? 'w-full block shadow-sm' : 'inline-block w-auto'}`}>
            <button
                onClick={() => setIsOpen(v => !v)}
                className="flex items-center justify-between gap-4 px-3 py-2 text-xs font-semibold text-indigo-700 hover:bg-indigo-100/60 transition-colors whitespace-nowrap"
                style={{ minWidth: isOpen ? '100%' : 'auto' }}
            >
                <div className="flex items-center gap-1.5">
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 bg-indigo-600 text-white rounded-full text-[10px] font-bold uppercase tracking-wide">
                        ✓ Sources
                    </span>
                    <span className="text-indigo-600">
                        {citations.length} {citations.length > 1 ? 'sources' : 'source'}
                    </span>
                </div>
                {isOpen ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
            </button>

            {isOpen && (
                <div className="divide-y divide-indigo-100 bg-white/50">
                    {citations.map((citation, index) => {
                        const label = `Source ${index + 1}`;
                        const title = citation.title || label;

                        return (
                            <div key={index} className="px-3 py-2.5 flex items-center gap-2 hover:bg-white/80 transition-colors">
                                <div className="shrink-0 w-5 h-5 rounded-full bg-indigo-100 text-indigo-600 flex items-center justify-center text-[10px] font-bold">
                                    {index + 1}
                                </div>
                                <div className="flex-1 min-w-0">
                                    {citation.url ? (
                                        <a
                                            href={citation.url}
                                            target="_blank"
                                            rel="noopener noreferrer"
                                            className="text-xs font-semibold text-indigo-700 hover:text-indigo-900 hover:underline flex items-center gap-1 truncate"
                                            title={title}
                                        >
                                            {title}
                                            <ExternalLink size={11} className="shrink-0" />
                                        </a>
                                    ) : (
                                        <div className="text-xs font-semibold text-indigo-700 truncate" title={title}>
                                            {title}
                                        </div>
                                    )}
                                </div>
                            </div>
                        );
                    })}
                </div>
            )}
        </div>
    );
}

interface ChatAreaProps {
    messages: Message[];
    isLoading: boolean;
    thinkingSteps?: { title: string; desc: string }[];
    streamingText?: string;
    onRetry: (text: string) => void;
    onToggleBookmark: (id: string) => void;
    onSubmitFeedback: (msgId: string, backendId: number | undefined, vote: 'up' | 'down') => void;
    onSuggest: (prompt: string) => void;
    conversationKey?: string | null;
}

const CodeBlock = ({ inline, className, children, ...props }: any) => {
    const isBlock = String(children).includes('\n');
    if (isBlock) {
        return (
            <div className="relative group my-4 rounded-xl overflow-hidden bg-zinc-900 border border-zinc-800 w-full">
                <div className="px-4 py-2 bg-zinc-800 text-zinc-400 text-xs font-mono">{className ? className.replace('language-', '') : 'code'}</div>
                <div className="overflow-x-auto p-4">
                    <code className="text-zinc-300 text-sm font-mono whitespace-pre inline-block min-w-full" {...props}>
                        {children}
                    </code>
                </div>
            </div>
        );
    }
    return <code className="bg-indigo-50 text-indigo-700 px-1.5 py-0.5 rounded-md text-sm font-mono border border-indigo-100" {...props}>{children}</code>;
};

const ThinkingIndicator = ({ steps }: { steps: { title: string; desc: string }[] }) => {
    const [isOpen, setIsOpen] = useState(true);
    const isLast = (i: number) => i === steps.length - 1;

    return (
        <div className="flex gap-3 max-w-xl">
            {/* AI avatar */}
            <div className="shrink-0 mt-0.5 w-8 h-8 rounded-full bg-indigo-600 flex items-center justify-center shadow-sm">
                <Bot size={15} className="text-white" />
            </div>

            <div className="flex-1">
                <button
                    onClick={() => setIsOpen(v => !v)}
                    className="flex items-center gap-2 text-sm font-medium text-gray-600 hover:text-indigo-600 transition-colors mb-2"
                >
                    <span>Show thinking</span>
                    <svg
                        width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
                        style={{ transform: isOpen ? 'rotate(180deg)' : 'rotate(0deg)', transition: 'transform 0.2s' }}
                    >
                        <polyline points="6 9 12 15 18 9" />
                    </svg>
                </button>

                {isOpen && (
                    <div className="border-l-2 border-indigo-200 pl-4 flex flex-col gap-3">
                        {steps.map((step, i) => (
                            <div
                                key={i}
                                style={{ animation: 'fadeSlideIn 0.4s ease forwards' }}
                            >
                                <div className="flex items-center gap-2">
                                    <p className="text-sm font-bold text-gray-800">{step.title}</p>
                                    {isLast(i) && (
                                        <span className="flex gap-[3px] items-end pb-0.5">
                                            {[0, 1, 2].map(d => (
                                                <span
                                                    key={d}
                                                    className="inline-block w-[4px] rounded-full bg-indigo-500"
                                                    style={{
                                                        height: d === 1 ? '8px' : '5px',
                                                        animation: `barPulse 0.9s ease-in-out ${d * 0.15}s infinite alternate`,
                                                    }}
                                                />
                                            ))}
                                        </span>
                                    )}
                                </div>
                                <p className="text-sm text-gray-500 italic mt-0.5 leading-snug">{step.desc}</p>
                            </div>
                        ))}
                    </div>
                )}
            </div>

            <style>{`
                @keyframes fadeSlideIn {
                    from { opacity: 0; transform: translateY(5px); }
                    to { opacity: 1; transform: translateY(0); }
                }
                @keyframes barPulse {
                    from { opacity: 0.3; transform: scaleY(0.7); }
                    to { opacity: 1; transform: scaleY(1.3); }
                }
            `}</style>
        </div>
    );
};

/**
 * Splits the LLM answer into the body text and any "What you could do next"
 * questions appended by the model. The questions are rendered as clickable
 * buttons instead of raw bullet text inside the message bubble.
 */
function parseNextSteps(text: string): { body: string; nextSteps: string[] } {
    // Match header like: **What you could do next**, What you could do next:, etc.
    const headerRe = /\*{0,2}what you could do next\*{0,2}:?\*{0,2}\s*\n?/i;
    const match = headerRe.exec(text);
    if (!match) return { body: text, nextSteps: [] };

    const body = text.slice(0, match.index).trimEnd();
    const after = text.slice(match.index + match[0].length).trim();

    // Split on every "•" bullet, whether on separate lines or inline
    // e.g. "• q1 • q2 • q3" or "• q1\n• q2\n• q3"
    const parts = after
        .split(/\n|(?=•)/)          // split on newlines or immediately before a "•"
        .map(s => s.replace(/^[•\-\*]\s*/, '').trim())
        .filter(Boolean);

    return { body: body || text, nextSteps: parts };
}

export function ChatArea({ messages, isLoading, thinkingSteps = [], streamingText = '', onRetry, onToggleBookmark, onSubmitFeedback, onSuggest, conversationKey }: ChatAreaProps) {
    const lastUserMsgRef = useRef<HTMLDivElement>(null);
    const bottomRef = useRef<HTMLDivElement>(null);
    const prevMessageCountRef = useRef(messages.length);

    // Scroll to bottom when a history conversation is opened
    useEffect(() => {
        if (conversationKey) {
            bottomRef.current?.scrollIntoView({ behavior: 'instant' as ScrollBehavior });
        }
    }, [conversationKey]);

    useEffect(() => {
        const newMessageAdded = messages.length > prevMessageCountRef.current;
        prevMessageCountRef.current = messages.length;
        const lastMsg = messages[messages.length - 1];
        if (newMessageAdded && lastMsg?.role === 'user') {
            lastUserMsgRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
    }, [messages]);

    // Scroll to bottom as streaming tokens arrive
    useEffect(() => {
        if (streamingText) {
            bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
        }
    }, [streamingText]);

    return (
        <div className="flex-1 overflow-y-auto w-full max-w-4xl mx-auto px-4 sm:px-8 py-8 pb-52 [scrollbar-width:none] [ms-overflow-style:none] [&::-webkit-scrollbar]:hidden">
            <FloatingSelectionSpeechButton containerSelector='[data-selectable-response="true"]' />
            <div className="space-y-6">
                {messages.map((msg) => {
                    if (msg.id === '1' && messages.length === 1) return null;

                    const isUser = msg.role === 'user';
                    const isLastUserMsg = isUser && msg.id === [...messages].reverse().find(m => m.role === 'user')?.id;
                    return (
                        <div key={msg.id} ref={isLastUserMsg ? lastUserMsgRef : undefined} className={`flex gap-3 ${isUser ? 'flex-row-reverse' : 'flex-row'} msg-enter`}>

                            {/* Avatar */}
                            {isUser ? (
                                <div className="shrink-0 w-8 h-8 rounded-full bg-indigo-100 border border-indigo-200 flex items-center justify-center mt-1">
                                    <User size={14} className="text-indigo-600" />
                                </div>
                            ) : (
                                <div className="shrink-0 w-8 h-8 rounded-full bg-indigo-600 flex items-center justify-center mt-1 shadow-sm">
                                    <Bot size={15} className="text-white" />
                                </div>
                            )}

                            {/* Message Content */}
                            <div className={`flex min-w-0 flex-col group ${isUser ? 'items-end max-w-[82%]' : 'items-start flex-1 max-w-[calc(100%-3rem)]'}`}>
                                <div className={`min-w-0 w-full break-words [overflow-wrap:anywhere] px-5 py-3.5 text-[15px] leading-relaxed relative ${
                                    isUser
                                        ? 'bg-slate-900 text-white rounded-3xl rounded-tr-md shadow-md'
                                        : 'bg-white border border-gray-100 shadow-sm text-gray-800 rounded-3xl rounded-tl-md markdown-body'
                                    }`}>
                                    {isUser ? (
                                        <div className="whitespace-pre-wrap">{msg.text}</div>
                                    ) : (() => {
                                        const { body, nextSteps } = parseNextSteps(msg.text);
                                        return (
                                            <>
                                                <div data-selectable-response="true">
                                                    <StructuredMarkdownMessage text={body} codeRenderer={CodeBlock} />
                                                </div>
                                                {nextSteps.length > 0 && (
                                                    <div className="mt-3 pt-3 border-t border-gray-100">
                                                        <p className="text-[10px] font-bold text-gray-400 uppercase tracking-wider mb-2">What you could do next</p>
                                                        <div className="flex flex-col gap-1.5">
                                                            {nextSteps.map((step, i) => (
                                                                <div
                                                                    key={i}
                                                                    className="flex items-center justify-between px-3 py-2 bg-gray-50 border border-gray-100 rounded-lg text-xs text-gray-500 select-none"
                                                                >
                                                                    <span>{step}</span>
                                                                </div>
                                                            ))}
                                                        </div>
                                                    </div>
                                                )}
                                            </>
                                        );
                                    })()}

                                    {/* Widgets for Model */}
                                    {!isUser && msg.widgets && msg.widgets.length > 0 && (
                                        <div className="w-full mt-2 flex flex-col gap-3">
                                            {msg.widgets.map((widget, index) => (
                                                <ChatWidgetRenderer key={`${widget.chart}-${index}`} widget={widget} />
                                            ))}
                                        </div>
                                    )}

                                    {/* Property Listings */}
                                    {!isUser && msg.propertyMatches && msg.propertyMatches.length > 0 && (
                                        <PropertyListingsPanel matches={msg.propertyMatches} />
                                    )}

                                    {/* Retry Button */}
                                    {msg.isRetryable && (
                                        <button
                                            onClick={() => {
                                                const currentIndex = messages.findIndex(m => m.id === msg.id);
                                                const lastUser = [...messages.slice(0, currentIndex)].reverse().find(m => m.role === 'user');
                                                if (lastUser) onRetry(lastUser.text);
                                            }}
                                            className="mt-3 flex items-center gap-2 px-3 py-1.5 bg-gray-50 border border-gray-200 text-gray-700 rounded-lg hover:bg-gray-100 text-xs font-medium transition-colors"
                                        >
                                            <RefreshCw size={12} className={isLoading ? 'animate-spin' : ''} />
                                            Retry
                                        </button>
                                    )}
                                </div>

                                {/* Action bar for AI messages */}
                                {!isUser && (
                                    <div className="mt-1.5 flex items-center gap-0.5 opacity-0 group-hover:opacity-100 transition-opacity duration-200">
                                        <button
                                            onClick={() => onToggleBookmark(msg.id)}
                                            className={`p-1.5 rounded-lg transition-all ${msg.isBookmarked ? 'text-indigo-600 bg-indigo-50' : 'text-gray-400 hover:text-indigo-600 hover:bg-indigo-50'}`}
                                            title="Bookmark"
                                        >
                                            {msg.isBookmarked ? <BookmarkCheck size={14} /> : <Bookmark size={14} />}
                                        </button>
                                        <button
                                            onClick={() => onSubmitFeedback(msg.id, msg.messageId, 'up')}
                                            className={`p-1.5 rounded-lg transition-all ${msg.feedback === 'up' ? 'text-emerald-600 bg-emerald-50' : 'text-gray-400 hover:text-emerald-600 hover:bg-emerald-50'}`}
                                            title="Good response"
                                        >
                                            <ThumbsUp size={14} />
                                        </button>
                                        <button
                                            onClick={() => onSubmitFeedback(msg.id, msg.messageId, 'down')}
                                            className={`p-1.5 rounded-lg transition-all ${msg.feedback === 'down' ? 'text-red-600 bg-red-50' : 'text-gray-400 hover:text-red-500 hover:bg-red-50'}`}
                                            title="Poor response"
                                        >
                                            <ThumbsDown size={14} />
                                        </button>
                                    </div>
                                )}

                                {!isUser && msg.reasoningTrace && msg.reasoningTrace.length > 0 && (
                                    <div className="w-full">
                                        <AgentReasoningTrace steps={msg.reasoningTrace} intent={msg.agentIntent} />
                                    </div>
                                )}

                                {/* TODO: re-enable citations when ready */}
                                {/* {!isUser && (
                                    <div className="w-full">
                                        <MessageCitations citations={msg.citations} />
                                    </div>
                                )} */}

                                {/* Suggestions */}
                                {msg.suggestedQuestions && msg.suggestedQuestions.length > 0 && (
                                    <div className="mt-4">
                                        <p className="text-xs text-gray-400 font-medium mb-2 px-1">What you could do next:</p>
                                        <div className="flex flex-wrap gap-2">
                                            {msg.suggestedQuestions.map((q, i) => (
                                                <button
                                                    key={i}
                                                    className="px-3.5 py-1.5 bg-white border border-indigo-100 text-indigo-600 rounded-full hover:bg-indigo-50 hover:border-indigo-300 text-xs font-medium transition-colors shadow-sm cursor-default pointer-events-none"
                                                >
                                                    {q}
                                                </button>
                                            ))}
                                        </div>
                                    </div>
                                )}

                            </div>
                        </div>
                    );
                })}

                {isLoading && streamingText ? (
                    <div className="flex gap-3 flex-row msg-enter">
                        <div className="shrink-0 w-8 h-8 rounded-full bg-indigo-600 flex items-center justify-center mt-1 shadow-sm">
                            <Bot size={15} className="text-white" />
                        </div>
                        <div className="flex-1 max-w-[calc(100%-3rem)]">
                            <div className="px-5 py-3.5 text-[15px] leading-relaxed bg-white border border-gray-100 rounded-3xl rounded-tl-md shadow-sm text-gray-800 whitespace-pre-wrap break-words [overflow-wrap:anywhere]">
                                {streamingText}
                                <span className="inline-block w-[2px] h-[1em] bg-indigo-500 ml-0.5 align-text-bottom animate-pulse" />
                            </div>
                        </div>
                    </div>
                ) : isLoading ? (
                    <ThinkingIndicator steps={thinkingSteps} />
                ) : null}
                <div ref={bottomRef} />
            </div>
        </div>
    );
}
