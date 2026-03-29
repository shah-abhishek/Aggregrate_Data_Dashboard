import React, { useState, useEffect } from 'react';
import {
    User, Globe, Target, DollarSign, MapPin, Clock,
    LayoutTemplate, Shield, Save, CheckCircle2,
    AlertTriangle, Edit3, X, Brain
} from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { UserProfile } from './WelcomeModal';

interface MemoryDashboardProps {
    onClose?: () => void;
    onDelete?: () => void;
    minimal?: boolean;
}

const PURPOSES_KEYS: Record<string, string> = {
    investment_financial: 'onboarding.purpose_investment',
    residential_living: 'onboarding.purpose_residential',
    commercial_business: 'onboarding.purpose_commercial',
    visa_residency: 'onboarding.purpose_visa',
    travel_tourism: 'onboarding.purpose_travel',
    general_research: 'onboarding.purpose_research',
};

const LANGUAGES: Record<string, string> = {
    en: 'English', ar: 'العربية', fr: 'Français', zh: '中文', hi: 'हिन्दी', ur: 'اردو'
};

const Section = ({ title, icon: Icon, children }: { title: string; icon: React.ElementType; children: React.ReactNode }) => (
    <div className="bg-white rounded-xl border border-gray-100 shadow-sm overflow-hidden">
        <div className="flex items-center gap-2 px-5 py-3.5 border-b border-gray-100 bg-gray-50">
            <Icon size={15} className="text-indigo-500" />
            <h3 className="text-sm font-semibold text-gray-700">{title}</h3>
        </div>
        <div className="p-5">{children}</div>
    </div>
);

// ── AddEntityForm ─────────────────────────────────────────────────────────────
function AddEntityForm({ onAdd }: { onAdd: (e: { type: string; value: string }) => void }) {
    const [type, setType] = useState('zone');
    const [value, setValue] = useState('');
    return (
        <div className="flex gap-2 mt-2 flex-wrap">
            <select
                value={type}
                onChange={e => setType(e.target.value)}
                className="text-xs border border-gray-200 rounded-lg px-2 py-1 focus:ring-1 focus:ring-indigo-500 bg-white"
            >
                <option value="zone">Zone</option>
                <option value="project">Project</option>
                <option value="developer">Developer</option>
                <option value="asset_class">Asset Class</option>
            </select>
            <input
                value={value}
                onChange={e => setValue(e.target.value)}
                placeholder="e.g. Business Bay"
                className="flex-1 min-w-[120px] text-xs border border-gray-200 rounded-lg px-2 py-1 focus:ring-1 focus:ring-indigo-500"
            />
            <button
                onClick={() => {
                    if (value.trim()) {
                        onAdd({ type, value: value.trim() });
                        setValue('');
                    }
                }}
                className="text-xs px-3 py-1 bg-indigo-600 text-white rounded-lg hover:bg-indigo-700 transition-colors"
            >
                + Add
            </button>
        </div>
    );
}

