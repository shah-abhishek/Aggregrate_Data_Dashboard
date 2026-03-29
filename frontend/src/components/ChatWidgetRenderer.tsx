import React, { useState } from 'react';
import { createPortal } from 'react-dom';
import {
  Maximize2, X, ShieldCheck, ExternalLink, TrendingUp, Zap, Snowflake,
  Table2, ChevronDown, ChevronUp, BarChart3, Layers, Activity, GitBranch, Crosshair,
} from 'lucide-react';
import {
  CartesianGrid, Line, LineChart,
  BarChart, Bar,
  AreaChart, Area,
  ScatterChart, Scatter, ZAxis,
  ResponsiveContainer, Tooltip, XAxis, YAxis, Legend,
} from "recharts";

export type ChatWidgetData = {
  type: "line_chart" | "grouped_line_chart" | "grouped_bar_chart" | "stacked_bar_chart" | "area_chart" | "scatter_chart" | "trakheesi_verify" | "roi_calculator" | "data_table" | string;
  chart?: string;
  title: string;
  x_key?: string;
  y_key?: string;
  x_label?: string;
  y_label?: string;
  series?: Array<{ key: string; label: string }>;
  data?: Array<Record<string, string | number | null>>;
  scatter_groups?: Array<{ name: string; data: Array<Record<string, number>> }>;
  meta?: Record<string, unknown>;
  // data_table fields
  columns?: Array<{ key: string; label: string }>;
  rows?: Array<Record<string, string>>;
};

// ─── Shared chart colours & helpers ──────────────────────────────────────────

const CHART_COLORS = ['#4F46E5', '#10B981', '#F59E0B', '#EF4444', '#8B5CF6', '#EC4899'];

function fmtY(value: number): string {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(1)}M`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(0)}K`;
  return String(value);
}

const sharedMargin = { top: 5, right: 20, left: 10, bottom: 5 };
const sharedXAxis = { axisLine: false, tickLine: false, tick: { fontSize: 11, fill: '#6B7280' }, dy: 8 };
const sharedYAxis = { axisLine: false, tickLine: false, tick: { fontSize: 11, fill: '#6B7280' }, dx: -8, tickFormatter: fmtY };
const sharedTooltip = { contentStyle: { borderRadius: '8px', border: 'none', boxShadow: '0 4px 6px -1px rgb(0 0 0 / 0.1)', fontSize: 12 } };
const sharedLegend = { iconType: 'circle' as const, wrapperStyle: { fontSize: 11, paddingTop: 8 } };

// ─── Shared Chart Shell (card + expand modal) ─────────────────────────────────

function ChartShell({
  title,
  icon: Icon,
  renderChart,
}: {
  title: string;
  icon?: React.ElementType;
  renderChart: () => React.ReactNode;
}) {
  const [isExpanded, setIsExpanded] = useState(false);

  return (
    <>
      <div className="mt-3 p-4 border border-indigo-100 rounded-2xl bg-white shadow-sm w-full mx-auto relative group">
        <div className="flex items-center justify-between mb-3">
          <div className="flex items-center gap-2">
            {Icon && <Icon size={16} className="text-indigo-500 shrink-0" />}
            <span className="text-sm font-semibold text-gray-800">{title}</span>
          </div>
          <button
            onClick={() => setIsExpanded(true)}
            className="p-1.5 text-gray-400 hover:text-indigo-600 hover:bg-indigo-50 rounded-md transition-colors opacity-0 group-hover:opacity-100 focus:opacity-100"
            title="Expand chart"
          >
            <Maximize2 size={16} />
          </button>
        </div>
        <div className="w-full h-[280px]">{renderChart()}</div>
      </div>

      {isExpanded && createPortal(
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm p-4 animate-in fade-in duration-200">
          <div className="bg-white rounded-2xl shadow-xl w-full max-w-5xl h-[80vh] flex flex-col overflow-hidden">
            <div className="flex items-center justify-between px-6 py-4 border-b border-gray-100">
              <div className="flex items-center gap-2">
                {Icon && <Icon size={18} className="text-indigo-500" />}
                <h2 className="text-xl font-bold text-gray-800">{title}</h2>
              </div>
              <button
                onClick={() => setIsExpanded(false)}
                className="p-2 text-gray-400 hover:bg-gray-100 hover:text-gray-900 rounded-full transition-colors"
              >
                <X size={20} />
              </button>
            </div>
            <div className="flex-1 p-6 w-full h-full">{renderChart()}</div>
          </div>
        </div>,
        document.body
      )}
    </>
  );
}

