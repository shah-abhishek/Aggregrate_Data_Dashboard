import React, { useState, useRef, useEffect } from 'react';
import {
  Send, Bot, User, Loader2, Bookmark, BookmarkCheck,
  PanelRightClose, PanelRightOpen, MessageCircle, PlusCircle,
  Trash2, Share2, Copy, Check, Download, ThumbsUp, ThumbsDown,
  ExternalLink, AlertTriangle, Globe, ChevronDown, ChevronUp,
  ArrowRight, Brain, FileText, X, Settings
} from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import rehypeKatex from 'rehype-katex';
import { ShareModal } from './ShareModal';
import { AgentReasoningTrace } from './AgentReasoningTrace';
import { useTranslation } from 'react-i18next';
import { HomeView } from './HomeView';
import { ChatArea } from './ChatArea';
import { ChatInput } from './ChatInput';
import { MemoryDashboard } from './MemoryDashboard';

import type { ChatWidgetData } from './ChatWidgetRenderer';
import type { PropertyMatch } from './PropertyListingsPanel';
const API_BASE = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/+$/, '');
const WEB_SEARCH_MODE_STORAGE_KEY = 'web_search_mode_preference';

const preprocessMath = (text: string) => {
  if (!text) return text;
  return text
    .replace(/\\\[/g, '$$$$')
    .replace(/\\\]/g, '$$$$')
    .replace(/\\\(/g, '$$')
    .replace(/\\\)/g, '$$');
};

export interface Citation {
  title: string;
  url: string;
  source_org?: string;
  last_updated_at?: string;
}

function parseCitationDate(raw?: string): Date | null {
  const value = (raw || '').trim();
  if (!value) return null;

  const lower = value.toLowerCase();
  const now = new Date();
  if (lower === 'today') return now;
  if (lower === 'yesterday') return new Date(now.getTime() - 24 * 60 * 60 * 1000);

  const relative = lower.match(/(\d+)\s+(minute|hour|day|week|month|year)s?\s+ago/);
  if (relative) {
    const amount = Number(relative[1] || 0);
    const unit = relative[2];
    const d = new Date(now);
    if (unit === 'minute') d.setMinutes(d.getMinutes() - amount);
    else if (unit === 'hour') d.setHours(d.getHours() - amount);
    else if (unit === 'day') d.setDate(d.getDate() - amount);
    else if (unit === 'week') d.setDate(d.getDate() - amount * 7);
    else if (unit === 'month') d.setDate(d.getDate() - amount * 30);
    else if (unit === 'year') d.setDate(d.getDate() - amount * 365);
    return d;
  }

  const parsed = new Date(value);
  if (!Number.isNaN(parsed.getTime())) return parsed;
  return null;
}

function isRecentCitation(lastUpdatedAt?: string, maxAgeDays = 30): boolean | null {
  const parsed = parseCitationDate(lastUpdatedAt);
  if (!parsed) return null;
  const ageMs = Date.now() - parsed.getTime();
  return ageMs >= 0 && ageMs <= maxAgeDays * 24 * 60 * 60 * 1000;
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
  actionCards?: ActionCard[];
  widgets?: ChatWidgetData[];
  reasoningTrace?: string[];   // CoT steps (when include_reasoning_trace=true)
  agentIntent?: string;        // "semantic" | "sql" | "calculator"
  propertyMatches?: PropertyMatch[];
}

interface ActionCard {
  label: string;
  prompt: string;
  icon?: string;
}

interface ChatbotProps {
  isCollapsed: boolean;
  onToggle: () => void;
  width?: number;
  isResizing?: boolean;
  onSaveChat?: (messages: Message[]) => void;
  onNewChat?: () => void;
  onToggleBookmark?: (message: Message) => void;
  initialMessages?: Message[];
  activeConversationId?: string | null;
  externalPrompt?: string | null;
  onExternalPromptProcessed?: () => void;
  language?: string;
  // File-scoped chat
  sourceObjectKey?: string | null;
  sourceFilename?: string | null;
  onClearFileScope?: () => void;
}

const LANGUAGES = [
  { code: 'en', label: 'English' },
  { code: 'ar', label: 'عربي' },
  { code: 'fr', label: 'Français' },
  { code: 'zh', label: '中文' },
  { code: 'hi', label: 'हिन्दी' },
  { code: 'ur', label: 'اردو' },
];

