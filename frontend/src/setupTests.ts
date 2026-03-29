import '@testing-library/jest-dom';
import { vi } from 'vitest';

// Mock react-i18next so tests pass without i18n initialization.
// t(key) returns the English value from en.json, falling back to the key itself.
// eslint-disable-next-line @typescript-eslint/no-require-imports
const en = require('./i18n/locales/en.json') as Record<string, Record<string, string>>;

function resolveKey(key: string): string {
    const parts = key.split('.');
    if (parts.length === 2) {
        const [ns, k] = parts;
        return en[ns]?.[k] ?? key;
    }
    return key;
}

vi.mock('react-i18next', () => ({
    useTranslation: () => ({
        t: (key: string) => resolveKey(key),
        i18n: {
            language: 'en',
            changeLanguage: vi.fn(),
        },
    }),
    initReactI18next: { type: '3rdParty', init: vi.fn() },
    Trans: ({ children }: { children: React.ReactNode }) => children,
}));
