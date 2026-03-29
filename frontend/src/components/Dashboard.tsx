import React, { useState, useRef, useCallback, useEffect } from 'react';
import {
  BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer,
  LineChart, Line, PieChart, Pie, Cell, Brush, ReferenceArea
} from 'recharts';
import { aggregateData } from '../data/mockData';
import { TrendingUp, Users, UserPlus, Activity, RefreshCw, Upload, CheckCircle2, Loader2, MapPin, Calendar, Building, Hash, Sparkles, Globe } from 'lucide-react';
import { useTranslation } from 'react-i18next';

const PURPOSES_LABELS: Record<string, string> = {
  investment_financial: 'Investment / Financial',
  residential_living: 'Residential Living',
  commercial_business: 'Commercial / Business',
  visa_residency: 'Visa & Residency',
  travel_tourism: 'Travel & Tourism',
  general_research: 'General Research',
};

function PersonalizationBanner() {
  const { t } = useTranslation();
  const [profile, setProfile] = useState<any>(null);
  useEffect(() => {
    const raw = localStorage.getItem('user_profile');
    if (raw) { try { setProfile(JSON.parse(raw)); } catch { /**/ } }
  }, []);
  if (!profile) return null;

  const purpose = PURPOSES_LABELS[profile.purpose_primary] || profile.purpose_primary;
  const locs = (profile.location_preferences || []).slice(0, 3).join(', ');
  const lang = profile.language_preference ? profile.language_preference.toUpperCase() : null;

  return (
    <div className="flex items-center gap-3 px-5 py-3 bg-indigo-50 border border-indigo-100 rounded-xl text-sm">
      <div className="w-8 h-8 bg-indigo-600 text-white rounded-lg flex items-center justify-center shrink-0">
        <Sparkles size={16} />
      </div>
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-indigo-800">
        <span><span className="font-semibold">{t('dashboard.personalized_focus')}:</span> {purpose}</span>
        {locs && <span><span className="font-semibold text-indigo-600"><MapPin size={12} className="inline mr-0.5" />{t('dashboard.personalized_areas')}:</span> {locs}</span>}
        {profile.budget_aed && <span><span className="font-semibold">{t('dashboard.personalized_budget')}:</span> {profile.budget_aed}</span>}
        {lang && <span className="flex items-center gap-1"><Globe size={12} />{lang}</span>}
      </div>
      <span className="ml-auto text-[10px] bg-indigo-100 text-indigo-600 font-bold px-2 py-0.5 rounded-full uppercase tracking-wide shrink-0">{t('dashboard.personalized_badge')}</span>
    </div>
  );
}

export type CommercialRecentTransaction = {
  transaction_id: string;
  property_type: string;
  transaction_date: string; // DD-MM-YYYY
  option_name: string;
  place: string;
  location: string;
  meter_sale_price_aed: number | null;
  actual_worth_aed: number | null;
};

export type CommercialPriceTrendPoint = {
  month: string; // YYYY-MM
  avg_meter_sale_price_aed: number;
  transactions_count: number;
};