const CodeBlock = ({ inline, className, children, ...props }: any) => {
  const { t } = useTranslation();
  const [isCopied, setIsCopied] = useState(false);
  const match = /language-(\w+)/.exec(className || '');
  const isBlock = String(children).includes('\n') || match;

  const handleCopy = () => {
    navigator.clipboard.writeText(String(children).replace(/\n$/, ''));
    setIsCopied(true);
    setTimeout(() => setIsCopied(false), 2000);
  };

  const handleDownload = () => {
    const text = String(children).replace(/\n$/, '');
    const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    const ext = match ? (match[1] === 'csv' ? 'csv' : match[1]) : 'txt';
    link.download = `data.${ext}`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  };

  if (isBlock) {
    return (
      <div className="relative group my-4 rounded-lg overflow-hidden bg-gray-900 font-sans w-full max-w-full">
        <div className="flex justify-between items-center px-4 py-2 bg-gray-800 text-gray-300 text-xs shadow-sm">
          <span className="font-mono text-[11px] uppercase tracking-wider">{match ? match[1] : 'text'}</span>
          <div className="flex items-center gap-4">
            <button onClick={handleDownload} className="flex items-center gap-1.5 hover:text-white transition-colors cursor-pointer">
              <Download size={14} /><span>{t('common.download')}</span>
            </button>
            <button onClick={handleCopy} className="flex items-center gap-1.5 hover:text-white transition-colors cursor-pointer">
              {isCopied ? <Check size={14} className="text-green-400" /> : <Copy size={14} />}
              {isCopied ? <span className="text-green-400">{t('common.copied')}</span> : t('common.copy')}
            </button>
          </div>
        </div>
        <div className="overflow-x-auto p-4 max-w-full">
          <code className={`${className || ''} text-gray-100 text-[13px] font-mono whitespace-pre inline-block min-w-full`} {...props}>
            {children}
          </code>
        </div>
      </div>
    );
  }

  return (
    <code className="bg-gray-200 px-1.5 py-0.5 rounded text-sm text-gray-800 font-mono break-words" {...props}>
      {children}
    </code>
  );
};

