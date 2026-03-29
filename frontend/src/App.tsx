import { useState, useCallback, useEffect } from 'react';
import { Chatbot } from './components/Chatbot';
import { Auth } from './components/Auth';
import { Sidebar } from './components/Sidebar';
import { HistoryView } from './components/HistoryView';
import { BookmarksView } from './components/BookmarksView';
import { SharedChatView } from './components/SharedChatView';
import { WelcomeModal } from './components/WelcomeModal';
import { MemoryDashboard } from './components/MemoryDashboard';
import { MarketAlertBanner } from './components/MarketAlertBanner';
import { FileUploadView } from './components/FileUploadView';
import { CurrencyCalculator } from './components/CurrencyCalculator';
import type { UserProfile } from './components/WelcomeModal';
import { useTranslation } from 'react-i18next';

type RightPanelType = 'settings' | 'files' | 'history' | 'bookmarks' | 'currency';

const PANEL_LABELS: Record<RightPanelType, string> = {
  settings: 'Settings',
  files: 'Files',
  history: 'History',
  bookmarks: 'Bookmarks',
  currency: '💱 Currency',
};

export default function App() {
  const { t } = useTranslation();
  const [isAuthenticated, setIsAuthenticated] = useState<boolean | null>(null);
  const [isSidebarCollapsed, setIsSidebarCollapsed] = useState(false);
  const [isSharedView, setIsSharedView] = useState(false);
  const [sharedChatId, setSharedChatId] = useState<string | null>(null);
  const [rightPanel, setRightPanel] = useState<RightPanelType | null>('settings');
  const [activeChatMessages, setActiveChatMessages] = useState<any[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [history, setHistory] = useState<any[]>([]);
  const [bookmarks, setBookmarks] = useState<any[]>([]);
  const [showWelcomeModal, setShowWelcomeModal] = useState(false);
  const [showPersonalizationIntro, setShowPersonalizationIntro] = useState(false);
  const [profileVersion, setProfileVersion] = useState(0);
  const [externalPrompt, setExternalPrompt] = useState<string | null>(null);
  const [language, setLanguage] = useState<string>(localStorage.getItem('language_preference') || 'en');
  const [activeFileKey, setActiveFileKey] = useState<string | null>(null);
  const [activeFilename, setActiveFilename] = useState<string | null>(null);

  const togglePanel = useCallback((panel: RightPanelType) => {
    setRightPanel(prev => prev === panel ? null : panel);
  }, []);

  const handleChatAboutFile = useCallback((key: string, filename: string) => {
    setActiveFileKey(key);
    setActiveFilename(filename);
    setRightPanel(null);
    handleNewChat();
  }, []);

  const fetchHistory = useCallback(async (token: string) => {
    try {
      const response = await fetch(`${import.meta.env.VITE_API_BASE_URL}/history/conversations`, {
        headers: { 'Authorization': `Bearer ${token}` }
      });
      if (response.ok) {
        const data = await response.json();
        const conversationsArray = Array.isArray(data) ? data : (data.conversations || []);
        setHistory(conversationsArray.map((item: any) => ({
          id: item.conversation_id || item.id,
          title: item.title || item.first_question || 'New Conversation',
          date: item.updated_at ? new Date(item.updated_at).toLocaleDateString() : 'Just now',
          messages: []
        })));
      }
    } catch (e) { console.error('Failed to load history', e); }
  }, []);

  const fetchBookmarks = useCallback(async (token: string) => {
    try {
      const response = await fetch(`${import.meta.env.VITE_API_BASE_URL}/bookmarks`, {
        headers: { 'Authorization': `Bearer ${token}` }
      });
      if (response.ok) {
        const data = await response.json();
        const bookmarksArray = Array.isArray(data) ? data : (data.bookmarks || []);
        setBookmarks(bookmarksArray.map((item: any) => ({
          id: item.id.toString(),
          title: item.title,
          category: 'Saved',
          content: item.answer,
          date: new Date(item.created_at || new Date()).toLocaleDateString(),
          conversationId: item.conversation_id
        })));
      }
    } catch (e) { console.error('Failed to load bookmarks', e); }
  }, []);

  const handleSelectHistory = useCallback(async (id: string) => {
    const token = localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
    if (!token) return;
    try {
      const response = await fetch(`${import.meta.env.VITE_API_BASE_URL}/history/conversations/${id}/messages`, {
        headers: { 'Authorization': `Bearer ${token}` }
      });
      if (response.ok) {
        const data = await response.json();
        const messagesArray = Array.isArray(data) ? data : (data.messages || []);
        const loadedMessages = messagesArray.map((msg: any) => ({
          id: msg.id.toString(),
          role: msg.role === 'assistant' ? 'model' : 'user',
          text: msg.content,
          messageId: msg.id,
          suggestedQuestions: msg.suggested_questions || [],
        }));
        setActiveChatMessages(loadedMessages);
        setActiveConversationId(id);
        setRightPanel(null);
      }
    } catch (e) { console.error('Failed to load conversation messages', e); }
  }, []);

  const handleSaveChat = useCallback((_messages: any[]) => {
    const token = localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
    if (token) fetchHistory(token);
  }, [fetchHistory]);

  const handleNewChat = useCallback(() => {
    setActiveChatMessages([]);
    setActiveConversationId(null);
    setHistory(prev => {
      const hasPlaceholder = prev.some(item => item.id.startsWith('local-new-chat'));
      if (hasPlaceholder) return prev;
      return [
        {
          id: `local-new-chat-${Date.now()}`,
          title: 'New Chat',
          date: new Date().toLocaleDateString(),
          messages: []
        },
        ...prev
      ];
    });
  }, []);

  const handleRenameHistory = useCallback(async (id: string, newTitle: string) => {
    const token = localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
    if (!token) return;
    try {
      const response = await fetch(`${import.meta.env.VITE_API_BASE_URL}/history/conversations/${id}`, {
        method: 'PATCH',
        headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: newTitle }),
      });
      if (response.ok) {
        setHistory(prev => prev.map(item => item.id === id ? { ...item, title: newTitle } : item));
      }
    } catch (e) { console.error('Failed to rename conversation', e); }
  }, []);

  const handleDeleteHistory = useCallback(async (id: string) => {
    const token = localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
    if (!token) return;
    try {
      const response = await fetch(`${import.meta.env.VITE_API_BASE_URL}/history/conversations/${id}`, {
        method: 'DELETE',
        headers: { 'Authorization': `Bearer ${token}` },
      });
      if (response.ok) {
        setHistory(prev => prev.filter(item => item.id !== id));
        if (activeConversationId === id) {
          setActiveChatMessages([]);
          setActiveConversationId(null);
        }
      }
    } catch (e) { console.error('Failed to delete conversation', e); }
  }, [activeConversationId]);

  const handleToggleBookmark = useCallback(() => {
    const token = localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
    if (token) fetchBookmarks(token);
  }, [fetchBookmarks]);

  const handleLogout = useCallback(async () => {
    try {
      const token = localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
      if (token) {
        await fetch(`${import.meta.env.VITE_API_BASE_URL}/auth/logout`, {
          method: 'POST',
          headers: { 'Authorization': `Bearer ${token}` }
        });
      }
    } catch (error) { console.error('Logout request failed:', error); } finally {
      setIsAuthenticated(false);
      localStorage.removeItem('access_token');
      localStorage.removeItem('user');
      sessionStorage.removeItem('access_token');
      sessionStorage.removeItem('user');
    }
  }, []);

  useEffect(() => {
    const path = window.location.pathname;
    if (path.startsWith('/shared-chat/')) {
      const shareId = path.split('/shared-chat/')[1];
      if (shareId) {
        setSharedChatId(shareId);
        setIsSharedView(true);
        setIsAuthenticated(true);
        return;
      }
    }

    const verifyToken = async () => {
      const token = localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
      if (!token) { setIsAuthenticated(false); return; }
      try {
        const response = await fetch(`${import.meta.env.VITE_API_BASE_URL}/auth/me`, {
          headers: { 'Authorization': `Bearer ${token}` }
        });
        if (response.status === 401) handleLogout();
        else if (response.ok) setIsAuthenticated(true);
        else setIsAuthenticated(false);
      } catch { setIsAuthenticated(false); }
    };
    verifyToken();
  }, [handleLogout]);

  useEffect(() => {
    if (isAuthenticated) {
      const token = localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
      if (token) {
        fetchHistory(token);
        fetchBookmarks(token);
        fetch(`${import.meta.env.VITE_API_BASE_URL}/profile`, {
          headers: { 'Authorization': `Bearer ${token}` },
        })
          .then((r) => (r.ok ? r.json() : null))
          .then((data) => {
            const locallyCompleted = !!localStorage.getItem('has_completed_onboarding');
            if (data?.onboarding_completed) {
              localStorage.setItem('has_completed_onboarding', 'true');
            } else if (!locallyCompleted) {
              setShowPersonalizationIntro(true);
            }
          })
          .catch(() => {
            const onboarded = localStorage.getItem('has_completed_onboarding');
            if (!onboarded) setShowPersonalizationIntro(true);
          });
      }
      const savedLang = localStorage.getItem('language_preference');
      if (savedLang) setLanguage(savedLang);
    }
  }, [isAuthenticated, fetchHistory, fetchBookmarks]);

  useEffect(() => {
    const originalFetch = window.fetch.bind(window);
    window.fetch = async (...args) => {
      const response = await originalFetch(...args);
      if (response.status === 401) {
        const clone = response.clone();
        try {
          const data = await clone.json();
          if (data?.detail === 'Invalid or expired token' || data?.detail === 'Could not validate credentials') handleLogout();
        } catch { /**/ }
      }
      return response;
    };
    return () => { window.fetch = originalFetch; };
  }, [handleLogout]);

  if (isAuthenticated === null) {
    return (
      <div className="min-h-screen w-full flex flex-col items-center justify-center bg-zinc-50 font-sans gap-4">
        <div className="w-10 h-10 border-4 border-indigo-200 border-t-indigo-600 rounded-full animate-spin"></div>
        <p className="text-zinc-500 font-medium animate-pulse">{t('common.verifying')}</p>
      </div>
    );
  }

  if (!isAuthenticated) return <Auth onLogin={() => setIsAuthenticated(true)} />;

  if (isSharedView && sharedChatId) return <SharedChatView shareId={sharedChatId} />;

  const renderRightPanel = () => {
    if (!rightPanel) return null;
    return (
      <div className="w-[380px] shrink-0 bg-white border-l border-gray-100 flex flex-col h-full shadow-sm overflow-hidden">
        <div className="p-4 border-b border-gray-100 flex items-center justify-between bg-gray-50/50 shrink-0">
          <h3 className="text-sm font-semibold text-gray-800">{PANEL_LABELS[rightPanel]}</h3>
          <button
            onClick={() => setRightPanel(null)}
            className="p-1 hover:bg-gray-200 rounded-md text-gray-400 hover:text-gray-600 transition-colors text-base leading-none"
          >
            ✕
          </button>
        </div>
        <div className="flex-1 overflow-y-auto overflow-x-hidden">
          {rightPanel === 'settings' && (
            <MemoryDashboard key={profileVersion} minimal={true} onDelete={() => { setShowWelcomeModal(true); }} />
          )}
          {rightPanel === 'files' && (
            <FileUploadView onChatAboutFile={handleChatAboutFile} compact />
          )}
          {rightPanel === 'history' && (
            <HistoryView history={history} onSelectHistory={handleSelectHistory} compact />
          )}
          {rightPanel === 'bookmarks' && (
            <BookmarksView bookmarks={bookmarks} onSelectBookmark={handleSelectHistory} compact />
          )}
          {rightPanel === 'currency' && (
            <CurrencyCalculator compact />
          )}
        </div>
      </div>
    );
  };

  return (
    <div className="flex bg-[#F5F5F7] h-screen w-full overflow-hidden font-sans">
      <Sidebar
        isCollapsed={isSidebarCollapsed}
        onToggle={() => setIsSidebarCollapsed(!isSidebarCollapsed)}
        onSelectHistory={handleSelectHistory}
        onSelectBookmark={() => togglePanel('bookmarks')}
        history={history}
        bookmarks={bookmarks}
        onLogout={handleLogout}
        onRenameHistory={handleRenameHistory}
        onDeleteHistory={handleDeleteHistory}
        currentView={rightPanel || 'dashboard'}
        onNavigate={(view) => {
          if (view === 'dashboard') {
            handleNewChat();
            setRightPanel(null);
          } else if (view === 'history' || view === 'bookmarks') {
            togglePanel(view as RightPanelType);
          }
        }}
      />

      <div className="flex-1 flex flex-col min-w-0 overflow-hidden relative shadow-sm rounded-l-2xl bg-gradient-to-br from-white via-indigo-50/10 to-white">
        {/* Top Header */}
        <div className="absolute top-0 w-full px-8 py-5 flex items-center justify-between z-20 pointer-events-none">
          <div className="flex items-center gap-2 pointer-events-auto">
            <h1 className="text-2xl font-bold bg-clip-text text-transparent bg-gradient-to-r from-indigo-800 to-indigo-600 tracking-tight">Dubai Assistant</h1>
          </div>
          <div className="flex items-center gap-3 pointer-events-auto">
            {(['files', 'history', 'bookmarks', 'currency', 'settings'] as RightPanelType[]).map((panel) => (
              <button
                key={panel}
                onClick={() => togglePanel(panel)}
                className={`text-sm font-medium px-4 py-2 hover:bg-black/5 rounded-full transition-colors ${rightPanel === panel ? 'bg-black/5 text-gray-900' : 'text-gray-600'}`}
              >
                {PANEL_LABELS[panel]}
              </button>
            ))}
          </div>
        </div>

        {/* Main content: chat + right panel side by side */}
        <div className="flex-1 relative pt-16 h-full flex overflow-hidden">
          <div className="flex-1 min-w-0 h-full overflow-hidden">
            <Chatbot
              isCollapsed={false}
              onToggle={() => { }}
              width={window.innerWidth}
              onSaveChat={handleSaveChat}
              onNewChat={handleNewChat}
              onToggleBookmark={handleToggleBookmark}
              initialMessages={activeChatMessages}
              activeConversationId={activeConversationId}
              externalPrompt={externalPrompt}
              onExternalPromptProcessed={() => setExternalPrompt(null)}
              language={language}
              sourceObjectKey={activeFileKey}
              sourceFilename={activeFilename}
              onClearFileScope={() => { setActiveFileKey(null); setActiveFilename(null); handleNewChat(); }}
            />
          </div>
          {renderRightPanel()}
        </div>
      </div>

      {showPersonalizationIntro && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm">
          <div className="bg-white rounded-2xl shadow-2xl w-full max-w-md mx-4 p-8 flex flex-col items-center gap-6">
            <div className="w-14 h-14 rounded-full bg-indigo-100 flex items-center justify-center">
              <svg className="w-7 h-7 text-indigo-600" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                <path strokeLinecap="round" strokeLinejoin="round" d="M5.121 17.804A4 4 0 015 16V8a4 4 0 014-4h6a4 4 0 014 4v8a4 4 0 01-.121 1.804M9 12h6m-3-3v6" />
              </svg>
            </div>
            <div className="text-center">
              <h2 className="text-xl font-semibold text-gray-900 mb-2">Personalize Your Experience</h2>
              <p className="text-gray-500 text-sm leading-relaxed">
                We'd like to tailor our assistant to your needs. Answer a few quick questions so we can provide you with the most relevant insights and recommendations.
              </p>
            </div>
            <div className="flex gap-3 w-full">
              <button
                onClick={() => {
                  setShowPersonalizationIntro(false);
                  localStorage.setItem('has_completed_onboarding', 'true');
                  const token = localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
                  if (token) {
                    fetch(`${import.meta.env.VITE_API_BASE_URL}/profile`, {
                      method: 'PATCH',
                      headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${token}` },
                      body: JSON.stringify({ onboarding_completed: true }),
                    }).catch(() => { /* best-effort */ });
                  }
                }}
                className="flex-1 py-2.5 rounded-xl border border-gray-200 text-gray-600 text-sm font-medium hover:bg-gray-50 transition-colors"
              >
                Skip for now
              </button>
              <button
                onClick={() => {
                  setShowPersonalizationIntro(false);
                  setShowWelcomeModal(true);
                }}
                className="flex-1 py-2.5 rounded-xl bg-indigo-600 text-white text-sm font-medium hover:bg-indigo-700 transition-colors"
              >
                Let's go
              </button>
            </div>
          </div>
        </div>
      )}

      {showWelcomeModal && (
        <WelcomeModal
          onSelect={(_option: string, profile: UserProfile) => {
            localStorage.setItem('has_completed_onboarding', 'true');
            const token = localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
            if (token) {
              fetch(`${import.meta.env.VITE_API_BASE_URL}/profile`, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${token}` },
                body: JSON.stringify({ onboarding_completed: true }),
              }).catch(() => { /* best-effort */ });
            }
            if (profile.language_preference) setLanguage(profile.language_preference);
            setShowWelcomeModal(false);
            setProfileVersion(v => v + 1);
            // Profile is already saved to DB by WelcomeModal via POST /users/preferences.
            // The backend loads it automatically on every query — no chat message needed.
          }}
        />
      )}

      {/* Proactive market alert toast */}
      <MarketAlertBanner />

    </div>
  );
}