export function MemoryDashboard({ onClose, onDelete, minimal = false }: MemoryDashboardProps) {
    const { t, i18n } = useTranslation();
    const [profile, setProfile] = useState<UserProfile | null>(null);
    const [isSaving, setIsSaving] = useState(false);
    const [saved, setSaved] = useState(false);
    const [showDeleteConfirm, setShowDeleteConfirm] = useState(false);

    // Agent memory profile state
    const [agentProfile, setAgentProfile] = useState<{
        risk_tolerance_score: number;
        tracked_entities: { type: string; value: string }[];
        compressed_history: string | null;
    } | null>(null);

    useEffect(() => {
        const raw = localStorage.getItem('user_profile');
        if (raw) { try { setProfile(JSON.parse(raw)); } catch { /**/ } }
    }, []);

    // Fetch agent memory profile on mount
    useEffect(() => {
        const token = localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
        if (!token) return;
        fetch(`${import.meta.env.VITE_API_BASE_URL}/memory/profile`, {
            headers: { Authorization: `Bearer ${token}` },
        })
            .then(r => r.ok ? r.json() : null)
            .then(data => {
                const profile = data?.profile ?? {};
                setAgentProfile({
                    risk_tolerance_score: profile.risk_tolerance_score ?? 0.5,
                    tracked_entities: Array.isArray(profile.tracked_entities) ? profile.tracked_entities : [],
                    compressed_history: profile.compressed_history ?? null
                });
            })
            .catch(() => setAgentProfile({ risk_tolerance_score: 0.5, tracked_entities: [], compressed_history: null }));
    }, []);

    const handleSave = async () => {
        if (!profile) return;
        setIsSaving(true);
        localStorage.setItem('user_profile', JSON.stringify(profile));
        localStorage.setItem('language_preference', profile.language_preference);
        if (profile.language_preference !== i18n.language) {
            i18n.changeLanguage(profile.language_preference);
        }
        try {
            const token = localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
            const headers: Record<string, string> = { 'Content-Type': 'application/json', ...(token ? { 'Authorization': `Bearer ${token}` } : {}) };
            await fetch(`${import.meta.env.VITE_API_BASE_URL}/users/preferences`, {
                method: 'POST',
                headers,
                body: JSON.stringify(profile),
            });
            if (agentProfile && token) {
                await fetch(`${import.meta.env.VITE_API_BASE_URL}/memory/profile`, {
                    method: 'PUT',
                    headers,
                    body: JSON.stringify(agentProfile),
                });
            }
        } catch { /**/ } finally {
            setIsSaving(false);
            setSaved(true);
            setTimeout(() => setSaved(false), 2500);
        }
    };

    const handleDeleteAll = async () => {
        const token = localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
        try {
            if (token) {
                await fetch(`${import.meta.env.VITE_API_BASE_URL}/users/memory`, {
                    method: 'DELETE', headers: { 'Authorization': `Bearer ${token}` }
                });
            }
        } catch { /**/ }
        localStorage.removeItem('user_profile');
        localStorage.removeItem('language_preference');
        localStorage.removeItem('has_completed_onboarding');
        setProfile(null);
        if (onDelete) onDelete();
    };


    const toggle = (field: 'property_type' | 'location_preferences', val: string) => {
        if (!profile) return;
        const arr = profile[field];
        setProfile({ ...profile, [field]: arr.includes(val) ? arr.filter(v => v !== val) : [...arr, val] });
    };

    if (!profile) {
        return (
            <div className="flex-1 overflow-y-auto p-8 bg-gray-50">
                <div className="max-w-2xl mx-auto text-center py-16">
                    <div className="w-16 h-16 bg-gray-100 rounded-full flex items-center justify-center mx-auto mb-4">
                        <User size={28} className="text-gray-400" />
                    </div>
                    <h2 className="text-xl font-bold text-gray-700 mb-2">{t('memory.no_profile_title')}</h2>
                    <p className="text-gray-400 text-sm">{t('memory.no_profile_desc')}</p>
                </div>
            </div>
        );
    }

    const RESPONSE_STYLE_KEYS: Record<string, string> = {
        short_summary: 'onboarding.style_short',
        step_by_step: 'onboarding.style_step',
        long_summary: 'onboarding.style_detailed',
    };

    return (
        <div className={minimal ? "flex flex-col gap-6" : "flex-1 overflow-y-auto bg-gray-50 p-8"}>
            <div className={minimal ? "space-y-6" : "max-w-2xl mx-auto space-y-6"}>
                {!minimal && (
                    <div className="flex items-center justify-between">
                        <div>
                            <h1 className="text-2xl font-bold text-gray-900">{t('memory.title')}</h1>
                            <p className="text-gray-500 text-sm mt-1">{t('memory.subtitle')}</p>
                        </div>
                        {onClose && (
                            <button onClick={onClose} className="p-2 text-gray-400 hover:text-gray-600 hover:bg-gray-200 rounded-lg transition-colors">
                                <X size={18} />
                            </button>
                        )}
                    </div>
                )}

                <Section title={t('memory.section_purpose')} icon={Target}>
                    <div className="flex flex-wrap gap-2">
                        {Object.entries(PURPOSES_KEYS).map(([id, key]) => (
                            <button key={id} onClick={() => setProfile({ ...profile, purpose_primary: id })}
                                className={`px-3 py-1.5 rounded-full text-xs font-medium border transition-all ${profile.purpose_primary === id
                                    ? 'bg-indigo-600 text-white border-indigo-600' : 'border-gray-200 text-gray-600 hover:border-indigo-400'}`}>
                                {t(key)}
                            </button>
                        ))}
                    </div>
                </Section>

                <Section title={t('memory.section_property')} icon={LayoutTemplate}>
                    <div className="flex flex-wrap gap-2">
                        {['Apartment', 'Villa', 'Townhouse', 'Office', 'Retail', 'Land', 'Penthouse'].map(tp => (
                            <button key={tp} onClick={() => toggle('property_type', tp)}
                                className={`px-3 py-1.5 rounded-full text-xs font-medium border transition-all ${profile.property_type?.includes(tp)
                                    ? 'bg-indigo-600 text-white border-indigo-600' : 'border-gray-200 text-gray-600 hover:border-indigo-400'}`}>
                                {tp}
                            </button>
                        ))}
                    </div>
                </Section>

                <Section title={t('memory.section_locations')} icon={MapPin}>
                    <div className="flex flex-wrap gap-2">
                        {['Downtown Dubai', 'Dubai Marina', 'Business Bay', 'Palm Jumeirah', 'Jumeirah', 'Arabian Ranches', 'Dubai Hills', 'JVC', 'Deira', 'Other'].map(l => (
                            <button key={l} onClick={() => toggle('location_preferences', l)}
                                className={`px-3 py-1.5 rounded-full text-xs font-medium border transition-all ${profile.location_preferences?.includes(l)
                                    ? 'bg-indigo-600 text-white border-indigo-600' : 'border-gray-200 text-gray-600 hover:border-indigo-400'}`}>
                                {l}
                            </button>
                        ))}
                    </div>
                </Section>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-6">
                    <Section title={t('memory.section_budget')} icon={DollarSign}>
                        <div className="flex flex-wrap gap-2">
                            {['Under AED 500K', 'AED 500K – 1M', 'AED 1M – 3M', 'AED 3M – 10M', 'Above AED 10M', 'Not sure yet'].map(b => (
                                <button key={b} onClick={() => setProfile({ ...profile, budget_aed: b })}
                                    className={`px-3 py-1.5 rounded-full text-xs font-medium border transition-all ${profile.budget_aed === b
                                        ? 'bg-indigo-600 text-white border-indigo-600' : 'border-gray-200 text-gray-600 hover:border-indigo-400'}`}>
                                    {b}
                                </button>
                            ))}
                        </div>
                    </Section>

                    <Section title={t('memory.section_timeline')} icon={Clock}>
                        <div className="flex flex-wrap gap-2">
                            {['Immediately', 'Within 3 months', '3 – 6 months', '6 – 12 months', 'Over a year', 'Just exploring'].map(tl => (
                                <button key={tl} onClick={() => setProfile({ ...profile, timeline: tl })}
                                    className={`px-3 py-1.5 rounded-full text-xs font-medium border transition-all ${profile.timeline === tl
                                        ? 'bg-indigo-600 text-white border-indigo-600' : 'border-gray-200 text-gray-600 hover:border-indigo-400'}`}>
                                    {tl}
                                </button>
                            ))}
                        </div>
                    </Section>
                </div>

                <Section title={t('memory.section_language')} icon={Globe}>
                    <div className="space-y-4">
                        <div>
                            <p className="text-xs font-semibold text-gray-500 mb-2">{t('memory.lang_label')}</p>
                            <div className="flex flex-wrap gap-2">
                                {Object.entries(LANGUAGES).map(([code, label]) => (
                                    <button key={code} onClick={() => setProfile({ ...profile, language_preference: code })}
                                        className={`px-3 py-1.5 rounded-full text-xs font-medium border transition-all ${profile.language_preference === code
                                            ? 'bg-indigo-600 text-white border-indigo-600' : 'border-gray-200 text-gray-600 hover:border-indigo-400'}`}>
                                        {label}
                                    </button>
                                ))}
                            </div>
                        </div>
                        <div>
                            <p className="text-xs font-semibold text-gray-500 mb-2">{t('memory.style_label')}</p>
                            <div className="flex flex-wrap gap-2">
                                {Object.entries(RESPONSE_STYLE_KEYS).map(([value, key]) => (
                                    <button key={value} onClick={() => setProfile({ ...profile, response_style: value as any })}
                                        className={`px-3 py-1.5 rounded-full text-xs font-medium border transition-all ${profile.response_style === value
                                            ? 'bg-indigo-600 text-white border-indigo-600' : 'border-gray-200 text-gray-600 hover:border-indigo-400'}`}>
                                        {t(key)}
                                    </button>
                                ))}
                            </div>
                        </div>
                    </div>
                </Section>

                <Section title={t('memory.section_privacy')} icon={Shield}>
                    <div className="space-y-3">
                        <label className="flex items-start gap-3 cursor-pointer">
                            <input type="checkbox" checked={profile.consent_save_preferences}
                                onChange={e => setProfile({ ...profile, consent_save_preferences: e.target.checked })}
                                className="mt-0.5 text-indigo-600 focus:ring-indigo-500 rounded" />
                            <div>
                                <span className="text-sm font-medium text-gray-700">{t('memory.consent_save')}</span>
                                <p className="text-xs text-gray-400 mt-0.5">{t('memory.consent_save_desc')}</p>
                            </div>
                        </label>
                        <label className="flex items-start gap-3 cursor-pointer">
                            <input type="checkbox" checked={profile.consent_improve_assistant}
                                onChange={e => setProfile({ ...profile, consent_improve_assistant: e.target.checked })}
                                className="mt-0.5 text-indigo-600 focus:ring-indigo-500 rounded" />
                            <div>
                                <span className="text-sm font-medium text-gray-700">{t('memory.consent_improve')}</span>
                                <p className="text-xs text-gray-400 mt-0.5">{t('memory.consent_improve_desc')}</p>
                            </div>
                        </label>
                    </div>
                </Section>

                {/* ── Agent Memory Profile ─────────────────────────────────── */}
                {agentProfile !== null && (
                    <Section title="Agent Memory Profile" icon={Brain}>
                        {/* Risk Tolerance slider */}
                        <div className="space-y-2 mb-5">
                            <p className="text-xs font-semibold text-gray-500">
                                Risk Tolerance — {Math.round((agentProfile.risk_tolerance_score ?? 0.5) * 100)}%
                            </p>
                            <input
                                type="range"
                                min={0} max={1} step={0.05}
                                value={agentProfile.risk_tolerance_score ?? 0.5}
                                onChange={e => setAgentProfile({
                                    ...agentProfile,
                                    risk_tolerance_score: parseFloat(e.target.value)
                                })}
                                className="w-full accent-violet-600"
                            />
                            <div className="flex justify-between text-[10px] text-gray-400">
                                <span>Conservative</span>
                                <span>Balanced</span>
                                <span>Aggressive</span>
                            </div>
                        </div>

                        {/* Tracked Entities */}
                        <div className="space-y-2">
                            <p className="text-xs font-semibold text-gray-500">Tracked Portfolio Entities</p>
                            <div className="flex flex-wrap gap-2">
                                {Array.isArray(agentProfile.tracked_entities) && agentProfile.tracked_entities.map((ent, i) => (
                                    <span
                                        key={i}
                                        className="flex items-center gap-1 px-2 py-1 bg-violet-100 text-violet-700 rounded-full text-xs font-medium"
                                    >
                                        <span className="capitalize text-violet-500 text-[10px]">{ent.type}:</span>
                                        {ent.value}
                                        <button
                                            onClick={() => setAgentProfile({
                                                ...agentProfile,
                                                tracked_entities: agentProfile.tracked_entities.filter((_, j) => j !== i)
                                            })}
                                            className="ml-1 hover:text-red-500 transition-colors leading-none"
                                            aria-label="Remove entity"
                                        >
                                            ×
                                        </button>
                                    </span>
                                ))}
                                {(!Array.isArray(agentProfile.tracked_entities) || agentProfile.tracked_entities.length === 0) && (
                                    <span className="text-xs text-gray-400 italic">No entities tracked yet.</span>
                                )}
                            </div>
                            <AddEntityForm
                                onAdd={entity => setAgentProfile({
                                    ...agentProfile,
                                    tracked_entities: [...(agentProfile.tracked_entities ?? []), entity]
                                })}
                            />
                        </div>

                    </Section>
                )}

                <div className={minimal
                    ? "sticky bottom-0 z-10 pt-4 pb-1 bg-white/95 backdrop-blur supports-[backdrop-filter]:bg-white/80 border-t border-gray-100"
                    : "pb-4"
                }>
                    <button onClick={handleSave} disabled={isSaving}
                        className="w-full flex items-center justify-center gap-2 py-2.5 bg-indigo-600 text-white rounded-xl hover:bg-indigo-700 transition-colors font-medium text-sm disabled:opacity-50">
                        {saved ? <><CheckCircle2 size={16} /> {t('memory.btn_saved')}</> : isSaving ? <><Save size={16} className="animate-pulse" /> {t('memory.btn_saving')}</> : <><Edit3 size={16} /> {t('memory.btn_save')}</>}
                    </button>
                </div>

                {showDeleteConfirm && (
                    <div className="fixed inset-0 bg-gray-900/50 backdrop-blur-sm z-50 flex items-center justify-center p-4">
                        <div className="bg-white rounded-2xl shadow-xl max-w-sm w-full p-6">
                            <div className="w-12 h-12 bg-red-100 text-red-500 rounded-full flex items-center justify-center mx-auto mb-4">
                                <AlertTriangle size={24} />
                            </div>
                            <h3 className="text-lg font-bold text-gray-900 text-center mb-2">{t('memory.delete_confirm_title')}</h3>
                            <p className="text-gray-500 text-sm text-center mb-6">{t('memory.delete_confirm_desc')}</p>
                            <div className="flex gap-3">
                                <button onClick={() => setShowDeleteConfirm(false)}
                                    className="flex-1 py-2.5 border border-gray-200 rounded-xl text-gray-700 font-medium text-sm hover:bg-gray-50 transition-colors">
                                    {t('memory.btn_cancel')}
                                </button>
                                <button onClick={handleDeleteAll}
                                    className="flex-1 py-2.5 bg-red-500 text-white rounded-xl font-medium text-sm hover:bg-red-600 transition-colors">
                                    {t('memory.btn_delete_confirm')}
                                </button>
                            </div>
                        </div>
                    </div>
                )}
            </div>
        </div>
    );
}
