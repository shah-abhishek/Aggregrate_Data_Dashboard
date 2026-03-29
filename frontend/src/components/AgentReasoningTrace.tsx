import React, { useState } from 'react';
import { ChevronDown, ChevronUp, Brain, Calculator, Database, Search } from 'lucide-react';

const INTENT_ICON = {
  calculator: Calculator,
  sql: Database,
  semantic: Search,
};

const INTENT_LABEL: Record<string, string> = {
  calculator: 'Calculator',
  sql: 'Structured Query',
  semantic: 'Semantic Search',
};

interface Props {
  steps: string[];
  intent?: string;
}

export function AgentReasoningTrace({ steps, intent = 'semantic' }: Props) {
  const [open, setOpen] = useState(false);
  const Icon = INTENT_ICON[intent as keyof typeof INTENT_ICON] || Brain;
  const intentLabel = INTENT_LABEL[intent] || intent;

  return (
    <div className={`mt-3 border border-violet-100 rounded-xl overflow-hidden bg-violet-50/50 transition-all duration-300 ${open ? 'w-full block shadow-sm' : 'inline-block w-auto'}`}>
      <button
        onClick={() => setOpen(v => !v)}
        className="flex items-center justify-between gap-4 px-3 py-2 text-xs font-semibold text-violet-700 hover:bg-violet-100/60 transition-colors whitespace-nowrap"
        style={{ minWidth: open ? '100%' : 'auto' }}
      >
        <div className="flex items-center gap-1.5">
          <Icon size={13} className="text-violet-500" />
          <span className="inline-flex items-center gap-1 px-2 py-0.5 bg-violet-600 text-white rounded-full text-[10px] font-bold uppercase tracking-wide">
            Agent Reasoning
          </span>
          <span className="text-violet-600">
            {steps.length} step{steps.length !== 1 ? 's' : ''} · {intentLabel}
          </span>
        </div>
        {open ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
      </button>

      {open && (
        <div className="px-3 pb-3 pt-1 space-y-1.5 border-t border-violet-100">
          {steps.map((step, i) => (
            <div key={i} className="flex items-start gap-2 text-[11px] text-violet-800">
              <span className="shrink-0 w-4 h-4 rounded-full bg-violet-200 text-violet-700 flex items-center justify-center font-bold text-[9px] mt-0.5">
                {i + 1}
              </span>
              <span className="font-mono leading-relaxed break-words">{step}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
