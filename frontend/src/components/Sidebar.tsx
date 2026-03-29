import { useState, useRef, useEffect } from 'react';
import {
  Plus, Search, Home, MessageSquare, ChevronDown, ChevronRight,
  Bookmark, MoreHorizontal, PanelLeftClose, PanelLeftOpen,
  LogOut, Sparkles, Clock, Pencil, Trash2, Check, X
} from 'lucide-react';
import { useTranslation } from 'react-i18next';

interface SidebarProps {
  isCollapsed: boolean;
  onToggle: () => void;
  onSelectHistory: (id: string) => void;
  onSelectBookmark: (id: string) => void;
  history: Array<{ id: string; title: string; date: string }>;
  bookmarks: Array<{ id: string; title: string; category: string }>;
  onLogout: () => void;
  onRenameHistory?: (id: string, newTitle: string) => void;
  onDeleteHistory?: (id: string) => void;
  currentView?: string;
  onNavigate?: (view: string) => void;
}

// ── Design tokens ────────────────────────────────────
const T = {
  bg:        '#171717',
  bgHover:   '#202020',
  bgActive:  '#242424',
  border:    '#2a2a2a',
  textHigh:  '#e8e8e8',
  textMid:   '#888',
  textLow:   '#4a4a4a',
  accent:    '#6366f1',
};

