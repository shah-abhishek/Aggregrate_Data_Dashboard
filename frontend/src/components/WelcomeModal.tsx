import React, { useState } from 'react';
import {
    Building, Home, Briefcase, ChevronRight, Loader2, ArrowLeft,
    CheckCircle2, Globe, Shield, BarChart2, Plane, MapPin, DollarSign
} from 'lucide-react';
import { useTranslation } from 'react-i18next';

interface WelcomeModalProps {
    onSelect: (option: string, profile: UserProfile) => void;
}

export interface UserProfile {
    purpose_primary: string;
    property_type: string[];
    budget_aed?: string;
    timeline?: string;
    location_preferences: string[];
    language_preference: string;
    response_style: 'short_summary' | 'step_by_step' | 'long_summary';
    consent_save_preferences: boolean;
    consent_improve_assistant: boolean;
}

const PROPERTY_TYPES = ['Apartment', 'Villa', 'Townhouse', 'Office', 'Retail', 'Land', 'Penthouse'];
const LOCATIONS = ['Downtown Dubai', 'Dubai Marina', 'Business Bay', 'Palm Jumeirah',
    'Jumeirah', 'Arabian Ranches', 'Dubai Hills', 'JVC', 'Deira', 'Other'];
const BUDGETS = ['Under AED 500K', 'AED 500K – 1M', 'AED 1M – 3M', 'AED 3M – 10M', 'Above AED 10M', 'Not sure yet'];
const TIMELINES = ['Immediately', 'Within 3 months', '3 – 6 months', '6 – 12 months', 'Over a year', 'Just exploring'];
const LANGUAGES = [
    { code: 'en', label: 'English' },
    { code: 'ar', label: 'العربية' },
    { code: 'fr', label: 'Français' },
    { code: 'zh', label: '中文' },
    { code: 'hi', label: 'हिन्दी' },
    { code: 'ur', label: 'اردو' },
];

const Chip = ({ label, selected, onClick }: { label: string; selected: boolean; onClick: () => void }) => (
    <button
        type="button"
        onClick={onClick}
        className={`px-3 py-1.5 rounded-full text-xs font-medium border transition-all ${selected
            ? 'bg-indigo-600 text-white border-indigo-600 shadow-sm'
            : 'border-gray-200 text-gray-600 hover:border-indigo-400 hover:text-indigo-700'}`}
    >
        {label}
    </button>
);