const COLORS = ['#4f46e5', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6', '#ec4899', '#06b6d4', '#14b8a6', '#f97316', '#84cc16'];

const StatCard = ({ title, value, icon: Icon, trend }: { title: string, value: string | number, icon: React.ElementType, trend?: string }) => (
  <div className="bg-white rounded-xl p-6 shadow-sm border border-gray-100 flex items-start justify-between">
    <div>
      <p className="text-sm font-medium text-gray-500 mb-1">{title}</p>
      <h3 className="text-2xl font-bold text-gray-900">{value}</h3>
      {trend && (
        <p className="text-sm font-medium text-emerald-600 mt-2 flex items-center gap-1">
          <TrendingUp size={16} /> {trend}
        </p>
      )}
    </div>
    <div className="p-3 bg-indigo-50 rounded-lg text-indigo-600">
      <Icon size={24} />
    </div>
  </div>
);

export function Dashboard() {
  const { t } = useTranslation();
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [uploadStatus, setUploadStatus] = useState<'idle' | 'uploading' | 'success'>('idle');
  const [fileName, setFileName] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);



  const [pieData, setPieData] = useState<any[]>([]);
  const [isPieDataLoading, setIsPieDataLoading] = useState(true);

  // Commercial transactions state
  const [recentTransaction, setRecentTransaction] = useState<CommercialRecentTransaction | null>(null);
  const [priceTrendData, setPriceTrendData] = useState<CommercialPriceTrendPoint[]>([]);
  const [isCommercialDataLoading, setIsCommercialDataLoading] = useState(true);

  const fetchPieData = async () => {
    setIsPieDataLoading(true);
    try {
      const minioBasePath = 'raw-docs/www.dubaipulse.gov.ae/2026-02-19/dubai-realstate-data';
      const sourceObjKey = encodeURIComponent(`${minioBasePath}/Projects.csv`);
      const response = await fetch(`${import.meta.env.VITE_API_BASE_URL}/query/metrics/top-pending-projects?source_object_key=${sourceObjKey}&file_name_prefix=Projects&limit=10`);
      const data = await response.json();

      if (data && data.projects) {
        setPieData(data.projects);
      } else if (Array.isArray(data) && data.length > 0 && data[0].projects) {
        setPieData(data[0].projects);
      }
    } catch (error) {
      console.error('Error fetching pie chart data:', error);
    } finally {
      setIsPieDataLoading(false);
    }
  };

  const fetchCommercialData = async () => {
    setIsCommercialDataLoading(true);
    try {
      const baseUrl = import.meta.env.VITE_API_BASE_URL;

      const minioBasePath = 'raw-docs/www.dubaipulse.gov.ae/2026-02-19/dubai-realstate-data';
      const sourceObjKey = encodeURIComponent(`${minioBasePath}/Transactions.csv`);

      // Fetch latest transaction
      const recentRes = await fetch(`${baseUrl}/v1/charts/commercial-transactions/recent?source_object_key=${sourceObjKey}&limit=1`);
      const recentData = await recentRes.json();
      if (recentData && recentData.transactions && recentData.transactions.length > 0) {
        setRecentTransaction(recentData.transactions[0]);
      } else {
        setRecentTransaction(null);
      }

      // Fetch price trend (last 6 months to fit mini chart nicely)
      const trendRes = await fetch(`${baseUrl}/v1/charts/commercial-transactions/price-trend?source_object_key=${sourceObjKey}&months=6`);
      const trendData = await trendRes.json();
      if (trendData && trendData.points) {
        // API returns data (we might need to reverse it to show chronologically if not ordered)
        // Usually, time-series APIs return oldest->newest or newest->oldest. 
        // Assuming the API returns oldest -> newest.
        setPriceTrendData(trendData.points);
      } else {
        setPriceTrendData([]);
      }

    } catch (error) {
      console.error('Error fetching commercial transactions data:', error);
    } finally {
      setIsCommercialDataLoading(false);
    }
  };

  useEffect(() => {
    fetchPieData();
    fetchCommercialData();
  }, []);

  const handleRefresh = async () => {
    setIsRefreshing(true);
    await Promise.all([
      fetchPieData(),
      fetchCommercialData()
    ]);
    setTimeout(() => {
      setIsRefreshing(false);
    }, 500);
  };

  const handleUploadClick = () => {
    fileInputRef.current?.click();
  };

  const handleFileChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (file) {
      setFileName(file.name);
      setUploadStatus('uploading');
      // Simulate upload
      setTimeout(() => {
        setUploadStatus('success');
        setTimeout(() => setUploadStatus('idle'), 3000);
      }, 2000);
    }
  };


  return (
    <div className="flex-1 overflow-y-auto bg-gray-50 p-8">
      <div className="w-full space-y-8">

        <PersonalizationBanner />

        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div>
            <h1 className="text-3xl font-bold text-gray-900">{t('dashboard.title')}</h1>
            <p className="text-gray-500 mt-2">{t('dashboard.subtitle')}</p>
          </div>


          <div className="flex items-center gap-3">
            <input
              type="file"
              ref={fileInputRef}
              onChange={handleFileChange}
              className="hidden"
            />

            <button
              onClick={handleUploadClick}
              disabled={uploadStatus === 'uploading'}
              className="flex items-center gap-2 px-4 py-2 bg-white border border-gray-200 rounded-lg text-sm font-medium text-gray-700 hover:bg-gray-50 transition-colors shadow-sm disabled:opacity-50"
            >
              {uploadStatus === 'uploading' ? (
                <Loader2 size={18} className="animate-spin text-indigo-600" />
              ) : uploadStatus === 'success' ? (
                <CheckCircle2 size={18} className="text-emerald-600" />
              ) : (
                <Upload size={18} className="text-gray-500" />
              )}
              {uploadStatus === 'uploading' ? t('dashboard.btn_uploading') : uploadStatus === 'success' ? t('dashboard.btn_uploaded') : t('dashboard.btn_upload')}
            </button>

            <button
              onClick={handleRefresh}
              disabled={isRefreshing}
              className="flex items-center gap-2 px-4 py-2 bg-indigo-600 rounded-lg text-sm font-medium text-white hover:bg-indigo-700 transition-colors shadow-sm disabled:opacity-50"
            >
              <RefreshCw size={18} className={isRefreshing ? 'animate-spin' : ''} />
              {isRefreshing ? t('dashboard.btn_refreshing') : t('dashboard.btn_refresh')}
            </button>
          </div>
        </div>

        {fileName && uploadStatus === 'success' && (
          <div className="bg-emerald-50 border border-emerald-100 rounded-lg p-3 flex items-center gap-2 text-emerald-800 text-sm">
            <CheckCircle2 size={16} />
            {t('dashboard.upload_success')} <span className="font-semibold">{fileName}</span>
          </div>
        )}

        {/* KPI Cards */}
        <div className="grid grid-cols-[repeat(auto-fit,minmax(240px,1fr))] gap-6">
          <StatCard
            title={t('dashboard.kpi_revenue')}
            value={`$${aggregateData.kpis.totalRevenue.toLocaleString()}`}
            icon={Activity}
            trend="+12.5% from last month"
          />
          <StatCard
            title={t('dashboard.kpi_users')}
            value={aggregateData.kpis.activeUsers.toLocaleString()}
            icon={Users}
            trend="+5.2% from last month"
          />
          <StatCard
            title={t('dashboard.kpi_signups')}
            value={aggregateData.kpis.newSignups.toLocaleString()}
            icon={UserPlus}
            trend="+18.1% from last month"
          />
          <StatCard
            title={t('dashboard.kpi_conversion')}
            value={`${aggregateData.kpis.conversionRate}%`}
            icon={TrendingUp}
            trend="+1.2% from last month"
          />
        </div>

        {/* Charts */}
        <div className="flex flex-col gap-6">

          {/* Property Analytics Card */}
          <div className="bg-white p-6 rounded-xl shadow-sm border border-gray-100 min-w-0">
            <h3 className="text-lg font-semibold text-gray-900 mb-6">Property Valuation</h3>

            {isCommercialDataLoading ? (
              <div className="flex flex-col items-center justify-center py-12 text-gray-400">
                <Loader2 size={32} className="animate-spin mb-4 text-indigo-500" />
                <p className="text-sm font-medium text-gray-500">Loading valuation data...</p>
              </div>
            ) : !recentTransaction ? (
              <div className="flex flex-col items-center justify-center py-12 text-gray-400 bg-gray-50 rounded-xl border border-dashed border-gray-200">
                <p className="text-sm font-medium text-gray-500">No commercial transactions found.</p>
              </div>
            ) : (
              <div className="flex flex-col lg:flex-row gap-6">

                {/* Left Column: Big Number & Details */}
                <div className="flex-1 flex flex-col justify-between space-y-6">
                  <div className="bg-gradient-to-br from-indigo-600 to-indigo-800 rounded-2xl p-6 text-white shadow-md relative overflow-hidden">
                    <div className="absolute top-0 right-0 -mr-8 -mt-8 w-32 h-32 rounded-full bg-white opacity-10 blur-2xl"></div>
                    <div className="relative z-10">
                      <p className="text-indigo-100 font-medium mb-1">Actual Worth</p>
                      <h2 className="text-4xl font-extrabold tracking-tight">
                        {recentTransaction.actual_worth_aed
                          ? new Intl.NumberFormat('en-AE', { style: 'currency', currency: 'AED', maximumFractionDigits: 0 }).format(recentTransaction.actual_worth_aed)
                          : 'N/A'}
                      </h2>
                      <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-white/20 text-white text-sm font-semibold mt-4 backdrop-blur-sm">
                        <TrendingUp size={16} /> Latest Transaction
                      </div>
                    </div>
                  </div>

                  <div className="bg-gray-50 rounded-2xl p-5 border border-gray-100 flex-1">
                    <h4 className="text-xs font-bold text-gray-500 mb-4 uppercase tracking-wider">Transaction Details</h4>
                    <div className="grid grid-cols-2 gap-y-5 gap-x-4">
                      <div className="flex items-start gap-3">
                        <div className="w-8 h-8 rounded-lg bg-indigo-50 text-indigo-600 flex items-center justify-center shrink-0"><Hash size={16} /></div>
                        <div className="min-w-0">
                          <p className="text-[11px] text-gray-500 font-medium uppercase">Transaction ID</p>
                          <p className="text-sm text-gray-900 font-bold truncate" title={recentTransaction.transaction_id}>{recentTransaction.transaction_id || '-'}</p>
                        </div>
                      </div>
                      <div className="flex items-start gap-3">
                        <div className="w-8 h-8 rounded-lg bg-emerald-50 text-emerald-600 flex items-center justify-center shrink-0"><Building size={16} /></div>
                        <div className="min-w-0">
                          <p className="text-[11px] text-gray-500 font-medium uppercase">Type</p>
                          <p className="text-sm text-gray-900 font-bold truncate" title={recentTransaction.property_type}>{recentTransaction.property_type || '-'}</p>
                        </div>
                      </div>
                      <div className="flex items-start gap-3">
                        <div className="w-8 h-8 rounded-lg bg-rose-50 text-rose-600 flex items-center justify-center shrink-0"><Calendar size={16} /></div>
                        <div className="min-w-0">
                          <p className="text-[11px] text-gray-500 font-medium uppercase">Date</p>
                          <p className="text-sm text-gray-900 font-bold truncate" title={recentTransaction.transaction_date}>{recentTransaction.transaction_date || '-'}</p>
                        </div>
                      </div>
                      <div className="flex items-start gap-3">
                        <div className="w-8 h-8 rounded-lg bg-amber-50 text-amber-600 flex items-center justify-center shrink-0"><MapPin size={16} /></div>
                        <div className="min-w-0">
                          <p className="text-[11px] text-gray-500 font-medium uppercase">Location</p>
                          <p className="text-sm text-gray-900 font-bold truncate" title={recentTransaction.location}>{recentTransaction.location || '-'}</p>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>

                {/* Right Column: Mini Bar Chart */}
                <div className="flex-1 lg:max-w-md">
                  <div className="bg-white rounded-2xl p-5 border border-gray-100 shadow-sm h-full flex flex-col relative overflow-hidden group">
                    <div className="absolute inset-0 bg-gradient-to-b from-gray-50/50 to-white/10 pointer-events-none"></div>
                    <div className="relative z-10 mb-6 flex justify-between items-start">
                      <div>
                        <p className="text-sm font-semibold text-gray-500 mb-1">Price per square meter</p>
                        <h3 className="text-2xl font-black text-gray-900">
                          {recentTransaction.meter_sale_price_aed
                            ? new Intl.NumberFormat('en-AE', { style: 'currency', currency: 'AED', maximumFractionDigits: 2 }).format(recentTransaction.meter_sale_price_aed)
                            : 'N/A'}
                        </h3>
                      </div>
                      <div className="w-10 h-10 rounded-full bg-indigo-50 border border-indigo-100 flex items-center justify-center">
                        <TrendingUp size={20} className="text-indigo-600" />
                      </div>
                    </div>

                    <div className="flex-1 min-h-[160px] relative z-10">
                      {priceTrendData.length > 0 ? (
                        <ResponsiveContainer width="100%" height="100%">
                          <BarChart
                            data={priceTrendData}
                            margin={{ top: 10, right: 0, left: -25, bottom: 0 }}
                          >
                            <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#f3f4f6" />
                            <XAxis
                              dataKey="month"
                              axisLine={false}
                              tickLine={false}
                              tick={{ fill: '#9ca3af', fontSize: 11, fontWeight: 500 }}
                              tickFormatter={(val) => {
                                // Format "YYYY-MM" to "MMM 'YY"
                                if (!val) return '';
                                const [year, month] = val.split('-');
                                const date = new Date(parseInt(year), parseInt(month) - 1);
                                return date.toLocaleDateString('en-US', { month: 'short', year: '2-digit' });
                              }}
                              dy={10}
                            />
                            <YAxis
                              axisLine={false}
                              tickLine={false}
                              tick={{ fill: '#9ca3af', fontSize: 11, fontWeight: 500 }}
                              tickFormatter={(val) => `${val / 1000}k`}
                            />
                            <Tooltip
                              cursor={{ fill: '#f9fafb' }}
                              contentStyle={{ borderRadius: '12px', border: '1px solid #f3f4f6', boxShadow: '0 10px 15px -3px rgb(0 0 0 / 0.1)', padding: '8px 12px' }}
                              itemStyle={{ color: '#111827', fontWeight: 600 }}
                              formatter={(value: number, name: string, props: any) => [
                                `AED ${value.toLocaleString()}`,
                                `Price/sqm (${props.payload.transactions_count} trans.)`
                              ]}
                              labelStyle={{ color: '#6b7280', fontSize: '12px', marginBottom: '4px' }}
                              labelFormatter={(label) => {
                                if (!label) return '';
                                const [year, month] = (label as string).split('-');
                                const date = new Date(parseInt(year), parseInt(month) - 1);
                                return date.toLocaleDateString('en-US', { month: 'long', year: 'numeric' });
                              }}
                            />
                            <Bar
                              dataKey="avg_meter_sale_price_aed"
                              radius={[6, 6, 0, 0]}
                              barSize={32}
                              animationDuration={1500}
                            >
                              {
                                priceTrendData.map((entry, index) => (
                                  <Cell
                                    key={`cell-${index}`}
                                    fill={index === priceTrendData.length - 1 ? '#4f46e5' : '#e0e7ff'}
                                    className="transition-all duration-300 hover:opacity-80"
                                  />
                                ))
                              }
                            </Bar>
                          </BarChart>
                        </ResponsiveContainer>
                      ) : (
                        <div className="h-full w-full flex items-center justify-center text-gray-400 text-sm">
                          Not enough trend data
                        </div>
                      )}
                    </div>
                  </div>
                </div>

              </div>
            )}
          </div>

          {/* Top Pending Projects */}
          <div className="bg-white p-6 rounded-xl shadow-sm border border-gray-100 min-w-0">
            <h3 className="text-lg font-semibold text-gray-900 mb-6">Top Pending Projects</h3>
            <div className="h-96 flex items-center justify-center">
              {isPieDataLoading ? (
                <div className="flex flex-col items-center justify-center text-gray-400">
                  <Loader2 size={32} className="animate-spin mb-4 text-indigo-500" />
                  <p className="text-sm font-medium text-gray-500">Loading projects...</p>
                </div>
              ) : (
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie
                      data={pieData}
                      cx="35%"
                      cy="50%"
                      innerRadius={80}
                      outerRadius={120}
                      paddingAngle={5}
                      dataKey="value_aed"
                      nameKey="project_name"
                    >
                      {pieData.map((entry, index) => (
                        <Cell key={`cell-${index}`} fill={COLORS[index % COLORS.length]} />
                      ))}
                    </Pie>
                    <Tooltip
                      contentStyle={{ borderRadius: '8px', border: 'none', boxShadow: '0 4px 6px -1px rgb(0 0 0 / 0.1)' }}
                      formatter={(value: number, name: string) => [
                        new Intl.NumberFormat('en-AE', { style: 'currency', currency: 'AED' }).format(value),
                        name
                      ]}
                    />
                    <Legend layout="vertical" verticalAlign="middle" align="right" iconType="circle" wrapperStyle={{ paddingRight: '20px' }} />
                  </PieChart>
                </ResponsiveContainer>
              )}
            </div>
          </div>

        </div>
      </div>
    </div>
  );
}