export function Sidebar({
  isCollapsed, onToggle, onSelectHistory, onSelectBookmark,
  history, bookmarks, onLogout, onRenameHistory, onDeleteHistory,
  currentView = 'dashboard', onNavigate
}: SidebarProps) {
  const { t } = useTranslation();
  const [isHistoryOpen, setIsHistoryOpen]     = useState(true);
  const [isBookmarksOpen, setIsBookmarksOpen] = useState(true);
  const [openMenuId, setOpenMenuId]           = useState<string | null>(null);
  const [editingId, setEditingId]             = useState<string | null>(null);
  const [editValue, setEditValue]             = useState('');
  const editInputRef = useRef<HTMLInputElement>(null);
  const menuRef      = useRef<HTMLDivElement>(null);

  // Close dropdown on outside click
  useEffect(() => {
    if (!openMenuId) return;
    const handler = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setOpenMenuId(null);
      }
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [openMenuId]);

  // Focus input when editing starts
  useEffect(() => {
    if (editingId) editInputRef.current?.focus();
  }, [editingId]);

  const startRename = (item: { id: string; title: string }) => {
    setOpenMenuId(null);
    setEditingId(item.id);
    setEditValue(item.title);
  };

  const commitRename = (id: string) => {
    const trimmed = editValue.trim();
    if (trimmed) onRenameHistory?.(id, trimmed);
    setEditingId(null);
  };

  const cancelRename = () => setEditingId(null);

  const storedUser = localStorage.getItem('user') || sessionStorage.getItem('user');
  let displayName   = 'User';
  let displayInitial = 'U';
  if (storedUser) {
    try {
      const parsed  = JSON.parse(storedUser);
      displayName   = parsed?.full_name || parsed?.name || parsed?.username || parsed?.email || 'User';
      displayInitial = displayName.charAt(0).toUpperCase();
    } catch { /* noop */ }
  }

  // ── Collapsed ────────────────────────────────────
  if (isCollapsed) {
    return (
      <div style={{ background: T.bg, borderRight: `1px solid ${T.border}` }}
        className="w-14 flex flex-col h-full shrink-0 items-center py-4 gap-1">
        <button onClick={onToggle} style={{ color: T.textLow }}
          className="w-8 h-8 flex items-center justify-center rounded-lg hover:bg-[#222] hover:text-[#aaa] transition-all mb-4">
          <PanelLeftOpen size={17} />
        </button>
        {[
          { view: 'dashboard', icon: <Home size={17} />,     label: 'Home' },
          { view: 'history',   icon: <Clock size={17} />,    label: 'History' },
          { view: 'bookmarks', icon: <Bookmark size={17} />, label: 'Bookmarks' },
        ].map(({ view, icon, label }) => (
          <button key={view} onClick={() => onNavigate?.(view)} title={label}
            style={{
              color:      currentView === view ? T.textHigh : T.textLow,
              background: currentView === view ? T.bgActive : 'transparent',
            }}
            className="w-9 h-9 flex items-center justify-center rounded-lg hover:bg-[#222] transition-all">
            {icon}
          </button>
        ))}
        <div className="mt-auto">
          <button onClick={onLogout} title={t('common.logout')} style={{ color: T.textLow }}
            className="w-9 h-9 flex items-center justify-center rounded-lg hover:text-red-400 hover:bg-[#2a1515] transition-all">
            <LogOut size={15} />
          </button>
        </div>
      </div>
    );
  }

  // ── Expanded ─────────────────────────────────────
  return (
    <div style={{ background: T.bg, borderRight: `1px solid ${T.border}` }}
      className="w-[260px] flex flex-col h-full shrink-0 text-sm select-none">

      {/* ── Brand ── */}
      <div className="flex items-center justify-between px-4 pt-5 pb-3">
        <div className="flex items-center gap-2">
          <div style={{ background: T.accent }} className="w-[26px] h-[26px] rounded-md flex items-center justify-center flex-shrink-0">
            <Sparkles size={13} className="text-white" strokeWidth={2} />
          </div>
          <span style={{ color: T.textHigh }} className="font-semibold text-[14px] tracking-tight">Dubai AI</span>
        </div>
        <button onClick={onToggle} title="Collapse"
          style={{ color: T.textLow }}
          className="w-7 h-7 flex items-center justify-center rounded-md hover:bg-[#222] hover:text-[#aaa] transition-all">
          <PanelLeftClose size={15} />
        </button>
      </div>

      {/* ── New Chat ── */}
      <div className="px-3 mb-3">
        <button onClick={() => onNavigate?.('dashboard')}
          style={{ background: T.bgHover, color: T.textHigh, border: `1px solid ${T.border}` }}
          className="w-full flex items-center gap-2 px-3 py-[8px] rounded-lg font-medium text-[13px] hover:bg-[#2a2a2a] transition-colors">
          <Plus size={15} strokeWidth={2.5} style={{ color: T.textMid }} />
          New Chat
        </button>
      </div>

      {/* ── Search ── */}
      <div className="px-3 mb-2">
        <div className="relative">
          <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2" style={{ color: T.textLow }} />
          <input type="text" placeholder="Search…"
            style={{
              background:  '#1e1e1e',
              border:      `1px solid ${T.border}`,
              color:       T.textHigh,
            }}
            className="w-full rounded-lg pl-8 pr-3 py-[7px] text-[13px] focus:outline-none focus:border-[#444] transition-colors placeholder:text-[#3a3a3a]"
          />
        </div>
      </div>

      {/* ── Scrollable body ── */}
      <div className="flex-1 overflow-y-auto py-2 scrollbar-thin scrollbar-thumb-[#282828] scrollbar-track-transparent">

        {/* Primary nav */}
        <nav className="px-2 mb-4">
          {[
            { view: 'dashboard', icon: <Home size={15} />,     label: 'Home' },
            { view: 'history',   icon: <Clock size={15} />,    label: 'History' },
            { view: 'bookmarks', icon: <Bookmark size={15} />, label: 'Bookmarks' },
          ].map(({ view, icon, label }) => {
            const active = currentView === view;
            return (
              <button key={view} onClick={() => onNavigate?.(view)}
                style={{
                  color:      active ? T.textHigh : T.textMid,
                  background: active ? T.bgActive : 'transparent',
                  borderLeft: active ? `2px solid ${T.accent}` : '2px solid transparent',
                }}
                className="w-full flex items-center gap-2.5 px-2.5 py-[7px] rounded-lg text-[13px] font-medium hover:bg-[#222] transition-all mb-0.5">
                {icon}
                {label}
              </button>
            );
          })}
        </nav>

        {/* ── Recent chats ── */}
        <div className="px-3 mb-1">
          <button onClick={() => setIsHistoryOpen(v => !v)}
            style={{ color: T.textLow }}
            className="flex items-center gap-1 text-[11px] font-medium hover:text-[#888] transition-colors mb-1.5 uppercase tracking-widest">
            {isHistoryOpen ? <ChevronDown size={11} /> : <ChevronRight size={11} />}
            Recent
          </button>

          {isHistoryOpen && (
            <div>
              {history.length === 0
                ? <p style={{ color: T.textLow }} className="text-[12px] px-1 py-1">No conversations yet</p>
                : <>
                    {history.slice(0, 5).map(item => (
                      <div key={item.id} className="relative mb-0.5">
                        {editingId === item.id ? (
                          /* ── Inline rename input ── */
                          <div className="flex items-center gap-1 px-1.5 py-[5px]">
                            <input
                              ref={editInputRef}
                              value={editValue}
                              onChange={e => setEditValue(e.target.value)}
                              onKeyDown={e => {
                                if (e.key === 'Enter') commitRename(item.id);
                                if (e.key === 'Escape') cancelRename();
                              }}
                              style={{ background: '#1e1e1e', border: `1px solid ${T.border}`, color: T.textHigh }}
                              className="flex-1 text-[13px] rounded px-2 py-[4px] outline-none focus:border-[#6366f1]"
                            />
                            <button onClick={() => commitRename(item.id)} style={{ color: '#6366f1' }}
                              className="p-1 rounded hover:bg-[#222] transition-all">
                              <Check size={13} />
                            </button>
                            <button onClick={cancelRename} style={{ color: T.textLow }}
                              className="p-1 rounded hover:bg-[#222] transition-all">
                              <X size={13} />
                            </button>
                          </div>
                        ) : (
                          /* ── Normal row ── */
                          <button onClick={() => onSelectHistory(item.id)}
                            className="w-full text-left flex items-center gap-2 px-1.5 py-[7px] rounded-lg hover:bg-[#222] group transition-all">
                            <MessageSquare size={13} className="shrink-0" style={{ color: T.textLow }} />
                            <span className="flex-1 text-[13px] truncate" style={{ color: T.textMid }}>
                              {item.title}
                            </span>
                            <div
                              role="button"
                              tabIndex={0}
                              onClick={e => { e.stopPropagation(); setOpenMenuId(openMenuId === item.id ? null : item.id); }}
                              onKeyDown={e => e.key === 'Enter' && setOpenMenuId(openMenuId === item.id ? null : item.id)}
                              style={{ color: T.textLow }}
                              className="shrink-0 opacity-0 group-hover:opacity-100 p-0.5 rounded hover:bg-[#333] transition-all cursor-pointer">
                              <MoreHorizontal size={13} />
                            </div>
                          </button>
                        )}

                        {/* ── Dropdown menu ── */}
                        {openMenuId === item.id && (
                          <div ref={menuRef}
                            style={{ background: '#1e1e1e', border: `1px solid ${T.border}` }}
                            className="absolute right-0 top-full mt-0.5 z-50 rounded-lg shadow-xl w-36 py-1 overflow-hidden">
                            <button
                              onClick={() => startRename(item)}
                              style={{ color: T.textHigh }}
                              className="w-full flex items-center gap-2 px-3 py-[7px] text-[13px] hover:bg-[#2a2a2a] transition-colors">
                              <Pencil size={12} style={{ color: T.textMid }} />
                              Rename
                            </button>
                            <button
                              onClick={() => { setOpenMenuId(null); onDeleteHistory?.(item.id); }}
                              className="w-full flex items-center gap-2 px-3 py-[7px] text-[13px] text-red-400 hover:bg-[#2a1515] transition-colors">
                              <Trash2 size={12} />
                              Delete
                            </button>
                          </div>
                        )}
                      </div>
                    ))}
                    <button onClick={() => onNavigate?.('history')}
                      style={{ color: T.textLow }}
                      className="w-full text-left px-1.5 py-[5px] text-[12px] hover:text-[#888] transition-colors mt-0.5">
                      View all →
                    </button>
                  </>
              }
            </div>
          )}
        </div>

        {/* Divider */}
        <div style={{ borderTop: `1px solid ${T.border}` }} className="mx-3 my-3" />

        {/* ── Bookmarks ── */}
        <div className="px-3">
          <button onClick={() => setIsBookmarksOpen(v => !v)}
            style={{ color: T.textLow }}
            className="flex items-center gap-1 text-[11px] font-medium hover:text-[#888] transition-colors mb-1.5 uppercase tracking-widest">
            {isBookmarksOpen ? <ChevronDown size={11} /> : <ChevronRight size={11} />}
            Bookmarks
          </button>

          {isBookmarksOpen && (
            <div>
              {bookmarks.length === 0
                ? <p style={{ color: T.textLow }} className="text-[12px] px-1 py-1">No bookmarks yet</p>
                : <>
                    {bookmarks.slice(0, 5).map(item => (
                      <button key={item.id} onClick={() => onSelectBookmark(item.id)}
                        className="w-full text-left flex items-center gap-2 px-1.5 py-[7px] rounded-lg hover:bg-[#222] group transition-all mb-0.5">
                        <Bookmark size={13} className="shrink-0" style={{ color: T.textLow }} />
                        <span className="flex-1 text-[13px] truncate" style={{ color: T.textMid }}>
                          {item.title}
                        </span>
                        <MoreHorizontal size={13} style={{ color: T.textLow }}
                          className="shrink-0 opacity-0 group-hover:opacity-100 transition-all" />
                      </button>
                    ))}
                    <button onClick={() => onNavigate?.('bookmarks')}
                      style={{ color: T.textLow }}
                      className="w-full text-left px-1.5 py-[5px] text-[12px] hover:text-[#888] transition-colors mt-0.5">
                      View all →
                    </button>
                  </>
              }
            </div>
          )}
        </div>
      </div>

      {/* ── User footer ── */}
      <div style={{ borderTop: `1px solid ${T.border}` }} className="px-3 py-3">
        <div className="flex items-center gap-2.5 px-2 py-2 rounded-lg hover:bg-[#222] group transition-all cursor-pointer">
          {/* Avatar */}
          <div style={{ background: T.accent }} className="w-7 h-7 rounded-full flex items-center justify-center shrink-0 text-[12px] font-semibold text-white">
            {displayInitial}
          </div>
          <div className="flex flex-col flex-1 min-w-0">
            <span style={{ color: T.textHigh }} className="text-[13px] font-medium truncate leading-tight">
              {displayName}
            </span>
            <span style={{ color: T.textLow }} className="text-[11px] leading-tight">Settings & Profile</span>
          </div>
          <button onClick={onLogout} title="Sign out"
            style={{ color: T.textLow }}
            className="w-6 h-6 flex items-center justify-center rounded-md hover:text-red-400 hover:bg-[#2a1515] transition-all">
            <LogOut size={13} />
          </button>
        </div>
      </div>
    </div>
  );
}