// ─── Trakheesi Verify Widget ──────────────────────────────────────────────────

const TRAKHEESI_CHECKLIST = [
  { label: 'Trakheesi Permit number', detail: 'Must appear on every listing ad — look for a numeric code or QR code in the image or description.' },
  { label: 'Scan the QR code', detail: 'If a QR code is present, scan it — it links directly to the DLD verification page for that permit.' },
  { label: 'Check the broker name matches', detail: 'On the DLD portal, confirm the permit is issued to the same agent or brokerage shown on the listing.' },
  { label: 'Verify property details match', detail: 'The permit record shows the project name, location, and unit type — make sure they match the ad exactly.' },
  { label: 'Avoid reused old permits', detail: 'Some agents recycle expired permit numbers from previous listings. Check the permit issue/expiry date.' },
];

function TrakheesiVerifyWidget() {
  const [open, setOpen] = useState<number | null>(null);

  return (
    <div className="mt-3 p-4 border border-emerald-100 rounded-2xl bg-white shadow-sm w-full">
      <div className="flex items-center gap-2 mb-3">
        <ShieldCheck size={18} className="text-emerald-600 shrink-0" />
        <span className="text-sm font-semibold text-gray-800">How to Verify a Property Listing</span>
      </div>

      <ol className="space-y-2 mb-4">
        {TRAKHEESI_CHECKLIST.map((item, i) => (
          <li key={i}>
            <button
              onClick={() => setOpen(open === i ? null : i)}
              className="w-full flex items-start gap-2.5 text-left group"
            >
              <span className="mt-0.5 flex-shrink-0 w-5 h-5 rounded-full bg-emerald-100 text-emerald-700 text-[10px] font-bold flex items-center justify-center">
                {i + 1}
              </span>
              <span className="text-xs font-medium text-gray-700 group-hover:text-emerald-700 transition-colors">
                {item.label}
              </span>
            </button>
            {open === i && (
              <p className="mt-1.5 ml-7 text-xs text-gray-500 leading-relaxed">{item.detail}</p>
            )}
          </li>
        ))}
      </ol>

      <div className="border-t border-gray-100 pt-3 flex flex-col gap-1.5">
        <a
          href="https://trakheesi.dubailand.gov.ae/dubaibrokers/"
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-1.5 text-xs text-emerald-700 font-medium hover:underline"
        >
          <ExternalLink size={12} />
          Search broker on Dubai Brokers (DLD)
        </a>
        <a
          href="https://dubailand.gov.ae/en/eservices/"
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-1.5 text-xs text-emerald-700 font-medium hover:underline"
        >
          <ExternalLink size={12} />
          DLD eServices hub
        </a>
      </div>
    </div>
  );
}

// ─── ROI Calculator ──────────────────────────────────────────────────────────

type RoiScenario = {
  label: string;
  purchasePrice: number;
  annualRent: number;
  sqft: number;
  serviceChargeRate: number;
  chillerFree: boolean;
  empowerFee: number;
};

const DEFAULT_SCENARIOS: [RoiScenario, RoiScenario] = [
  {
    label: 'JLT (Empower)',
    purchasePrice: 1_200_000,
    annualRent: 90_000,
    sqft: 750,
    serviceChargeRate: 18,
    chillerFree: false,
    empowerFee: 6_500,
  },
  {
    label: 'JVC (Chiller Free)',
    purchasePrice: 950_000,
    annualRent: 75_000,
    sqft: 750,
    serviceChargeRate: 16,
    chillerFree: true,
    empowerFee: 0,
  },
];

function calcRoi(s: RoiScenario) {
  const serviceCharge = s.sqft * s.serviceChargeRate;
  const cooling = s.chillerFree ? 0 : s.empowerFee;
  const totalCarry = serviceCharge + cooling;
  const netIncome = s.annualRent - totalCarry;
  const grossRoi = (s.annualRent / s.purchasePrice) * 100;
  const netRoi = (netIncome / s.purchasePrice) * 100;
  return { serviceCharge, cooling, totalCarry, netIncome, grossRoi, netRoi };
}

function fmt(n: number) {
  return n.toLocaleString('en-AE', { maximumFractionDigits: 0 });
}

