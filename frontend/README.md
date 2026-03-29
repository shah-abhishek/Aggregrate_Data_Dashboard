# Dubai Info Hub — Frontend

React 19 + Vite + TypeScript frontend for the Dubai Info Hub AI assistant platform.

## Tech Stack

| Technology | Purpose |
|------------|---------|
| **React 19** | UI library |
| **Vite** | Build tool and dev server |
| **TypeScript 5** | Type safety |
| **Tailwind CSS** | Utility-first styling |
| **Axios** | HTTP client with Bearer token auth |
| **React Markdown** | Markdown rendering in chat responses |
| **Lucide React** | Icon library |
| **i18next** | Internationalization (en, ar, hi, ur, fr, zh) |

## Prerequisites

- Node.js 18+
- Backend API running at `http://localhost:8000`

## Setup

```bash
npm install
npm run dev        # Development server — http://localhost:3000
npm run build      # Production build
npm run lint       # TypeScript type check
npm run clean      # Clear build artifacts
```

## Environment

Create a `.env.local` file if you need to override the API base URL:

```env
VITE_API_BASE_URL=http://localhost:8000
```

## Project Structure

```
frontend/
├── src/
│   ├── components/         # Reusable UI components
│   │   ├── Chatbot.tsx                    # Main chat interface (multi-turn, action cards)
│   │   ├── ChatArea.tsx                   # Message list and input area
│   │   ├── ChatWidgetRenderer.tsx         # Renders backend action_cards / widgets
│   │   ├── Dashboard.tsx                  # Analytics and overview dashboard
│   │   ├── HomeView.tsx                   # Landing/home page
│   │   ├── MemoryDashboard.tsx            # User memory view/edit/delete
│   │   ├── PropertyListingsPanel.tsx      # Property listings browser
│   │   ├── MarketAlertBanner.tsx          # Market alert notifications
│   │   ├── AgentReasoningTrace.tsx        # LangGraph reasoning trace display
│   │   ├── StructuredMarkdownMessage.tsx  # Custom structured markdown renderer
│   │   ├── FloatingSelectionSpeechButton.tsx  # Voice / speech input
│   │   ├── FileUploadView.tsx             # File upload and document chat
│   │   ├── CurrencyCalculator.tsx         # Currency conversion tool
│   │   ├── SharedChatView.tsx             # Public shared conversation view
│   │   └── WelcomeModal.tsx               # First-run onboarding modal
│   ├── App.tsx             # Root component, routing
│   └── main.tsx            # Entry point
├── package.json
├── vite.config.ts
└── tsconfig.json
```

## Key Features

### AI Chat (`Chatbot.tsx` / `ChatArea.tsx`)
- Multi-turn conversations with persistent `conversation_id`
- Streams responses from `POST /api/query`
- Renders `action_cards[]` as clickable next-best-action buttons
- Displays `safe_notice` when knowledge coverage is low
- Shows source citations with `last_updated_at`
- Supports `suggested_questions[]` follow-up prompts
- Displays agent reasoning trace when agentic path is used

### Chat Widgets (`ChatWidgetRenderer.tsx`)
- Renders structured widgets returned in `QueryResponse.widgets[]`
- Handles property cards, transaction summaries, analytics snippets

### Voice Input (`FloatingSelectionSpeechButton.tsx`)
- Browser Web Speech API integration
- Floating button activates speech-to-text for chat input

### File Upload & Document Chat (`FileUploadView.tsx`)
- Upload documents for context-aware chat
- Files are ingested and embedded server-side

### Dashboard (`Dashboard.tsx`)
- Transaction charts and property price trends
- Connects to `/api/v1/charts/commercial-transactions/*`

### Memory Dashboard (`MemoryDashboard.tsx`)
- View, edit, and delete stored user preferences
- Toggle training data consent

### Market Alerts (`MarketAlertBanner.tsx`)
- Displays server-driven market alert banners

### Currency Calculator (`CurrencyCalculator.tsx`)
- Inline currency conversion utility

### Shared Conversations (`SharedChatView.tsx`)
- Renders publicly shared conversation links (no auth required)

### Onboarding (`WelcomeModal.tsx`)
- First-run wizard captures user preferences (nationality, language, budget, interests)

## API Integration

All API calls use `axios` with a Bearer token from localStorage:

```typescript
// Authenticated request pattern
axios.post('/api/query', body, {
  headers: { Authorization: `Bearer ${token}` }
})
```

The `conversation_id` returned on the first query must be sent on all follow-up queries to preserve history.

## Multi-language Support

UI and chat responses support: English, Arabic, Hindi, Urdu, French, Chinese.
Translations are managed via `i18next`. The backend translates AI answers into the user's configured language automatically.
