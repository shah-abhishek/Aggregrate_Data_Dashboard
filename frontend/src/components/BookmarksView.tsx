import React, { useState } from 'react';
import { Bookmark, Hash, Search, ExternalLink, Trash2, CheckSquare, Square, MessageSquare, ListChecks } from 'lucide-react';
import { useTranslation } from 'react-i18next';

interface BookmarkItem {
  id: string;
  title: string;
  category: string;
  date: string;
  content: string;
  conversationId?: string;
}

interface BookmarksViewProps {
  bookmarks: BookmarkItem[];
  onSelectBookmark?: (id: string) => void;
  compact?: boolean;
}

function parseSteps(content: string): string[] | null {
  const lines = content.split('\n').map(l => l.trim()).filter(Boolean);
  const stepLines = lines.filter(l => /^(\d+[\.\):]|\-|\*|•)\s/.test(l));
  if (stepLines.length >= 2 && stepLines.length / lines.length >= 0.5) {
    return stepLines.map(l => l.replace(/^(\d+[\.\):]|\-|\*|•)\s+/, ''));
  }
  return null;
}

function ChecklistCard({ item, onOpen }: { item: BookmarkItem; onOpen?: () => void }) {
  const { t } = useTranslation();
  const steps = parseSteps(item.content);
  const [checked, setChecked] = useState<boolean[]>(steps ? steps.map(() => false) : []);
  const completedCount = checked.filter(Boolean).length;

  return (
    <div className="bg-white rounded-xl border border-gray-100 shadow-sm overflow-hidden group hover:shadow-md transition-all">
      <div className="p-5">
        <div className="flex items-start justify-between mb-3">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-lg bg-indigo-50 flex items-center justify-center text-indigo-600 shrink-0">
              {steps ? <ListChecks size={18} /> : <Hash size={18} />}
            </div>
            <div>
              <h3 className="font-semibold text-gray-900 text-sm leading-tight">{item.title}</h3>
              <span className="text-[10px] font-bold text-indigo-500 uppercase tracking-wider">{item.category}</span>
            </div>
          </div>
          <div className="flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
            <button className="p-1.5 text-gray-400 hover:text-red-500 rounded-md hover:bg-gray-50 transition-colors">
              <Trash2 size={14} />
            </button>
          </div>
        </div>

        {steps ? (
          <>
            <div className="mb-3">
              <div className="flex items-center justify-between mb-2">
                <span className="text-xs font-semibold text-gray-500">{t('bookmarks.steps_label')}</span>
                <span className="text-xs font-medium text-indigo-600">{completedCount}/{steps.length} {t('bookmarks.done_progress')}</span>
              </div>
              <div className="w-full h-1.5 bg-gray-100 rounded-full overflow-hidden mb-3">
                <div
                  className="h-full bg-indigo-500 rounded-full transition-all duration-300"
                  style={{ width: `${steps.length > 0 ? (completedCount / steps.length) * 100 : 0}%` }}
                />
              </div>
              <div className="space-y-2 max-h-40 overflow-y-auto">
                {steps.map((step, i) => (
                  <button
                    key={i}
                    onClick={() => setChecked(prev => { const n = [...prev]; n[i] = !n[i]; return n; })}
                    className="flex items-start gap-2.5 text-left w-full group/step"
                  >
                    {checked[i]
                      ? <CheckSquare size={15} className="text-indigo-600 shrink-0 mt-0.5" />
                      : <Square size={15} className="text-gray-300 shrink-0 mt-0.5 group-hover/step:text-indigo-400 transition-colors" />
                    }
                    <span className={`text-xs leading-relaxed ${checked[i] ? 'line-through text-gray-400' : 'text-gray-700'}`}>{step}</span>
                  </button>
                ))}
              </div>
            </div>
          </>
        ) : (
          <p className="text-sm text-gray-600 leading-relaxed mb-3 line-clamp-4">{item.content}</p>
        )}

        <div className="flex items-center justify-between pt-3 border-t border-gray-50">
          <span className="text-xs text-gray-400">{t('bookmarks.saved_on')} {item.date}</span>
          {item.conversationId && onOpen && (
            <button onClick={onOpen} className="flex items-center gap-1 text-xs font-semibold text-indigo-600 hover:text-indigo-800 transition-colors">
              <MessageSquare size={12} /> {t('bookmarks.view_chat')}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

export function BookmarksView({ bookmarks, onSelectBookmark, compact }: BookmarksViewProps) {
  const { t } = useTranslation();
  const [search, setSearch] = useState('');
  const [activeCategory, setActiveCategory] = useState(t('bookmarks.category_all'));
  const allLabel = t('bookmarks.category_all');
  const categories = [allLabel, ...Array.from(new Set(bookmarks.map(b => b.category)))];

  const filtered = bookmarks.filter(b => {
    const matchesCat = activeCategory === allLabel || b.category === activeCategory;
    const matchesSearch = !search || b.title.toLowerCase().includes(search.toLowerCase()) || b.content.toLowerCase().includes(search.toLowerCase());
    return matchesCat && matchesSearch;
  });

  if (compact) {
    return (
      <div className="flex flex-col h-full bg-gray-50">
        <div className="p-3 border-b border-gray-100 bg-white space-y-2">
          <div className="relative">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" size={14} />
            <input
              type="text"
              value={search}
              onChange={e => setSearch(e.target.value)}
              placeholder={t('bookmarks.search_placeholder')}
              className="w-full pl-9 pr-3 py-1.5 bg-gray-50 border border-gray-200 rounded-lg text-sm focus:ring-2 focus:ring-indigo-500 focus:outline-none"
            />
          </div>
          <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5">
            {categories.map(cat => (
              <button
                key={cat}
                onClick={() => setActiveCategory(cat)}
                className={`px-3 py-1 rounded-full text-xs font-medium whitespace-nowrap transition-colors shrink-0 ${activeCategory === cat ? 'bg-indigo-600 text-white' : 'bg-gray-100 text-gray-600 hover:bg-gray-200'}`}
              >
                {cat}
              </button>
            ))}
          </div>
        </div>
        <div className="flex-1 overflow-y-auto p-3 space-y-2">
          {filtered.length === 0 ? (
            <div className="text-center py-10">
              <Bookmark size={24} className="text-gray-300 mx-auto mb-2" />
              <p className="text-gray-400 text-sm">{t('bookmarks.empty')}</p>
            </div>
          ) : (
            filtered.map(item => (
              <ChecklistCard
                key={item.id}
                item={item}
                onOpen={item.conversationId && onSelectBookmark ? () => onSelectBookmark(item.conversationId!) : undefined}
              />
            ))
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="flex-1 overflow-y-auto bg-gray-50 p-8">
      <div className="max-w-5xl mx-auto space-y-6">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div>
            <h1 className="text-3xl font-bold text-gray-900">{t('bookmarks.title')}</h1>
            <p className="text-gray-500 mt-1 text-sm">{t('bookmarks.subtitle')}</p>
          </div>
          <div className="relative">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" size={15} />
            <input
              type="text"
              value={search}
              onChange={e => setSearch(e.target.value)}
              placeholder={t('bookmarks.search_placeholder')}
              className="pl-9 pr-4 py-2 bg-white border border-gray-200 rounded-lg text-sm focus:ring-2 focus:ring-indigo-500 focus:outline-none w-56"
            />
          </div>
        </div>

        <div className="flex items-center gap-2 overflow-x-auto pb-1">
          {categories.map(cat => (
            <button
              key={cat}
              onClick={() => setActiveCategory(cat)}
              className={`px-4 py-1.5 rounded-full text-sm font-medium whitespace-nowrap transition-colors ${activeCategory === cat
                ? 'bg-indigo-600 text-white'
                : 'bg-white text-gray-600 border border-gray-200 hover:border-indigo-300'}`}
            >
              {cat}
            </button>
          ))}
        </div>

        {filtered.length === 0 ? (
          <div className="text-center py-16">
            <div className="w-14 h-14 bg-gray-100 rounded-full flex items-center justify-center mx-auto mb-4">
              <Bookmark size={24} className="text-gray-300" />
            </div>
            <p className="text-gray-400 text-sm font-medium">{t('bookmarks.empty')}</p>
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
            {filtered.map(item => (
              <ChecklistCard
                key={item.id}
                item={item}
                onOpen={item.conversationId && onSelectBookmark ? () => onSelectBookmark(item.conversationId!) : undefined}
              />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