export function WelcomeModal({ onSelect }: WelcomeModalProps) {
    const { t, i18n } = useTranslation();
    const [step, setStep] = useState<1 | 2 | 3>(1);
    const [selectedPurpose, setSelectedPurpose] = useState<string>('');
    const [isSubmitting, setIsSubmitting] = useState(false);

    const [profile, setProfile] = useState<UserProfile>({
        purpose_primary: '',
        property_type: [],
        budget_aed: '',
        timeline: '',
        location_preferences: [],
        language_preference: i18n.language || 'en',
        response_style: 'short_summary',
        consent_save_preferences: true,
        consent_improve_assistant: false,
    });

    const PURPOSES = [
        { id: 'investment_financial', title: t('onboarding.purpose_investment'), icon: BarChart2, desc: t('onboarding.purpose_investment_desc') },
        { id: 'residential_living', title: t('onboarding.purpose_residential'), icon: Home, desc: t('onboarding.purpose_residential_desc') },
        { id: 'commercial_business', title: t('onboarding.purpose_commercial'), icon: Building, desc: t('onboarding.purpose_commercial_desc') },
        { id: 'visa_residency', title: t('onboarding.purpose_visa'), icon: Shield, desc: t('onboarding.purpose_visa_desc') },
        { id: 'travel_tourism', title: t('onboarding.purpose_travel'), icon: Plane, desc: t('onboarding.purpose_travel_desc') },
        { id: 'general_research', title: t('onboarding.purpose_research'), icon: Briefcase, desc: t('onboarding.purpose_research_desc') },
    ];

    const RESPONSE_STYLES = [
        { value: 'short_summary' as const, label: t('onboarding.style_short') },
        { value: 'step_by_step' as const, label: t('onboarding.style_step') },
        { value: 'long_summary' as const, label: t('onboarding.style_detailed') },
    ];

    const toggleArray = (field: 'property_type' | 'location_preferences', value: string) => {
        setProfile(prev => {
            const arr = prev[field];
            return { ...prev, [field]: arr.includes(value) ? arr.filter(v => v !== value) : [...arr, value] };
        });
    };

    const handlePurposeSelect = (id: string) => {
        setSelectedPurpose(id);
        setProfile(prev => ({ ...prev, purpose_primary: id }));
        setStep(2);
    };

    const handleSubmit = async (e: React.FormEvent) => {
        e.preventDefault();
        setIsSubmitting(true);
        localStorage.setItem('user_profile', JSON.stringify(profile));
        localStorage.setItem('language_preference', profile.language_preference);
        // Sync i18n language if changed in onboarding
        if (profile.language_preference !== i18n.language) {
            i18n.changeLanguage(profile.language_preference);
        }

        try {
            const token = localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
            await fetch(`${import.meta.env.VITE_API_BASE_URL}/users/preferences`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', ...(token ? { 'Authorization': `Bearer ${token}` } : {}) },
                body: JSON.stringify(profile),
            });
        } catch (error) { console.error('Failed to submit preferences:', error); }
        finally {
            setIsSubmitting(false);
            setStep(3);
            setTimeout(() => onSelect(selectedPurpose, profile), 1500);
        }
    };

    return (
        <div className="fixed inset-0 bg-gray-900/60 backdrop-blur-sm z-50 flex items-center justify-center p-4">
            <div className="bg-white rounded-2xl shadow-2xl max-w-lg w-full overflow-hidden flex flex-col max-h-[92vh]">

                {/* Step 1 */}
                {step === 1 && (
                    <div className="p-8 overflow-y-auto">
                        <div className="w-14 h-14 bg-indigo-100 text-indigo-600 rounded-2xl flex items-center justify-center mx-auto mb-5">
                            <MapPin size={28} />
                        </div>
                        <h2 className="text-2xl font-bold text-gray-900 text-center mb-1">{t('onboarding.welcome_title')}</h2>
                        <p className="text-gray-500 text-center text-sm mb-7">{t('onboarding.welcome_subtitle')}</p>
                        <div className="space-y-2.5">
                            {PURPOSES.map((opt) => {
                                const Icon = opt.icon;
                                return (
                                    <button key={opt.id} onClick={() => handlePurposeSelect(opt.id)}
                                        className="w-full flex items-center p-3.5 border border-gray-200 rounded-xl hover:border-indigo-500 hover:bg-indigo-50 transition-all group text-left">
                                        <div className="w-10 h-10 bg-gray-50 text-gray-600 rounded-xl border border-gray-100 flex items-center justify-center group-hover:bg-white group-hover:text-indigo-600 group-hover:border-indigo-100 transition-all shrink-0 mr-3">
                                            <Icon size={20} />
                                        </div>
                                        <div className="flex-1">
                                            <h3 className="font-semibold text-gray-900 group-hover:text-indigo-900 text-sm">{opt.title}</h3>
                                            <p className="text-xs text-gray-400 group-hover:text-indigo-600 mt-0.5">{opt.desc}</p>
                                        </div>
                                        <ChevronRight size={16} className="text-gray-300 group-hover:text-indigo-500 ml-2" />
                                    </button>
                                );
                            })}
                        </div>
                    </div>
                )}

                {/* Step 2 */}
                {step === 2 && (
                    <form onSubmit={handleSubmit} className="flex flex-col h-full overflow-hidden">
                        <div className="px-6 py-4 border-b border-gray-100 flex items-center sticky top-0 bg-white z-10 shrink-0">
                            <button type="button" onClick={() => setStep(1)} className="p-2 -ml-2 mr-3 text-gray-400 hover:text-gray-700 hover:bg-gray-100 rounded-lg transition-colors">
                                <ArrowLeft size={18} />
                            </button>
                            <div>
                                <h3 className="font-semibold text-gray-900">{t('onboarding.step2_title')}</h3>
                                <p className="text-xs text-gray-500">{t('onboarding.step2_subtitle')}</p>
                            </div>
                        </div>

                        <div className="p-6 overflow-y-auto flex-1 space-y-6">
                            <div>
                                <label className="block text-sm font-semibold text-gray-700 mb-2">{t('onboarding.section_property_types')}</label>
                                <div className="flex flex-wrap gap-2">
                                    {PROPERTY_TYPES.map(t2 => (
                                        <Chip key={t2} label={t2} selected={profile.property_type.includes(t2)} onClick={() => toggleArray('property_type', t2)} />
                                    ))}
                                </div>
                            </div>

                            <div>
                                <label className="block text-sm font-semibold text-gray-700 mb-2">
                                    <MapPin size={14} className="inline mr-1 text-indigo-500" />{t('onboarding.section_locations')}
                                </label>
                                <div className="flex flex-wrap gap-2">
                                    {LOCATIONS.map(l => (
                                        <Chip key={l} label={l} selected={profile.location_preferences.includes(l)} onClick={() => toggleArray('location_preferences', l)} />
                                    ))}
                                </div>
                            </div>

                            <div>
                                <label className="block text-sm font-semibold text-gray-700 mb-2">
                                    <DollarSign size={14} className="inline mr-1 text-indigo-500" />{t('onboarding.section_budget')}
                                </label>
                                <div className="flex flex-wrap gap-2">
                                    {BUDGETS.map(b => (
                                        <Chip key={b} label={b} selected={profile.budget_aed === b} onClick={() => setProfile(prev => ({ ...prev, budget_aed: b }))} />
                                    ))}
                                </div>
                            </div>

                            <div>
                                <label className="block text-sm font-semibold text-gray-700 mb-2">{t('onboarding.section_timeline')}</label>
                                <div className="flex flex-wrap gap-2">
                                    {TIMELINES.map(tl => (
                                        <Chip key={tl} label={tl} selected={profile.timeline === tl} onClick={() => setProfile(prev => ({ ...prev, timeline: tl }))} />
                                    ))}
                                </div>
                            </div>

                            <div>
                                <label className="block text-sm font-semibold text-gray-700 mb-2">
                                    <Globe size={14} className="inline mr-1 text-indigo-500" />{t('onboarding.section_language')}
                                </label>
                                <div className="flex flex-wrap gap-2">
                                    {LANGUAGES.map(l => (
                                        <Chip key={l.code} label={l.label} selected={profile.language_preference === l.code}
                                            onClick={() => setProfile(prev => ({ ...prev, language_preference: l.code }))} />
                                    ))}
                                </div>
                            </div>

                            <div>
                                <label className="block text-sm font-semibold text-gray-700 mb-2">{t('onboarding.section_response_style')}</label>
                                <div className="flex gap-2 flex-wrap">
                                    {RESPONSE_STYLES.map(s => (
                                        <Chip key={s.value} label={s.label} selected={profile.response_style === s.value}
                                            onClick={() => setProfile(prev => ({ ...prev, response_style: s.value }))} />
                                    ))}
                                </div>
                            </div>

                            <div className="bg-gray-50 rounded-xl p-4 space-y-3 border border-gray-100">
                                <p className="text-xs font-bold text-gray-500 uppercase tracking-wide mb-2">{t('onboarding.section_privacy')}</p>
                                <label className="flex items-start gap-3 cursor-pointer">
                                    <input type="checkbox" checked={profile.consent_save_preferences}
                                        onChange={e => setProfile(prev => ({ ...prev, consent_save_preferences: e.target.checked }))}
                                        className="mt-0.5 text-indigo-600 focus:ring-indigo-500 rounded" />
                                    <div>
                                        <span className="text-sm font-medium text-gray-700">{t('onboarding.consent_save')}</span>
                                        <p className="text-xs text-gray-400 mt-0.5">{t('onboarding.consent_save_desc')}</p>
                                    </div>
                                </label>
                                <label className="flex items-start gap-3 cursor-pointer">
                                    <input type="checkbox" checked={profile.consent_improve_assistant}
                                        onChange={e => setProfile(prev => ({ ...prev, consent_improve_assistant: e.target.checked }))}
                                        className="mt-0.5 text-indigo-600 focus:ring-indigo-500 rounded" />
                                    <div>
                                        <span className="text-sm font-medium text-gray-700">{t('onboarding.consent_improve')}</span>
                                        <p className="text-xs text-gray-400 mt-0.5">{t('onboarding.consent_improve_desc')}</p>
                                    </div>
                                </label>
                            </div>
                        </div>

                        <div className="p-5 border-t border-gray-100 bg-gray-50 shrink-0">
                            <button type="submit" disabled={isSubmitting}
                                className="w-full flex items-center justify-center gap-2 py-3 px-4 bg-indigo-600 text-white rounded-xl hover:bg-indigo-700 transition-colors disabled:opacity-50 disabled:cursor-not-allowed font-medium shadow-sm">
                                {isSubmitting ? <><Loader2 size={18} className="animate-spin" />{t('onboarding.btn_saving')}</> : t('onboarding.btn_complete')}
                            </button>
                            <p className="text-center text-xs text-gray-400 mt-2">{t('onboarding.optional_note')}</p>
                        </div>
                    </form>
                )}

                {/* Step 3 */}
                {step === 3 && (
                    <div className="p-12 text-center flex flex-col items-center justify-center flex-1">
                        <div className="w-20 h-20 bg-emerald-100 text-emerald-600 rounded-full flex items-center justify-center mx-auto mb-6">
                            <CheckCircle2 size={40} />
                        </div>
                        <h2 className="text-2xl font-bold text-gray-900 mb-2">{t('onboarding.success_title')}</h2>
                        <p className="text-gray-500">{t('onboarding.success_desc')}</p>
                    </div>
                )}
            </div>
        </div>
    );
}