// ── Citations Panel ────────────────────────────────────────────────────────────
function CitationsPanel({ citations }: { citations: Citation[] }) {
  const { t } = useTranslation();
  const [isOpen, setIsOpen] = useState(false);
  if (!citations || citations.length === 0) return null;

  return (
    <div className="mt-3 border border-indigo-100 rounded-xl overflow-hidden bg-indigo-50/60">
      <button
        onClick={() => setIsOpen(v => !v)}
        className="w-full flex items-center justify-between px-3 py-2 text-xs font-semibold text-indigo-700 hover:bg-indigo-100/60 transition-colors"
      >
        <div className="flex items-center gap-1.5">
          <span className="inline-flex items-center gap-1 px-2 py-0.5 bg-indigo-600 text-white rounded-full text-[10px] font-bold uppercase tracking-wide">
            ✓ {t('chat.official_sources')}
          </span>
          <span className="text-indigo-600">{citations.length} {citations.length > 1 ? t('chat.citations_label_other') : t('chat.citations_label_one')}</span>
        </div>
        {isOpen ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
      </button>

      {isOpen && (
        <div className="divide-y divide-indigo-100">
          {citations.map((c, i) => {
            const recency = isRecentCitation(c.last_updated_at);
            const hasUrl = Boolean(c.url);
            return (
              <div key={i} className="px-3 py-2.5 flex items-start gap-2.5 bg-white/70">
                <div className="shrink-0 mt-0.5 w-5 h-5 rounded-full bg-indigo-100 text-indigo-600 flex items-center justify-center text-[10px] font-bold">
                  {i + 1}
                </div>
                <div className="flex-1 min-w-0">
                  {hasUrl ? (
                    <a
                      href={c.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-xs font-semibold text-indigo-700 hover:text-indigo-900 hover:underline flex items-center gap-1 truncate"
                      title={c.title}
                    >
                      {c.title}
                      <ExternalLink size={11} className="shrink-0" />
                    </a>
                  ) : (
                    <div className="text-xs font-semibold text-indigo-700 truncate" title={c.title}>
                      {c.title}
                    </div>
                  )}
                  <div className="flex items-center gap-2 mt-0.5 flex-wrap">
                    {c.source_org && (
                      <span className="text-[10px] text-gray-500 font-medium">{c.source_org}</span>
                    )}
                    {c.last_updated_at && (
                      <span className="text-[10px] text-gray-400">· Updated {c.last_updated_at}</span>
                    )}
                    {recency !== null && (
                      <span
                        className={`text-[10px] px-1.5 py-0.5 rounded-full font-semibold ${recency ? 'bg-emerald-100 text-emerald-700' : 'bg-amber-100 text-amber-700'
                          }`}
                      >
                        {recency ? 'Recent' : 'Not recent'}
                      </span>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

// ── Safe Notice ────────────────────────────────────────────────────────────────
function SafeNotice({ notice }: { notice: string }) {
  return (
    <div className="mt-3 flex items-start gap-2 px-3 py-2.5 bg-amber-50 border border-amber-200 rounded-xl text-amber-800 text-xs">
      <AlertTriangle size={14} className="shrink-0 mt-0.5 text-amber-500" />
      <span>{notice}</span>
    </div>
  );
}

// ── Action Cards ───────────────────────────────────────────────────────────────
function ActionCards({ cards, onSelect, disabled }: { cards: ActionCard[]; onSelect: (p: string) => void; disabled: boolean }) {
  const { t } = useTranslation();
  if (!cards || cards.length === 0) return null;
  return (
    <div className="mt-3">
      <p className="text-[10px] font-bold text-gray-400 uppercase tracking-wider mb-1.5">{t('chat.next_steps_label')}</p>
      <div className="flex flex-col gap-1.5">
        {cards.map((card, i) => (
          <button
            key={i}
            disabled={disabled}
            onClick={() => onSelect(card.prompt)}
            className="flex items-center justify-between px-3 py-2 bg-white border border-gray-200 rounded-lg text-xs font-medium text-gray-700 hover:border-indigo-400 hover:text-indigo-700 hover:bg-indigo-50 transition-all text-left disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <span>{card.label}</span>
            <ArrowRight size={12} className="text-gray-400 shrink-0 ml-2" />
          </button>
        ))}
      </div>
    </div>
  );
}

export function Chatbot({
  isCollapsed, onToggle, width = 320, isResizing = false,
  onSaveChat, onNewChat, onToggleBookmark, initialMessages, activeConversationId,
  externalPrompt, onExternalPromptProcessed, language: propLanguage,
  sourceObjectKey, sourceFilename, onClearFileScope,
}: ChatbotProps) {
  const { t, i18n } = useTranslation();
  const [messages, setMessages] = useState<Message[]>(
    initialMessages && initialMessages.length > 0
      ? initialMessages
      : []
  );
  const [input, setInput] = useState('');
  const [summaryStyle, setSummaryStyle] = useState<'short_summary' | 'long_summary' | 'step_by_step'>('short_summary');
  const [isLoading, setIsLoading] = useState(false);
  const [conversationId, setConversationId] = useState<string | null>(activeConversationId || null);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const [isShareModalOpen, setIsShareModalOpen] = useState(false);

  // Streaming answer state (grows token-by-token before final message arrives)
  const [streamingText, setStreamingText] = useState('');

  // Agent mode
  const [agentModeEnabled, setAgentModeEnabled] = useState(true);
  const [showReasoningTrace, setShowReasoningTrace] = useState(true);
  const [thinkingSteps, setThinkingSteps] = useState<{ title: string; desc: string }[]>([]);
  const [webSearchMode, setWebSearchMode] = useState<'off' | 'auto' | 'on'>(() => {
    const saved = localStorage.getItem(WEB_SEARCH_MODE_STORAGE_KEY);
    return saved === 'off' || saved === 'on' || saved === 'auto' ? saved : 'auto';
  });

  // Language
  const [language, setLanguage] = useState(propLanguage || localStorage.getItem('language_preference') || 'en');
  const buildAuthHeader = () => {
    const token = localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
    return token ? { Authorization: `Bearer ${token}` } : {};
  };

  useEffect(() => {
    if (propLanguage) setLanguage(propLanguage);
  }, [propLanguage]);

  useEffect(() => {
    localStorage.setItem('language_preference', language);
    i18n.changeLanguage(language); // sync i18n instance
  }, [language]);

  useEffect(() => {
    localStorage.setItem(WEB_SEARCH_MODE_STORAGE_KEY, webSearchMode);
  }, [webSearchMode]);

  useEffect(() => {
    if (externalPrompt) {
      handleSend(undefined, externalPrompt);
      if (onExternalPromptProcessed) onExternalPromptProcessed();
    }
  }, [externalPrompt]);

  useEffect(() => {
    if (initialMessages) {
      if (initialMessages.length > 0) {
        setMessages(initialMessages);
        setConversationId(activeConversationId || null);
      } else {
        setMessages([]);
        setConversationId(null);
      }
    }
  }, [initialMessages, activeConversationId, t]);

  const scrollToBottom = () => messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });

  useEffect(() => {
    if (!isCollapsed) scrollToBottom();
  }, [messages, isCollapsed]);

  const toggleBookmark = async (id: string) => {
    const messageIndex = messages.findIndex(m => m.id === id);
    if (messageIndex === -1) return;
    const message = messages[messageIndex];
    const authHeader = buildAuthHeader();
    if (!authHeader.Authorization) return;

    try {
      if (message.isBookmarked && message.bookmarkId) {
        const response = await fetch(`${API_BASE}/bookmarks/${message.bookmarkId}`, {
          method: 'DELETE',
          headers: authHeader
        });
        if (response.ok) {
          if (onToggleBookmark) onToggleBookmark({ ...message, isBookmarked: false });
          setMessages(prev => prev.map(msg =>
            msg.id === id ? { ...msg, isBookmarked: false, bookmarkId: undefined } : msg
          ));
        }
      } else {
        const bookmarkData = {
          title: message.text.substring(0, 50) + (message.text.length > 50 ? '...' : ''),
          answer: message.text,
          conversation_id: conversationId,
          message_id: message.messageId
        };
        const response = await fetch(`${API_BASE}/bookmarks`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', ...authHeader },
          body: JSON.stringify(bookmarkData)
        });
        if (response.ok) {
          const data = await response.json();
          if (onToggleBookmark) onToggleBookmark({ ...message, isBookmarked: true, bookmarkId: data.id });
          setMessages(prev => prev.map(msg =>
            msg.id === id ? { ...msg, isBookmarked: true, bookmarkId: data.id } : msg
          ));
        }
      }
    } catch (error) {
      console.error('Failed to toggle bookmark:', error);
    }
  };

  const submitFeedback = async (messageId: string, msgBackendId: number | undefined, vote: 'up' | 'down') => {
    // Toggle off if already same feedback
    const msg = messages.find(m => m.id === messageId);
    const newFeedback = msg?.feedback === vote ? null : vote;
    setMessages(prev => prev.map(m => m.id === messageId ? { ...m, feedback: newFeedback } : m));

    if (!msgBackendId) return;
    const authHeader = buildAuthHeader();
    if (!authHeader.Authorization) return;
    try {
      await fetch(`${API_BASE}/feedback`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...authHeader },
        body: JSON.stringify({
          message_id: msgBackendId,
          conversation_id: conversationId,
          vote: newFeedback ?? 'retracted',
        })
      });
    } catch (e) {
      console.error('Feedback error:', e);
    }
  };

  const handleNewChat = () => {
    if (messages.length > 1 && onSaveChat) onSaveChat(messages);
    if (onNewChat) onNewChat();
    setMessages([]);
    setConversationId(null);
  };

  const handleClearChat = () => {
    setMessages([]);
    setConversationId(null);
  };

  const handleSend = async (e?: React.FormEvent, retryText?: string) => {
    if (e) e.preventDefault();
    const textToSend = retryText || input.trim();
    if (!textToSend || isLoading) return;

    const userMessage: Message = { id: Date.now().toString(), role: 'user', text: textToSend };
    setMessages(prev => [...prev, userMessage]);
    if (!retryText) setInput('');
    setIsLoading(true);
    setThinkingSteps([]);
    setStreamingText('');

    try {
      const authHeader = buildAuthHeader();
      const requestBody: any = {
        question: userMessage.text,
        top_k: 8,
        history_turns: 4,
        answer_style: summaryStyle,
        language,
        enable_agent: agentModeEnabled,
        include_reasoning_trace: agentModeEnabled && showReasoningTrace,
        web_search_mode: webSearchMode,
      };
      if (conversationId) requestBody.conversation_id = conversationId;
      if (sourceObjectKey) requestBody.source_object_key = sourceObjectKey;

      const savedProfile = localStorage.getItem('user_profile');
      if (savedProfile) {
        try { requestBody.user_profile = JSON.parse(savedProfile); } catch { /* ignore */ }
      }

      // Use SSE streaming for all queries except file-scoped chat
      const useStream = !sourceObjectKey;
      const endpoint = useStream ? `${API_BASE}/query/stream` : `${API_BASE}/query`;

      const response = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...authHeader },
        body: JSON.stringify(requestBody),
      });

      if (response.status === 503) throw new Error('Chat service temporarily unavailable. Please retry.');
      if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`);

      let data: any;

      if (useStream && response.body) {
        // Read SSE stream line by line
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split('\n');
          buffer = lines.pop() ?? '';
          for (const line of lines) {
            if (!line.startsWith('data:')) continue;
            try {
              const event = JSON.parse(line.slice(5).trim());
              if (event.type === 'thinking') {
                setThinkingSteps(prev => [...prev, { title: event.title, desc: event.desc }]);
              } else if (event.type === 'token') {
                setStreamingText(prev => prev + event.text);
              } else if (event.type === 'status') {
                // status events are informational; no UI action needed
              } else if (event.type === 'result') {
                data = event.data;
              }
            } catch { /* skip malformed line */ }
          }
        }
      } else {
        data = await response.json();
      }

      let assistantMessageId: number | undefined;
      let suggestedQuestions: string[] = [];
      let citations: Citation[] = [];
      let safeNotice: string | undefined;
      let actionCards: ActionCard[] = [];
      let widgets: ChatWidgetData[] = [];
      let reasoningTrace: string[] | undefined;
      let agentIntent: string | undefined;
      let propertyMatches: PropertyMatch[] = [];

      let text = 'Sorry, I could not generate a response.';
      if (typeof data === 'string') {
        text = data;
      } else if (data && typeof data === 'object') {
        if (data.assistant_message_id) assistantMessageId = data.assistant_message_id;
        if (Array.isArray(data.suggested_questions)) suggestedQuestions = data.suggested_questions;
        if (Array.isArray(data.citations)) {
          citations = data.citations.map((c: any) => ({
            title: c?.title || 'Source',
            url: c?.url || c?.source_file || '',
            source_org: c?.source_org,
            last_updated_at: c?.last_updated_at,
          }));
        }
        if (Array.isArray(data.widgets)) widgets = data.widgets;
        if (Array.isArray(data.matches)) propertyMatches = data.matches;
        if (data.safe_notice) safeNotice = data.safe_notice;
        if (Array.isArray(data.reasoning_trace)) reasoningTrace = data.reasoning_trace;
        if (data.agent_intent) agentIntent = data.agent_intent;

        if (Array.isArray(data.action_cards) && data.action_cards.length > 0) {
          actionCards = data.action_cards.map((c: any) => ({
            label: c.label || '',
            prompt: c.prompt || '',
            icon: c.icon,
          }));
        } else if (data.intent || data.agent_intent) {
          actionCards = buildActionCards(data.intent || data.agent_intent, data.coverage);
        }

        if (data.answer) {
          text = typeof data.answer === 'string' ? data.answer : JSON.stringify(data.answer, null, 2);
        } else if (data.response) {
          text = typeof data.response === 'string' ? data.response : JSON.stringify(data.response, null, 2);
        } else if (data.text) {
          text = typeof data.text === 'string' ? data.text : JSON.stringify(data.text, null, 2);
        } else {
          text = JSON.stringify(data, null, 2);
        }

        if (data.conversation_id && !conversationId) setConversationId(data.conversation_id);
      }

      const modelMessage: Message = {
        id: (Date.now() + 1).toString(),
        role: 'model',
        text,
        messageId: assistantMessageId,
        suggestedQuestions,
        citations,
        safeNotice,
        widgets,
        actionCards,
        feedback: null,
        reasoningTrace,
        agentIntent,
        propertyMatches,
      };
      setStreamingText('');
      setMessages(prev => {
        const newMsgs = [...prev, modelMessage];
        if (onSaveChat) setTimeout(() => onSaveChat(newMsgs), 50);
        return newMsgs;
      });
    } catch (error: any) {
      console.error('Error generating response:', error);
      setStreamingText('');
      const isRetryable = error.message.includes('503') || error.message.includes('temporarily unavailable');
      const networkHint = error?.message === 'Failed to fetch'
        ? 'Network request failed. Check API URL/CORS/server reachability.'
        : (error.message || 'Sorry, there was an error processing your request.');
      setMessages(prev => [...prev, {
        id: (Date.now() + 1).toString(),
        role: 'model',
        text: `**Error:** ${networkHint}`,
        isRetryable,
      }]);
    } finally {
      setIsLoading(false);
    }
  };

  function buildActionCards(intent: string, coverage?: string): ActionCard[] {
    const cards: ActionCard[] = [];
    const low = (intent || '').toLowerCase();
    if (low.includes('visa') || low.includes('resident')) {
      cards.push({ label: 'Compare visa types', prompt: 'What are the different types of Dubai visas and their requirements?' });
    }
    if (low.includes('property') || low.includes('investment') || low.includes('real')) {
      cards.push({ label: 'View rental index data', prompt: 'Show me the Dubai rental price index and recent trends.' });
      cards.push({ label: 'Explore DLD statistics', prompt: 'What does the Dubai Land Department data show about current market prices?' });
    }
    if (low.includes('flight') || low.includes('travel')) {
      cards.push({ label: 'Search flights to Dubai', prompt: 'Find available flights to Dubai from major cities.' });
    }
    if (low.includes('location') || low.includes('area') || low.includes('neighbourhood')) {
      cards.push({ label: 'Explore nearby places', prompt: 'What amenities and attractions are near Dubai Marina?' });
    }
    return cards.slice(0, 3);
  }

  return (
    <div className="h-full flex flex-col relative min-w-0 bg-transparent">
        {sourceObjectKey && (
          <div className="flex items-center gap-2 px-8 py-3 bg-indigo-50/50 border-b border-indigo-100/50 text-indigo-700 text-sm font-medium shrink-0">
            <FileText size={16} className="text-indigo-500" />
            <span className="flex-1 truncate">
              Chatting about: <strong className="text-indigo-900">{sourceFilename || sourceObjectKey.split('/').pop()}</strong>
            </span>
            {onClearFileScope && (
              <button
                onClick={onClearFileScope}
                className="p-1.5 hover:bg-white rounded-md text-indigo-400 hover:text-indigo-700 transition-colors shadow-sm border border-transparent hover:border-indigo-200"
                title="Return to general chat"
              >
                <X size={14} strokeWidth={2.5} />
              </button>
            )}
          </div>
        )}

        {messages.length === 0 ? (
          <HomeView onSuggest={(text) => handleSend(undefined, text)} />
        ) : (
          <ChatArea
            messages={messages}
            isLoading={isLoading}
            thinkingSteps={thinkingSteps}
            streamingText={streamingText}
            onRetry={(text) => handleSend(undefined, text)}
            onToggleBookmark={toggleBookmark}
            onSubmitFeedback={submitFeedback}
            onSuggest={(text) => handleSend(undefined, text)}
            conversationKey={conversationId}
          />
        )}

        <ChatInput
          onSendMessage={(text) => handleSend(undefined, text)}
          isLoading={isLoading}
          value={input}
          onChange={setInput}
          summaryStyle={summaryStyle}
          setSummaryStyle={setSummaryStyle}
          agentModeEnabled={agentModeEnabled}
          setAgentModeEnabled={setAgentModeEnabled}
          showReasoningTrace={showReasoningTrace}
          setShowReasoningTrace={setShowReasoningTrace}
          webSearchMode={webSearchMode}
          setWebSearchMode={setWebSearchMode}
          sourceObjectKey={sourceObjectKey}
        />

        {isShareModalOpen && conversationId && (
          <ShareModal conversationId={conversationId} onClose={() => setIsShareModalOpen(false)} />
        )}
    </div>
  );
}
