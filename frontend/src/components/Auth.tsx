import React, { useState, useEffect } from 'react';
import { Activity, Mail, Lock, User, ArrowRight, KeyRound } from 'lucide-react';
import { useTranslation } from 'react-i18next';

interface AuthProps {
  onLogin: () => void;
}

type AuthView = 'login' | 'register' | 'forgot-password' | 'reset-password';

export function Auth({ onLogin }: AuthProps) {
  const { t } = useTranslation();
  const [view, setView] = useState<AuthView>('login');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [name, setName] = useState('');
  const [token, setToken] = useState('');
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [rememberMe, setRememberMe] = useState(false);
  const [devToken, setDevToken] = useState('');
  const [devResetLink, setDevResetLink] = useState('');

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const tokenParam = params.get('token');
    if (tokenParam) { setView('reset-password'); setToken(tokenParam); }
  }, []);

  const clearMessages = () => { setError(''); setSuccess(''); setDevToken(''); setDevResetLink(''); };
  const handleViewChange = (newView: AuthView) => { setView(newView); clearMessages(); };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    clearMessages();

    if (view === 'login' || view === 'register') {
      if (!email || !password || (view === 'register' && !name)) { setError(t('auth.err_fill_all')); return; }
    } else if (view === 'forgot-password') {
      if (!email) { setError(t('auth.err_enter_email')); return; }
    } else if (view === 'reset-password') {
      if (!token || !password || !confirmPassword) { setError(t('auth.err_fill_all')); return; }
      if (password !== confirmPassword) { setError(t('auth.err_passwords_no_match')); return; }
    }

    if (view === 'register' || view === 'reset-password') {
      if (password.length < 8) { setError(t('auth.err_password_length')); return; }
      if (password.includes(' ')) { setError(t('auth.err_password_spaces')); return; }
    }

    setIsLoading(true);
    try {
      if (view === 'login') {
        const response = await fetch(`${import.meta.env.VITE_API_BASE_URL}/auth/login`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ email, password }),
        });
        const data = await response.json();
        if (!response.ok) throw new Error(parseError(data, 'Login failed'));
        const storage = rememberMe ? localStorage : sessionStorage;
        if (data.access_token) storage.setItem('access_token', data.access_token);
        if (data.user) storage.setItem('user', JSON.stringify(data.user));
        onLogin();
      } else if (view === 'register') {
        const response = await fetch(`${import.meta.env.VITE_API_BASE_URL}/auth/register`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ email, password, full_name: name }),
        });
        const data = await response.json();
        if (!response.ok) throw new Error(parseError(data, 'Registration failed'));
        setSuccess(t('auth.success_register')); setView('login'); setPassword('');
      } else if (view === 'forgot-password') {
        const response = await fetch(`${import.meta.env.VITE_API_BASE_URL}/auth/forgot-password`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ email }),
        });
        const data = await response.json();
        if (!response.ok) throw new Error(parseError(data, 'Failed to process request'));
        setSuccess(data.message || 'If the email exists, a reset token has been generated.');
        if (data.reset_token) { setDevToken(data.reset_token); }
        if (data.reset_link) { setDevResetLink(data.reset_link); }
      } else if (view === 'reset-password') {
        const response = await fetch(`${import.meta.env.VITE_API_BASE_URL}/auth/reset-password`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ token, new_password: password }),
        });
        const data = await response.json();
        if (!response.ok) throw new Error(parseError(data, 'Invalid or expired reset token'));
        setSuccess(t('auth.success_reset')); setView('login'); setPassword(''); setConfirmPassword(''); setToken('');
        window.history.replaceState({}, document.title, window.location.pathname);
      }
    } catch (err: any) {
      setError(err.message || 'An error occurred. Please try again.');
    } finally { setIsLoading(false); }
  };

  const parseError = (data: any, fallback: string) => {
    if (Array.isArray(data.detail)) return data.detail.map((err: any) => err.msg).join(', ');
    if (typeof data.detail === 'string') return data.detail;
    return data.message || fallback;
  };

  return (
    <div className="min-h-screen w-full flex items-center justify-center bg-gray-50 p-4 font-sans">
      <div className="max-w-md w-full bg-white rounded-2xl shadow-xl border border-gray-100 p-8">
        <div className="flex flex-col items-center mb-8">
          <div className="w-12 h-12 bg-indigo-600 rounded-xl flex items-center justify-center text-white mb-4 shadow-md">
            <Activity size={28} />
          </div>
          <h2 className="text-2xl font-bold text-gray-900">
            {view === 'login' && t('auth.welcome_back')}
            {view === 'register' && t('auth.create_account')}
            {view === 'forgot-password' && t('auth.reset_password')}
            {view === 'reset-password' && t('auth.enter_new_password')}
          </h2>
          <p className="text-gray-500 mt-2 text-sm text-center">
            {view === 'login' && t('auth.subtitle_login')}
            {view === 'register' && t('auth.subtitle_register')}
            {view === 'forgot-password' && t('auth.subtitle_forgot')}
            {view === 'reset-password' && t('auth.subtitle_reset')}
          </p>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          {error && <div className="p-3 bg-red-50 border border-red-200 text-red-600 rounded-lg text-sm">{error}</div>}
          {success && <div className="p-3 bg-green-50 border border-green-200 text-green-600 rounded-lg text-sm">{success}</div>}
          {devToken && (
            <div className="p-3 bg-yellow-50 border border-yellow-200 text-yellow-800 rounded-lg text-xs break-all mt-2 space-y-2">
              <div><strong>{t('auth.dev_token_label')}</strong> {devToken}</div>
              {devResetLink && (
                <a href={devResetLink} className="inline-block px-3 py-1 bg-yellow-100 hover:bg-yellow-200 text-yellow-900 font-medium rounded transition-colors">
                  {t('auth.open_reset_link')}
                </a>
              )}
            </div>
          )}

          {view === 'register' && (
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">{t('auth.label_name')}</label>
              <div className="relative">
                <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-gray-400"><User size={18} /></div>
                <input type="text" value={name} onChange={e => setName(e.target.value)}
                  className="block w-full pl-10 pr-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-indigo-600 focus:border-transparent sm:text-sm"
                  placeholder={t('auth.placeholder_name')} required />
              </div>
            </div>
          )}

          {(view === 'login' || view === 'register' || view === 'forgot-password') && (
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">{t('auth.label_email')}</label>
              <div className="relative">
                <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-gray-400"><Mail size={18} /></div>
                <input type="email" value={email} onChange={e => setEmail(e.target.value)}
                  className="block w-full pl-10 pr-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-indigo-600 focus:border-transparent sm:text-sm"
                  placeholder={t('auth.placeholder_email')} required />
              </div>
            </div>
          )}

          {view === 'reset-password' && (
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">{t('auth.label_reset_token')}</label>
              <div className="relative">
                <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-gray-400"><KeyRound size={18} /></div>
                <input type="text" value={token} onChange={e => setToken(e.target.value)}
                  className="block w-full pl-10 pr-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-indigo-600 focus:border-transparent sm:text-sm"
                  placeholder={t('auth.placeholder_reset_token')} required />
              </div>
            </div>
          )}

          {(view === 'login' || view === 'register' || view === 'reset-password') && (
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">
                {view === 'reset-password' ? t('auth.label_new_password') : t('auth.label_password')}
              </label>
              <div className="relative">
                <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-gray-400"><Lock size={18} /></div>
                <input type="password" value={password} onChange={e => setPassword(e.target.value)}
                  className="block w-full pl-10 pr-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-indigo-600 focus:border-transparent sm:text-sm"
                  placeholder={t('auth.placeholder_password')} required />
              </div>
            </div>
          )}

          {view === 'reset-password' && (
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">{t('auth.label_confirm_password')}</label>
              <div className="relative">
                <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-gray-400"><Lock size={18} /></div>
                <input type="password" value={confirmPassword} onChange={e => setConfirmPassword(e.target.value)}
                  className="block w-full pl-10 pr-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-indigo-600 focus:border-transparent sm:text-sm"
                  placeholder={t('auth.placeholder_password')} required />
              </div>
            </div>
          )}

          {view === 'login' && (
            <div className="flex items-center justify-between mt-2">
              <div className="flex items-center">
                <input id="remember-me" type="checkbox" checked={rememberMe} onChange={e => setRememberMe(e.target.checked)}
                  className="h-4 w-4 text-indigo-600 focus:ring-indigo-500 border-gray-300 rounded" />
                <label htmlFor="remember-me" className="ml-2 block text-sm text-gray-900">{t('auth.label_remember')}</label>
              </div>
              <button type="button" onClick={() => handleViewChange('forgot-password')}
                className="text-sm font-medium text-indigo-600 hover:text-indigo-500">
                {t('auth.forgot_password')}
              </button>
            </div>
          )}

          <button type="submit" disabled={isLoading}
            className="w-full flex justify-center items-center gap-2 py-2.5 px-4 border border-transparent rounded-lg shadow-sm text-sm font-medium text-white bg-indigo-600 hover:bg-indigo-700 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-indigo-500 mt-6 transition-colors disabled:opacity-50 disabled:cursor-not-allowed">
            {isLoading ? t('auth.btn_processing') : (
              <>
                {view === 'login' && t('auth.btn_sign_in')}
                {view === 'register' && t('auth.btn_register')}
                {view === 'forgot-password' && t('auth.btn_send_reset')}
                {view === 'reset-password' && t('auth.btn_reset_password')}
              </>
            )}
            {!isLoading && <ArrowRight size={16} />}
          </button>
        </form>

        <div className="mt-6 text-center">
          <p className="text-sm text-gray-600">
            {view === 'login' && (<>{t('auth.no_account')}{' '}<button type="button" onClick={() => handleViewChange('register')} className="font-medium text-indigo-600 hover:text-indigo-500 focus:outline-none">{t('auth.sign_up')}</button></>)}
            {view === 'register' && (<>{t('auth.have_account')}{' '}<button type="button" onClick={() => handleViewChange('login')} className="font-medium text-indigo-600 hover:text-indigo-500 focus:outline-none">{t('auth.log_in')}</button></>)}
            {(view === 'forgot-password' || view === 'reset-password') && (<>{t('auth.remember_password')}{' '}<button type="button" onClick={() => handleViewChange('login')} className="font-medium text-indigo-600 hover:text-indigo-500 focus:outline-none">{t('auth.back_to_login')}</button></>)}
          </p>
        </div>
      </div>
    </div>
  );
}
