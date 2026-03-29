import React from 'react';
import { Clock, MessageSquare, ChevronRight, Search, Calendar, Filter } from 'lucide-react';
import { useTranslation } from 'react-i18next';

interface HistoryItem {
  id: string;
  title: string;
  date: string;
  time?: string;
  snippet?: string;
}

interface HistoryViewProps {
  history: HistoryItem[];
  onSelectHistory?: (id: string) => void;
  compact?: boolean;
}

export function HistoryView({ history, onSelectHistory, compact }: HistoryViewProps) {
  const { t } = useTranslation();

  if (compact) {
    return (
      <div className="flex flex-col h-full bg-gray-50">
        <div className="p-3 border-b border-gray-100 bg-white">
          <div className="relative">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" size={14} />
            <input
              type="text"
              placeholder={t('history.search_placeholder')}
              className="w-full pl-9 pr-3 py-1.5 bg-gray-50 border border-gray-200 rounded-lg text-sm focus:ring-2 focus:ring-indigo-500 focus:outline-none"
            />
          </div>
        </div>
        <div className="flex-1 overflow-y-auto p-3 space-y-2">
          {history.length === 0 ? (
            <div className="text-center text-gray-400 text-sm py-10">{t('history.empty')}</div>
          ) : (
            history.map((item) => (
              <div
                key={item.id}
                onClick={() => onSelectHistory?.(item.id)}
                className="bg-white p-3 rounded-xl border border-gray-100 shadow-sm hover:border-indigo-200 transition-all cursor-pointer group flex items-center gap-3"
              >
                <div className="w-8 h-8 rounded-lg bg-indigo-50 flex items-center justify-center text-indigo-600 shrink-0">
                  <MessageSquare size={15} />
                </div>
                <div className="flex-1 min-w-0">
                  <p className="text-sm font-medium text-gray-900 group-hover:text-indigo-600 transition-colors truncate">{item.title}</p>
                  <span className="flex items-center gap-1 text-xs text-gray-400 mt-0.5">
                    <Calendar size={11} /> {item.date}
                  </span>
                </div>
                <ChevronRight size={16} className="text-gray-300 group-hover:text-indigo-400 transition-colors shrink-0" />
              </div>
            ))
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="flex-1 overflow-y-auto bg-gray-50 p-8">
      <div className="max-w-4xl mx-auto space-y-6">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 mb-8">
          <div>
            <h1 className="text-3xl font-bold text-gray-900">{t('history.title')}</h1>
            <p className="text-gray-500 mt-2">{t('history.subtitle')}</p>
          </div>
          <div className="flex items-center gap-2">
            <div className="relative">
              <Search className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" size={16} />
              <input
                type="text"
                placeholder={t('history.search_placeholder')}
                className="pl-10 pr-4 py-2 bg-white border border-gray-200 rounded-lg text-sm focus:ring-2 focus:ring-indigo-500 focus:outline-none w-64"
              />
            </div>
            <button className="p-2 bg-white border border-gray-200 rounded-lg text-gray-500 hover:bg-gray-50">
              <Filter size={18} />
            </button>
          </div>
        </div>

        <div className="space-y-4">
          {history.length === 0 ? (
            <div className="text-center text-gray-500 py-10">{t('history.empty')}</div>
          ) : (
            history.map((item) => (
              <div
                key={item.id}
                onClick={() => onSelectHistory?.(item.id)}
                className="bg-white p-6 rounded-xl border border-gray-100 shadow-sm hover:border-indigo-200 transition-all cursor-pointer group"
              >
                <div className="flex items-start justify-between mb-3">
                  <div className="flex items-center gap-3">
                    <div className="w-10 h-10 rounded-lg bg-indigo-50 flex items-center justify-center text-indigo-600">
                      <MessageSquare size={20} />
                    </div>
                    <div>
                      <h3 className="font-semibold text-gray-900 group-hover:text-indigo-600 transition-colors">{item.title}</h3>
                      <div className="flex items-center gap-3 mt-1">
                        <span className="flex items-center gap-1 text-xs text-gray-400">
                          <Calendar size={12} /> {item.date}
                        </span>
                        {item.time && (
                          <span className="flex items-center gap-1 text-xs text-gray-400">
                            <Clock size={12} /> {item.time}
                          </span>
                        )}
                      </div>
                    </div>
                  </div>
                  <ChevronRight size={20} className="text-gray-300 group-hover:text-indigo-400 transition-colors" />
                </div>
                {item.snippet && <p className="text-sm text-gray-600 line-clamp-2">{item.snippet}</p>}
              </div>
            ))
          )}
        </div>

        <div className="pt-8 text-center">
          <button className="text-sm font-medium text-indigo-600 hover:text-indigo-500">
            {t('history.load_more')}
          </button>
        </div>
      </div>
    </div>
  );
}
