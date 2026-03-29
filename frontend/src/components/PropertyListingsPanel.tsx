import { useState } from 'react';
import { ChevronDown, ChevronUp, MapPin, Home, Calendar, Tag } from 'lucide-react';

export interface PropertyMatch {
  id?: string;
  content?: string;
  rrf_score?: number;
  compact_facts?: string[];
  metadata?: {
    title?: string;
    project_name_en?: string;
    area_name_en?: string;
    property_type_en?: string;
    actual_worth?: string | number;
    last_updated_at?: string;
    source_org?: string;
    [key: string]: unknown;
  };
}

function formatPrice(val?: string | number): string | null {
  if (val === undefined || val === null || val === '') return null;
  const num = typeof val === 'string' ? parseFloat(val) : val;
  if (isNaN(num) || num === 0) return null;
  if (num >= 1_000_000) return `AED ${(num / 1_000_000).toFixed(2)}M`;
  if (num >= 1_000) return `AED ${(num / 1_000).toFixed(0)}K`;
  return `AED ${num.toLocaleString()}`;
}

function PropertyCard({ match }: { match: PropertyMatch }) {
  const meta = match.metadata ?? {};
  const title =
    meta.title ||
    meta.project_name_en ||
    (match.compact_facts?.[0]?.replace(/^[^:]+:\s*/, '')) ||
    'Property';
  const area = meta.area_name_en;
  const type = meta.property_type_en;
  const price = formatPrice(meta.actual_worth);
  const updated = meta.last_updated_at;
  const source = meta.source_org;

  // Fallback: pick facts that weren't already shown above
  const extraFacts = (match.compact_facts ?? []).slice(0, 4);

  return (
    <div className="flex flex-col gap-1.5 p-3 bg-white border border-gray-100 rounded-xl shadow-sm hover:border-indigo-200 hover:shadow-md transition-all">
      {/* Title */}
      <p className="text-xs font-semibold text-gray-800 leading-snug line-clamp-2">{title}</p>

      {/* Key badges */}
      <div className="flex flex-wrap gap-1.5">
        {area && (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 bg-indigo-50 text-indigo-700 rounded-full text-[10px] font-medium">
            <MapPin size={9} /> {area}
          </span>
        )}
        {type && (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 bg-slate-100 text-slate-600 rounded-full text-[10px] font-medium">
            <Home size={9} /> {type}
          </span>
        )}
        {price && (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 bg-emerald-50 text-emerald-700 rounded-full text-[10px] font-semibold">
            <Tag size={9} /> {price}
          </span>
        )}
      </div>

      {/* Compact facts (only shown when no structured metadata) */}
      {!area && !type && extraFacts.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {extraFacts.map((f, i) => (
            <span key={i} className="text-[10px] text-gray-500 bg-gray-50 px-1.5 py-0.5 rounded">
              {f}
            </span>
          ))}
        </div>
      )}

      {/* Footer */}
      <div className="flex items-center gap-2 mt-0.5 flex-wrap">
        {source && (
          <span className="text-[10px] text-gray-400 font-medium">{source}</span>
        )}
        {updated && (
          <span className="inline-flex items-center gap-0.5 text-[10px] text-gray-400">
            <Calendar size={9} /> {updated}
          </span>
        )}
      </div>
    </div>
  );
}

export function PropertyListingsPanel({ matches, initialOpen = true }: { matches: PropertyMatch[]; initialOpen?: boolean }) {
  const [isOpen, setIsOpen] = useState(initialOpen);

  if (!matches || matches.length === 0) return null;

  return (
    <div className="mt-3 border border-indigo-100 rounded-xl overflow-hidden bg-indigo-50/40">
      <button
        onClick={() => setIsOpen(v => !v)}
        className="w-full flex items-center justify-between px-3 py-2 text-xs font-semibold text-indigo-700 hover:bg-indigo-100/60 transition-colors"
      >
        <div className="flex items-center gap-1.5">
          <span className="inline-flex items-center gap-1 px-2 py-0.5 bg-indigo-600 text-white rounded-full text-[10px] font-bold uppercase tracking-wide">
            <Home size={9} /> Properties
          </span>
          <span className="text-indigo-600">
            {matches.length} {matches.length === 1 ? 'match' : 'matches'} found
          </span>
        </div>
        {isOpen ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
      </button>

      {isOpen && (
        <div className="px-3 pb-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
          {matches.map((match, i) => (
            <PropertyCard key={match.id ?? i} match={match} />
          ))}
        </div>
      )}
    </div>
  );
}
