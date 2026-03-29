import { TrendingUp, DollarSign, Building2, BarChart3, List, Activity } from 'lucide-react';

interface HomeViewProps {
    onSuggest: (prompt: string) => void;
}

const suggestions = [
    {
        title: 'Market Trends',
        desc: 'Price changes and transaction volumes across key neighborhoods',
        prompt: 'What are the current real estate market trends in Downtown Dubai and Dubai Marina?',
        icon: TrendingUp,
    },
    {
        title: 'Investment ROI',
        desc: 'Rental yields and high-return opportunities by unit type',
        prompt: 'Which areas in Dubai currently offer the highest rental yield for 1-bedroom apartments?',
        icon: DollarSign,
    },
    {
        title: 'Off-Plan Projects',
        desc: 'Upcoming developments with assessed long-term growth potential',
        prompt: 'Can you analyze the long-term growth potential of off-plan projects in Dubai South?',
        icon: Building2,
    },
    {
        title: 'Property Valuation',
        desc: 'Estimates based on historical sales data and market conditions',
        prompt: 'How do I estimate the current market value of a villa in Palm Jumeirah?',
        icon: BarChart3,
    },
    {
        title: 'Property Transactions',
        desc: 'Browse DLD sales records by area, project, and price range',
        prompt: 'Show me recent property sales transactions in Jumeirah Village Circle under AED 1.5 million.',
        icon: List,
    },
    {
        title: 'Sold Property Trends',
        desc: 'Recent transaction history and price movement by community',
        prompt: 'What are the recent sold property trends and price movements in Business Bay?',
        icon: Activity,
    },
];

export function HomeView({ onSuggest }: HomeViewProps) {
    return (
        <div className="flex-1 overflow-y-auto flex flex-col items-center justify-center p-8 bg-white min-h-full">
            <div className="w-full max-w-2xl flex flex-col gap-8">

                {/* ── Identity ── */}
                <div className="flex flex-col gap-3">
                    <div className="flex items-center gap-3">
                        <div className="w-9 h-9 rounded-lg bg-slate-900 flex items-center justify-center">
                            <Building2 size={17} className="text-white" />
                        </div>
                        <span className="text-[11px] font-semibold tracking-[0.15em] uppercase text-slate-400">
                            Dubai Real Estate Intelligence
                        </span>
                    </div>

                    <h1 className="text-2xl font-semibold text-slate-900 leading-snug tracking-tight">
                        What would you like to analyze?
                    </h1>
                    <p className="text-sm text-slate-400 leading-relaxed">
                        Ask a question in natural language, or choose an analysis below to get started.
                    </p>
                </div>

                {/* ── Divider ── */}
                <div className="h-px bg-slate-100" />

                {/* ── Suggestions ── */}
                <div>
                    <p className="text-[11px] font-semibold tracking-[0.12em] uppercase text-slate-300 mb-3">
                        Suggested analyses
                    </p>
                    <div className="grid grid-cols-3 gap-2">
                        {suggestions.map((item, i) => {
                            const Icon = item.icon;
                            return (
                                <button
                                    key={i}
                                    onClick={() => onSuggest(item.prompt)}
                                    className="group flex items-start gap-2.5 p-3 rounded-lg border border-slate-200 hover:border-slate-300 hover:bg-slate-50 transition-all duration-150 text-left"
                                >
                                    <div className="shrink-0 w-6 h-6 rounded-md bg-slate-100 flex items-center justify-center group-hover:bg-slate-200 transition-colors mt-0.5">
                                        <Icon size={12} className="text-slate-500" />
                                    </div>
                                    <div className="min-w-0">
                                        <p className="text-xs font-semibold text-slate-700">{item.title}</p>
                                        <p className="text-[11px] text-slate-400 leading-relaxed mt-0.5">{item.desc}</p>
                                    </div>
                                </button>
                            );
                        })}
                    </div>
                </div>

                {/* ── Footer ── */}
                <p className="text-xs text-slate-300 text-center">
                    Responses are grounded in verified property data sources
                </p>
            </div>
        </div>
    );
}
