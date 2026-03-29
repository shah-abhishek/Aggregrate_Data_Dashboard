import { useState, useEffect, useCallback } from 'react';
import { RefreshCw, ArrowRightLeft, TrendingUp } from 'lucide-react';

const POPULAR_CURRENCIES = [
  { code: 'USD', name: 'US Dollar', flag: '🇺🇸' },
  { code: 'EUR', name: 'Euro', flag: '🇪🇺' },
  { code: 'GBP', name: 'British Pound', flag: '🇬🇧' },
  { code: 'INR', name: 'Indian Rupee', flag: '🇮🇳' },
  { code: 'PKR', name: 'Pakistani Rupee', flag: '🇵🇰' },
  { code: 'BDT', name: 'Bangladeshi Taka', flag: '🇧🇩' },
  { code: 'EGP', name: 'Egyptian Pound', flag: '🇪🇬' },
  { code: 'SAR', name: 'Saudi Riyal', flag: '🇸🇦' },
  { code: 'QAR', name: 'Qatari Riyal', flag: '🇶🇦' },
  { code: 'KWD', name: 'Kuwaiti Dinar', flag: '🇰🇼' },
  { code: 'BHD', name: 'Bahraini Dinar', flag: '🇧🇭' },
  { code: 'OMR', name: 'Omani Rial', flag: '🇴🇲' },
  { code: 'CNY', name: 'Chinese Yuan', flag: '🇨🇳' },
  { code: 'RUB', name: 'Russian Ruble', flag: '🇷🇺' },
  { code: 'CAD', name: 'Canadian Dollar', flag: '🇨🇦' },
  { code: 'AUD', name: 'Australian Dollar', flag: '🇦🇺' },
  { code: 'CHF', name: 'Swiss Franc', flag: '🇨🇭' },
  { code: 'JPY', name: 'Japanese Yen', flag: '🇯🇵' },
];