function RoiBar({ value, max }: { value: number; max: number }) {
  const pct = Math.max(0, Math.min(100, (value / max) * 100));
  const color = value >= 6 ? 'bg-emerald-500' : value >= 4 ? 'bg-amber-400' : 'bg-red-400';
  return (
    <div className="w-full bg-gray-100 rounded-full h-2.5 overflow-hidden">
      <div className={`${color} h-2.5 rounded-full transition-all duration-300`} style={{ width: `${pct}%` }} />
    </div>
  );
}

type ScenarioField = 'purchasePrice' | 'annualRent' | 'sqft' | 'serviceChargeRate' | 'empowerFee';

function ScenarioColumn({
  scenario,
  onChange,
}: {
  scenario: RoiScenario;
  onChange: (patch: Partial<RoiScenario>) => void;
}) {
  const { serviceCharge, cooling, totalCarry, netIncome, grossRoi, netRoi } = calcRoi(scenario);
  const maxRoi = 12;

  return (
    <div className="flex-1 min-w-0 p-4 bg-gray-50 rounded-2xl flex flex-col gap-3">
      <input
        className="w-full text-sm font-semibold text-gray-700 bg-transparent border-b border-gray-200 pb-1 focus:outline-none focus:border-indigo-400"
        value={scenario.label}
        onChange={e => onChange({ label: e.target.value })}
      />

      <button
        onClick={() => onChange({ chillerFree: !scenario.chillerFree, empowerFee: scenario.chillerFree ? 6_500 : 0 })}
        className={`flex items-center gap-1.5 text-xs font-medium px-2.5 py-1 rounded-full w-fit transition-colors ${
          scenario.chillerFree ? 'bg-sky-100 text-sky-700' : 'bg-orange-100 text-orange-700'
        }`}
      >
        {scenario.chillerFree
          ? <><Snowflake size={12} /> Chiller Free</>
          : <><Zap size={12} /> Empower</>}
      </button>

      {(
        [
          ['Purchase Price (AED)', 'purchasePrice'],
          ['Annual Rent (AED)', 'annualRent'],
          ['Size (sqft)', 'sqft'],
        ] as [string, ScenarioField][]
      ).map(([label, key]) => (
        <label key={key} className="flex flex-col gap-0.5">
          <span className="text-[10px] text-gray-400 uppercase tracking-wide">{label}</span>
          <input
            type="number"
            className="text-sm text-gray-800 bg-white border border-gray-200 rounded-lg px-2.5 py-1.5 focus:outline-none focus:ring-2 focus:ring-indigo-300"
            value={scenario[key] as number}
            onChange={e => onChange({ [key]: Number(e.target.value) })}
          />
        </label>
      ))}

      <label className="flex flex-col gap-1">
        <span className="text-[10px] text-gray-400 uppercase tracking-wide">
          Service Charge — <strong className="text-gray-600">{scenario.serviceChargeRate} AED/sqft</strong>
        </span>
        <input
          type="range" min={8} max={35} step={0.5}
          value={scenario.serviceChargeRate}
          onChange={e => onChange({ serviceChargeRate: Number(e.target.value) })}
          className="accent-indigo-500"
        />
        <div className="flex justify-between text-[10px] text-gray-300">
          <span>8</span><span>35 AED/sqft</span>
        </div>
      </label>

      {!scenario.chillerFree && (
        <label className="flex flex-col gap-0.5">
          <span className="text-[10px] text-gray-400 uppercase tracking-wide">Empower Capacity Fee (AED/yr)</span>
          <input
            type="number"
            className="text-sm text-gray-800 bg-white border border-gray-200 rounded-lg px-2.5 py-1.5 focus:outline-none focus:ring-2 focus:ring-indigo-300"
            value={scenario.empowerFee}
            onChange={e => onChange({ empowerFee: Number(e.target.value) })}
          />
        </label>
      )}

      <div className="text-xs text-gray-500 space-y-0.5 border-t border-gray-200 pt-2">
        <div className="flex justify-between"><span>Service charge</span><span className="text-red-500">− {fmt(serviceCharge)} AED</span></div>
        {cooling > 0 && <div className="flex justify-between"><span>Empower capacity</span><span className="text-red-500">− {fmt(cooling)} AED</span></div>}
        <div className="flex justify-between font-medium text-gray-700"><span>Total carry</span><span>− {fmt(totalCarry)} AED</span></div>
        <div className="flex justify-between font-semibold text-gray-800 pt-1 border-t border-gray-100"><span>Net income</span><span className={netIncome >= 0 ? 'text-emerald-600' : 'text-red-500'}>{fmt(netIncome)} AED</span></div>
      </div>

      <div className="space-y-2 pt-1">
        <div>
          <div className="flex justify-between text-[10px] text-gray-400 mb-1">
            <span>Gross ROI</span><span className="font-semibold text-gray-600">{grossRoi.toFixed(1)}%</span>
          </div>
          <RoiBar value={grossRoi} max={maxRoi} />
        </div>
        <div>
          <div className="flex justify-between text-[10px] text-gray-400 mb-1">
            <span>Net ROI</span>
            <span className={`font-bold text-sm ${netRoi >= 6 ? 'text-emerald-600' : netRoi >= 4 ? 'text-amber-500' : 'text-red-500'}`}>
              {netRoi.toFixed(1)}%
            </span>
          </div>
          <RoiBar value={netRoi} max={maxRoi} />
        </div>
      </div>
    </div>
  );
}

