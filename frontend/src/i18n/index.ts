import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';

import en from './locales/en.json';
import ar from './locales/ar.json';

const RTL_LANGUAGES = ['ar', 'ur'];

i18n
    .use(initReactI18next)
    .init({
        resources: {
            en: { translation: en },
            ar: { translation: ar },
        },
        lng: localStorage.getItem('language_preference') || 'en',
        fallbackLng: 'en',
        interpolation: {
            escapeValue: false, // React already escapes by default
        },
    });

// Apply RTL direction whenever language changes
function applyDirection(lang: string) {
    const dir = RTL_LANGUAGES.includes(lang) ? 'rtl' : 'ltr';
    document.documentElement.dir = dir;
    document.documentElement.lang = lang;
}

// Apply on initial load
applyDirection(i18n.language);

// Apply on every language change
i18n.on('languageChanged', applyDirection);

export { RTL_LANGUAGES };
export default i18n;