function formatAmount(amount: number, code: string): string {
  const decimals = ['KWD', 'BHD', 'OMR'].includes(code) ? 3 : ['JPY', 'PKR', 'INR', 'BDT', 'RUB', 'EGP'].includes(code) ? 0 : 2;
  return amount.toLocaleString('en-US', { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
}

export function CurrencyCalculator({ compact }: { compact?: boolean } = {}) {
  const [rates, setRates] = useState<Record<string, number>>({});
  const [amount, setAmount] = useState<string>('100000');
  const [fromCurrency, setFromCurrency] = useState<'AED' | string>('AED');
  const [toCurrency, setToCurrency] = useState<string>('USD');
  const [lastUpdated, setLastUpdated] = useState<string>('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchRates = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      // Primary: exchangerate-api.com (free, no key, supports AED base)
      const res = await fetch('https://api.exchangerate-api.com/v4/latest/AED');
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setRates({ AED: 1, ...data.rates });
      setLastUpdated(new Date().toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit' }));
    } catch (primaryErr) {
      // Fallback: open.er-api.com
      try {
        const res2 = await fetch('https://open.er-api.com/v6/latest/AED');
        if (!res2.ok) throw new Error(`HTTP ${res2.status}`);
        const data2 = await res2.json();
        setRates({ AED: 1, ...data2.rates });
        setLastUpdated(new Date().toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit' }));
      } catch {
        setError('Could not fetch live rates. Showing approximate rates.');
        setRates({
          AED: 1, USD: 0.2723, EUR: 0.2511, GBP: 0.2147, INR: 22.76,
          PKR: 75.8, BDT: 29.9, EGP: 13.3, SAR: 1.021, QAR: 0.991,
          KWD: 0.0835, BHD: 0.1027, OMR: 0.1049, CNY: 1.976,
          RUB: 24.8, CAD: 0.374, AUD: 0.420, CHF: 0.245, JPY: 41.2,
        });
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { fetchRates(); }, [fetchRates]);

  const numAmount = parseFloat(amount.replace(/,/g, '')) || 0;

  // Convert: fromCurrency → AED → toCurrency
  const toAED = fromCurrency === 'AED' ? numAmount : numAmount / (rates[fromCurrency] || 1);
  const converted = toCurrency === 'AED' ? toAED : toAED * (rates[toCurrency] || 1);

  const swap = () => {
    setFromCurrency(toCurrency);
    setToCurrency(fromCurrency);
  };

  const allCurrencies = [{ code: 'AED', name: 'UAE Dirham', flag: '🇦🇪' }, ...POPULAR_CURRENCIES];

  return (
    <div className={`w-full ${compact ? 'px-4 py-4' : 'max-w-3xl mx-auto px-4 py-8'}`}>
      {/* Header */}
      <div className={`${compact ? 'mb-4' : 'mb-6'} flex items-center justify-between`}>
        {!compact && (
          <div>
            <h1 className="text-2xl font-bold text-gray-900">AED Currency Calculator</h1>
            <p className="text-sm text-gray-500 mt-0.5">Live rates · UAE Dirham converter</p>
          </div>
        )}
        <button
          onClick={fetchRates}
          disabled={loading}
          className={`flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-indigo-600 bg-indigo-50 hover:bg-indigo-100 rounded-lg transition-colors disabled:opacity-50 ${compact ? 'ml-auto' : ''}`}
        >
          <RefreshCw size={13} className={loading ? 'animate-spin' : ''} />
          Refresh
        </button>
      </div>

      {error && (
        <div className="mb-4 px-4 py-2.5 bg-amber-50 border border-amber-200 text-amber-700 text-xs rounded-xl">
          ⚠ {error}
        </div>
      )}

      {/* Calculator card */}
      <div className={`bg-white rounded-2xl border border-gray-100 shadow-sm ${compact ? 'p-4 mb-4' : 'p-6 mb-6'}`}>
        <div className="flex flex-col gap-3">
          {/* From */}
          <div className="flex-1">
            <label className="block text-xs font-semibold text-gray-500 mb-1.5 uppercase tracking-wide">Amount</label>
            <div className="flex gap-2">
              <input
                type="text"
                inputMode="decimal"
                value={amount}
                onChange={e => setAmount(e.target.value.replace(/[^0-9.]/g, ''))}
                className={`flex-1 min-w-0 border border-gray-200 rounded-xl focus:outline-none focus:ring-2 focus:ring-indigo-400 focus:border-transparent font-semibold ${compact ? 'px-3 py-2 text-sm' : 'px-4 py-3 text-lg'}`}
                placeholder="100000"
              />
              <select
                value={fromCurrency}
                onChange={e => setFromCurrency(e.target.value)}
                className={`shrink-0 border border-gray-200 rounded-xl font-medium focus:outline-none focus:ring-2 focus:ring-indigo-400 bg-white ${compact ? 'w-20 px-1 py-2 text-xs' : 'px-3 py-3 text-sm'}`}
              >
                {allCurrencies.map(c => (
                  <option key={c.code} value={c.code}>{c.flag} {c.code}</option>
                ))}
              </select>
            </div>
          </div>

          {/* Swap button */}
          <button
            onClick={swap}
            className="self-center p-2 rounded-full bg-indigo-50 hover:bg-indigo-100 text-indigo-600 transition-colors shrink-0"
            title="Swap currencies"
          >
            <ArrowRightLeft size={15} />
          </button>

          {/* To */}
          <div className="flex-1">
            <label className="block text-xs font-semibold text-gray-500 mb-1.5 uppercase tracking-wide">Convert to</label>
            <div className="flex gap-2">
              <div className={`flex-1 min-w-0 bg-indigo-50 border border-indigo-100 rounded-xl text-indigo-800 font-semibold truncate ${compact ? 'px-3 py-2 text-sm' : 'px-4 py-3 text-lg'}`}>
                {loading ? '...' : formatAmount(converted, toCurrency)}
              </div>
              <select
                value={toCurrency}
                onChange={e => setToCurrency(e.target.value)}
                className={`shrink-0 border border-gray-200 rounded-xl font-medium focus:outline-none focus:ring-2 focus:ring-indigo-400 bg-white ${compact ? 'w-20 px-1 py-2 text-xs' : 'px-3 py-3 text-sm'}`}
              >
                {allCurrencies.map(c => (
                  <option key={c.code} value={c.code}>{c.flag} {c.code}</option>
                ))}
              </select>
            </div>
          </div>
        </div>

        {/* Rate line */}
        {!loading && rates[toCurrency] && (
          <p className="mt-3 text-xs text-gray-400 text-center">
            1 {fromCurrency} = {formatAmount(
              fromCurrency === 'AED'
                ? (rates[toCurrency] || 1)
                : (rates[toCurrency] || 1) / (rates[fromCurrency] || 1),
              toCurrency
            )} {toCurrency}
            {lastUpdated && <span className="ml-2">· Updated {lastUpdated}</span>}
          </p>
        )}
      </div>

      {/* Quick conversion grid — all currencies from 1 AED equivalent of entered amount */}
      <div className="mb-3 flex items-center gap-2">
        <TrendingUp size={14} className="text-indigo-500" />
        <h2 className="text-sm font-semibold text-gray-700">
          {numAmount.toLocaleString()} {fromCurrency} in all currencies
        </h2>
      </div>

      <div className={`grid gap-2 ${compact ? 'grid-cols-1' : 'grid-cols-1 sm:grid-cols-2 gap-3'}`}>
        {POPULAR_CURRENCIES.map(currency => {
          if (currency.code === fromCurrency) return null;
          const rate = rates[currency.code];
          if (!rate) return null;
          const value = fromCurrency === 'AED'
            ? numAmount * rate
            : (numAmount / (rates[fromCurrency] || 1)) * rate;

          return (
            <button
              key={currency.code}
              onClick={() => setToCurrency(currency.code)}
              className={`flex items-center justify-between px-4 py-3 rounded-xl border transition-all text-left ${
                toCurrency === currency.code
                  ? 'border-indigo-300 bg-indigo-50 shadow-sm'
                  : 'border-gray-100 bg-white hover:border-indigo-200 hover:bg-indigo-50/40'
              }`}
            >
              <div className="flex items-center gap-2.5">
                <span className="text-xl leading-none">{currency.flag}</span>
                <div>
                  <p className="text-xs font-semibold text-gray-700">{currency.code}</p>
                  <p className="text-[10px] text-gray-400">{currency.name}</p>
                </div>
              </div>
              <div className="text-right">
                <p className="text-sm font-bold text-gray-900">
                  {loading ? '—' : formatAmount(value, currency.code)}
                </p>
                <p className="text-[10px] text-gray-400">
                  1 AED = {loading ? '—' : formatAmount(rate, currency.code)}
                </p>
              </div>
            </button>
          );
        })}
      </div>

      <p className="mt-6 text-center text-[11px] text-gray-400">
        Rates sourced from ExchangeRate-API. For reference only — not financial advice.
      </p>
    </div>
  );
}