function RoiCalculatorWidget() {
  const [scenarios, setScenarios] = useState<[RoiScenario, RoiScenario]>(DEFAULT_SCENARIOS);

  function patchScenario(index: 0 | 1, patch: Partial<RoiScenario>) {
    setScenarios(prev => {
      const next: [RoiScenario, RoiScenario] = [{ ...prev[0] }, { ...prev[1] }];
      next[index] = { ...next[index], ...patch };
      return next;
    });
  }

  return (
    <div className="mt-3 p-4 border border-indigo-100 rounded-2xl bg-white shadow-sm w-full">
      <div className="flex items-center gap-2 mb-4">
        <TrendingUp size={18} className="text-indigo-500 shrink-0" />
        <span className="text-sm font-semibold text-gray-800">Net ROI Calculator</span>
        <span className="ml-auto text-[10px] text-gray-400">Adjust values to compare</span>
      </div>
      <div className="flex gap-3 flex-col sm:flex-row">
        <ScenarioColumn scenario={scenarios[0]} onChange={p => patchScenario(0, p)} />
        <ScenarioColumn scenario={scenarios[1]} onChange={p => patchScenario(1, p)} />
      </div>
      <p className="mt-3 text-[10px] text-gray-400 leading-relaxed">
        * One-time costs (4% DLD transfer fee, 2% agent commission) are excluded — these affect capital deployed, not annual yield.
        Dubai has 0% annual residential property tax for landlords.
      </p>
    </div>
  );
}

// ─── Data Table Widget ────────────────────────────────────────────────────────

const PAGE_SIZE = 5;

