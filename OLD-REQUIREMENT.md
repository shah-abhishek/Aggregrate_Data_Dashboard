# Chatbot Personalization & Training Plan (User Data)

This plan explains how to make the Dubai assistant **personalized** using user data, while keeping answers grounded in **authenticated sources** and maintaining strong privacy controls.

> Key idea: **Don’t “train” the base model on each user’s private data.**
> Instead, do **profile-driven RAG** + optional **memory** + optional **offline training** on aggregated, consented logs.

---

## 1) What “train on user data” can mean

### A) Personalization (recommended)

**Uses user data at runtime** to tailor retrieval and responses.

* Onboarding answers (purpose, budget, property type, area preference)
* User language preference
* Saved items / bookmarks
* Conversation context (session)

✅ Pros: fast to implement, privacy-safe, always up-to-date

### B) Memory (optional, per-user)

Stores small user preferences (e.g., “prefers step-by-step answers”).

✅ Pros: better UX
⚠️ Needs consent + easy delete

### C) Offline training / fine-tuning (advanced)

Periodically trains on **anonymized + aggregated** data (e.g., common question patterns).

✅ Pros: improves style, intent classification, routing
⚠️ Must not leak user private info; requires strict governance

---

## 2) Recommended architecture: Profile-driven RAG + Guardrails

### Inputs used at runtime

* **User profile**: purpose, budget, timeline, property interest/type, location prefs, language, response style
* **User query**: question
* **Knowledge base**: only allowlisted official sources
* **Tools**: analytics, flights, locations (when relevant)

### RAG response contract (what every answer returns)

* `answer` (personalized)
* `steps[]` (optional)
* `checklist[]` (optional)
* `citations[]` (required): `{title, url, source_org, last_updated_at}`
* `coverage`: how well official sources supported the answer
* `safe_notice` when official evidence is insufficient

### Hard rules

1. Retrieve only from **allowlisted domains**.
2. Every key claim must be backed by **citations**.
3. If evidence is weak/absent: say **"I can’t confirm from official sources"** and provide official links.
4. Never expose sensitive user data in responses.

---

## 3) Personalization strategy (without training)

### 3.1 Retrieval personalization

Use onboarding answers to:

* Filter/boost categories (visa vs property vs investment)
* Boost location/area-related chunks when `location_preferences` includes beach-side, metro, etc.
* Apply language routing (retrieve English text; translate answer if needed)

**Example**

* If `purpose_primary = investment_financial` and `property_type includes apartment` and `location_preferences includes beach_side`

  * Boost: property purchase + DLD index + area guides near beach-side

### 3.2 Response personalization

Use `assistant_style`:

* `short_summary` → concise answer + citations
* `step_by_step` → steps + checklist + citations
* `detailed_explainer` → deeper explanation + tradeoffs + citations

### 3.3 Personalized “next best actions”

Add a small recommendation engine:

* Show saved checklist items
* Suggest relevant pages (Visa types, Rental Index, RPPI chart)
* Offer tool calls (Flights search, Nearby places)

---

## 4) Memory design (per-user, optional)

### What to store (safe, non-sensitive)

* Preferred language
* Preferred response style
* Saved locations/areas
* Chosen goal tracks (traveler/investor/resident)

### What NOT to store

* Passport numbers, Emirates ID, bank details
* Exact address
* Any medical/legal sensitive data

### Required controls

* Explicit consent toggle: “Save my preferences”
* User dashboard: view/edit/delete memory
* Automatic expiry (e.g., 6–12 months)

---

## 5) Offline training plan (only if you need it)

### Goal

Improve:

* Intent classification (visa/property/investment/residential/flights/locations)
* Query rewriting for retrieval
* Response style consistency

### Data to use

* Aggregated analytics: counts of intents, common queries
* **Anonymized** chat logs (remove names, emails, phone numbers, exact addresses)
* “Thumbs up/down” feedback and correction notes

### Consent & privacy

* Use only users who opted-in: “Help improve the assistant”
* Store data in a training dataset separate from production DB

### Training options

1. **Train smaller internal models** (classifiers, rerankers)
2. **Prompt + routing improvements** (often enough)
3. Fine-tune (only after governance is mature)

---

## 6) Backend implementation blueprint (FastAPI)

### Core services

* **Profile Service**

  * `GET /profile`
  * `POST /profile/onboarding`

* **Chat Service (RAG)**

  * `POST /chat/query`
  * Inputs: `message`, `session_id`, optional overrides
  * Pipeline: intent → retrieve → rerank → generate → cite → guardrail

* **Memory Service (optional)**

  * `GET /memory`
  * `POST /memory`
  * `DELETE /memory`

* **Feedback Service**

  * `POST /feedback` (thumbs up/down, reason)

### Key tables

* `profiles` (fast access)
* `onboarding_answers` (flexible)
* `chat_messages` (optional)
* `user_memory` (optional)
* `feedback` (high value)

---

## 7) Frontend implementation blueprint (Next.js TS)

### UI pieces

* Onboarding wizard (10 questions max)
* Chat screen:

  * citations panel
  * “save this answer” button
  * feedback buttons
* Dashboard:

  * personalized cards
  * recent updates
  * saved checklists

### Multi-language

* UI translated via i18n
* Answers translated at runtime, but citations remain the original URLs

---

## 8) Safety, compliance, and trust features

### Privacy controls

* Clear consent toggles:

  * “Save preferences”
  * “Use my anonymized interactions to improve the assistant”
* Delete account → delete profile, chats, memory

### Auditability

* Store `source_url`, `last_checked`, `last_changed` for all ingested documents
* Show “Last updated” in UI

### Hallucination resistance

* Strict citation policy
* Refusal when evidence missing
* "Official sources" badge with explanation

---

## 9) MVP checklist (recommended order)

1. Profiles + onboarding
2. RAG with citations (official-only)
3. Chat UI with citations + feedback
4. Memory (optional)
5. Offline improvements (intent routing, query rewriting)
6. Opt-in anonymized dataset + training (only if needed)

---

## 10) Definition of done

* Personalized responses based on onboarding + language
* Every answer includes citations from allowlisted sources
* Clear privacy controls (opt-in, delete)
* Feedback loop collected for iteration

---

## 11) Open questions (for later)

* Do you want chat history saved by default or only if user enables it?
* What is your monetization plan (subscriptions, affiliate flights, premium reports)?
* Which “official sources” are in v1 allowlist (we should finalize per category)?