function TableContents({
  columns,
  sorted,
  page,
  setPage,
  sortKey,
  setSortKey,
  sortAsc,
  setSortAsc,
  pageSize,
}: {
  columns: Array<{ key: string; label: string }>;
  sorted: Array<Record<string, string>>;
  page: number;
  setPage: React.Dispatch<React.SetStateAction<number>>;
  sortKey: string | null;
  setSortKey: React.Dispatch<React.SetStateAction<string | null>>;
  sortAsc: boolean;
  setSortAsc: React.Dispatch<React.SetStateAction<boolean>>;
  pageSize: number;
}) {
  const totalPages = Math.ceil(sorted.length / pageSize);
  const pageRows = sorted.slice(page * pageSize, page * pageSize + pageSize);

  const handleSort = (key: string) => {
    if (sortKey === key) { setSortAsc(v => !v); }
    else { setSortKey(key); setSortAsc(true); }
    setPage(0);
  };

  return (
    <>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="bg-gray-50 border-b border-gray-100">
              {columns.map(col => (
                <th
                  key={col.key}
                  onClick={() => handleSort(col.key)}
                  className="px-3 py-2 text-left text-[10px] font-bold text-gray-500 uppercase tracking-wider cursor-pointer hover:text-indigo-600 whitespace-nowrap select-none"
                >
                  <span className="flex items-center gap-1">
                    {col.label}
                    {sortKey === col.key
                      ? sortAsc ? <ChevronUp size={10} /> : <ChevronDown size={10} />
                      : <span className="opacity-0"><ChevronUp size={10} /></span>}
                  </span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-50">
            {pageRows.map((row, i) => (
              <tr key={i} className="hover:bg-indigo-50/40 transition-colors">
                {columns.map(col => (
                  <td key={col.key} className="px-3 py-2 text-gray-700 whitespace-nowrap max-w-[200px] truncate" title={row[col.key]}>
                    {row[col.key] || '—'}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {totalPages > 1 && (
        <div className="flex items-center justify-between px-4 py-2 border-t border-gray-100 bg-gray-50/50">
          <span className="text-[10px] text-gray-400">Page {page + 1} of {totalPages}</span>
          <div className="flex gap-1">
            <button
              disabled={page === 0}
              onClick={() => setPage(p => p - 1)}
              className="px-2 py-1 text-[10px] font-medium text-gray-600 bg-white border border-gray-200 rounded hover:border-indigo-300 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
            >Prev</button>
            <button
              disabled={page >= totalPages - 1}
              onClick={() => setPage(p => p + 1)}
              className="px-2 py-1 text-[10px] font-medium text-gray-600 bg-white border border-gray-200 rounded hover:border-indigo-300 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
            >Next</button>
          </div>
        </div>
      )}
    </>
  );
}

function DataTableWidget({ widget }: { widget: ChatWidgetData }) {
  const [page, setPage] = useState(0);
  const [sortKey, setSortKey] = useState<string | null>(null);
  const [sortAsc, setSortAsc] = useState(true);
  const [isExpanded, setIsExpanded] = useState(false);

  const columns = widget.columns ?? [];
  const rawRows = widget.rows ?? [];

  const sorted = sortKey
    ? [...rawRows].sort((a, b) => {
        const va = a[sortKey] ?? '';
        const vb = b[sortKey] ?? '';
        return sortAsc ? va.localeCompare(vb) : vb.localeCompare(va);
      })
    : rawRows;

  const sharedProps = { columns, sorted, page, setPage, sortKey, setSortKey, sortAsc, setSortAsc };

  return (
    <>
      <div className="mt-3 border border-indigo-100 rounded-2xl bg-white shadow-sm w-full overflow-hidden group">
        <div className="flex items-center gap-2 px-4 py-3 border-b border-gray-100">
          <Table2 size={16} className="text-indigo-500 shrink-0" />
          <span className="text-sm font-semibold text-gray-800">{widget.title}</span>
          <span className="text-[10px] text-gray-400 ml-1">{sorted.length} results</span>
          <button
            onClick={() => setIsExpanded(true)}
            className="ml-auto p-1.5 text-gray-400 hover:text-indigo-600 hover:bg-indigo-50 rounded-md transition-colors opacity-0 group-hover:opacity-100 focus:opacity-100"
            title="Expand table"
          >
            <Maximize2 size={14} />
          </button>
        </div>
        <TableContents {...sharedProps} pageSize={PAGE_SIZE} />
      </div>

      {isExpanded && createPortal(
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm p-4 animate-in fade-in duration-200">
          <div className="bg-white rounded-2xl shadow-xl w-full max-w-5xl flex flex-col overflow-hidden" style={{ maxHeight: '85vh' }}>
            <div className="flex items-center gap-3 px-6 py-4 border-b border-gray-100 shrink-0">
              <Table2 size={18} className="text-indigo-500 shrink-0" />
              <h2 className="text-lg font-bold text-gray-800">{widget.title}</h2>
              <span className="text-xs text-gray-400 ml-1">{sorted.length} results</span>
              <button
                onClick={() => setIsExpanded(false)}
                className="ml-auto p-2 text-gray-400 hover:bg-gray-100 hover:text-gray-900 rounded-full transition-colors"
              >
                <X size={18} />
              </button>
            </div>
            <div className="overflow-auto flex-1">
              <TableContents {...sharedProps} pageSize={20} />
            </div>
          </div>
        </div>,
        document.body
      )}
    </>
  );
}

// ─── Chart Widgets ────────────────────────────────────────────────────────────

function LineChartWidget({ widget }: { widget: ChatWidgetData }) {
  const series = widget.series ?? [];
  const data = widget.data ?? [];
  const renderChart = () => (
    <ResponsiveContainer width="100%" height="100%">
      <LineChart data={data} margin={sharedMargin}>
        <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#E5E7EB" />
        <XAxis dataKey={widget.x_key} {...sharedXAxis} />
        <YAxis {...sharedYAxis} />
        <Tooltip {...sharedTooltip} />
        {series.length > 1 && <Legend {...sharedLegend} />}
        {series.map((s, i) => (
          <Line
            key={s.key}
            type="monotone"
            dataKey={s.key}
            name={s.label}
            stroke={CHART_COLORS[i % CHART_COLORS.length]}
            strokeWidth={2.5}
            dot={data.length === 1 ? { strokeWidth: 2, r: 4, stroke: CHART_COLORS[i % CHART_COLORS.length], fill: '#fff' } : false}
            activeDot={{ r: 6, stroke: '#fff', strokeWidth: 2 }}
          />
        ))}
      </LineChart>
    </ResponsiveContainer>
  );
  return <ChartShell title={widget.title} icon={TrendingUp} renderChart={renderChart} />;
}

/** Grouped Bar Chart — multiple bars side-by-side per x-axis category */
function GroupedBarChartWidget({ widget }: { widget: ChatWidgetData }) {
  const series = widget.series ?? [];
  const renderChart = () => (
    <ResponsiveContainer width="100%" height="100%">
      <BarChart data={widget.data ?? []} margin={sharedMargin} barCategoryGap="25%" barGap={3}>
        <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#E5E7EB" />
        <XAxis dataKey={widget.x_key} {...sharedXAxis} />
        <YAxis {...sharedYAxis} />
        <Tooltip {...sharedTooltip} />
        <Legend {...sharedLegend} iconType="square" />
        {series.map((s, i) => (
          <Bar
            key={s.key}
            dataKey={s.key}
            name={s.label}
            fill={CHART_COLORS[i % CHART_COLORS.length]}
            radius={[4, 4, 0, 0]}
            maxBarSize={28}
          />
        ))}
      </BarChart>
    </ResponsiveContainer>
  );
  return <ChartShell title={widget.title} icon={BarChart3} renderChart={renderChart} />;
}

/** Stacked Bar Chart — bars stacked by category (e.g. property type per month) */
function StackedBarChartWidget({ widget }: { widget: ChatWidgetData }) {
  const series = widget.series ?? [];
  const renderChart = () => (
    <ResponsiveContainer width="100%" height="100%">
      <BarChart data={widget.data ?? []} margin={sharedMargin} barCategoryGap="30%">
        <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#E5E7EB" />
        <XAxis dataKey={widget.x_key} {...sharedXAxis} />
        <YAxis {...sharedYAxis} />
        <Tooltip {...sharedTooltip} />
        <Legend {...sharedLegend} iconType="square" />
        {series.map((s, i) => (
          <Bar
            key={s.key}
            dataKey={s.key}
            name={s.label}
            stackId="a"
            fill={CHART_COLORS[i % CHART_COLORS.length]}
            radius={i === series.length - 1 ? [4, 4, 0, 0] : [0, 0, 0, 0]}
            maxBarSize={40}
          />
        ))}
      </BarChart>
    </ResponsiveContainer>
  );
  return <ChartShell title={widget.title} icon={Layers} renderChart={renderChart} />;
}

/** Area Chart — filled gradient areas for multiple series */
function AreaChartWidget({ widget }: { widget: ChatWidgetData }) {
  const series = widget.series ?? [];
  const renderChart = () => (
    <ResponsiveContainer width="100%" height="100%">
      <AreaChart data={widget.data ?? []} margin={sharedMargin}>
        <defs>
          {series.map((s, i) => (
            <linearGradient key={s.key} id={`areaGrad_${s.key}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor={CHART_COLORS[i % CHART_COLORS.length]} stopOpacity={0.2} />
              <stop offset="95%" stopColor={CHART_COLORS[i % CHART_COLORS.length]} stopOpacity={0.02} />
            </linearGradient>
          ))}
        </defs>
        <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#E5E7EB" />
        <XAxis dataKey={widget.x_key} {...sharedXAxis} />
        <YAxis {...sharedYAxis} />
        <Tooltip {...sharedTooltip} />
        {series.length > 1 && <Legend {...sharedLegend} />}
        {series.map((s, i) => (
          <Area
            key={s.key}
            type="monotone"
            dataKey={s.key}
            name={s.label}
            stroke={CHART_COLORS[i % CHART_COLORS.length]}
            strokeWidth={2.5}
            fill={`url(#areaGrad_${s.key})`}
            activeDot={{ r: 6, stroke: '#fff', strokeWidth: 2 }}
          />
        ))}
      </AreaChart>
    </ResponsiveContainer>
  );
  return <ChartShell title={widget.title} icon={Activity} renderChart={renderChart} />;
}

/** Grouped Line Chart — multiple lines with always-visible dots and distinct dash patterns */
function GroupedLineChartWidget({ widget }: { widget: ChatWidgetData }) {
  const series = widget.series ?? [];
  const data = widget.data ?? [];
  const dashPatterns = ['', '5 5', '3 3 8 3', '2 2'];

  const renderChart = () => (
    <ResponsiveContainer width="100%" height="100%">
      <LineChart data={data} margin={sharedMargin}>
        <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#E5E7EB" />
        <XAxis dataKey={widget.x_key} {...sharedXAxis} />
        <YAxis {...sharedYAxis} />
        <Tooltip {...sharedTooltip} />
        <Legend {...sharedLegend} />
        {series.map((s, i) => (
          <Line
            key={s.key}
            type="monotone"
            dataKey={s.key}
            name={s.label}
            stroke={CHART_COLORS[i % CHART_COLORS.length]}
            strokeWidth={2}
            strokeDasharray={dashPatterns[i % dashPatterns.length]}
            dot={{ r: 3, fill: CHART_COLORS[i % CHART_COLORS.length], strokeWidth: 0 }}
            activeDot={{ r: 6, stroke: '#fff', strokeWidth: 2 }}
          />
        ))}
      </LineChart>
    </ResponsiveContainer>
  );
  return <ChartShell title={widget.title} icon={GitBranch} renderChart={renderChart} />;
}

/** Scatter Chart — price vs size, dots coloured by property type */
function ScatterChartWidget({ widget }: { widget: ChatWidgetData }) {
  const groups = widget.scatter_groups ?? [];
  const xKey = widget.x_key ?? 'size';
  const yKey = widget.y_key ?? 'price';
  const xLabel = widget.x_label ?? 'Size (sqft)';
  const yLabel = widget.y_label ?? 'Price (AED)';

  const renderChart = () => (
    <ResponsiveContainer width="100%" height="100%">
      <ScatterChart margin={sharedMargin}>
        <CartesianGrid strokeDasharray="3 3" stroke="#E5E7EB" />
        <XAxis
          type="number"
          dataKey={xKey}
          name={xLabel}
          axisLine={false}
          tickLine={false}
          tick={{ fontSize: 11, fill: '#6B7280' }}
          tickFormatter={fmtY}
          label={{ value: xLabel, position: 'insideBottom', offset: -2, fontSize: 10, fill: '#9CA3AF' }}
        />
        <YAxis
          type="number"
          dataKey={yKey}
          name={yLabel}
          axisLine={false}
          tickLine={false}
          tick={{ fontSize: 11, fill: '#6B7280' }}
          tickFormatter={fmtY}
          width={55}
        />
        <ZAxis type="number" range={[30, 30]} />
        <Tooltip
          cursor={{ strokeDasharray: '3 3' }}
          contentStyle={{ borderRadius: '8px', border: 'none', boxShadow: '0 4px 6px -1px rgb(0 0 0 / 0.1)', fontSize: 12 }}
          formatter={(value: number, name: string) => [fmtY(value), name]}
        />
        <Legend {...sharedLegend} />
        {groups.map((group, i) => (
          <Scatter
            key={group.name}
            name={group.name}
            data={group.data}
            fill={CHART_COLORS[i % CHART_COLORS.length]}
            fillOpacity={0.65}
          />
        ))}
      </ScatterChart>
    </ResponsiveContainer>
  );
  return <ChartShell title={widget.title} icon={Crosshair} renderChart={renderChart} />;
}

// ─── Main Renderer ────────────────────────────────────────────────────────────

export function ChatWidgetRenderer({ widget }: { widget: ChatWidgetData }) {
  if (widget.type === "roi_calculator") return <RoiCalculatorWidget />;
  if (widget.type === "trakheesi_verify") return <TrakheesiVerifyWidget />;
  if (widget.type === "data_table") return <DataTableWidget widget={widget} />;
  if (widget.type === "line_chart") return <LineChartWidget widget={widget} />;
  if (widget.type === "grouped_line_chart") return <GroupedLineChartWidget widget={widget} />;
  if (widget.type === "grouped_bar_chart") return <GroupedBarChartWidget widget={widget} />;
  if (widget.type === "stacked_bar_chart") return <StackedBarChartWidget widget={widget} />;
  if (widget.type === "area_chart") return <AreaChartWidget widget={widget} />;
  if (widget.type === "scatter_chart") return <ScatterChartWidget widget={widget} />;
  return null;
}
