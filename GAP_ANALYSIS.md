# Gap Analysis: Personalization Plan vs Requirements

**Date:** 2026-03-10
**Last Updated:** 2026-03-11
**Comparison:** `Chatbot Personalization & Training Plan.md` (vision) vs `REQUIREMENTS.md` (current state)

---

## Summary

| Category | Count | Percentage |
|----------|-------|------------|
| Fully Covered | 27 items | **100%** |
| Partially Covered | 0 items | 0% |
| Not Covered | 0 items | 0% |

> All gaps identified on 2026-03-10 have been closed as of 2026-03-11.

---

## 1. Fully Covered

Items from the Personalization Plan that are fully addressed in REQUIREMENTS.md and implemented in code.

| # | Plan Item | Requirements Coverage | Status |
|---|-----------|----------------------|--------|
| 1 | Profile Service (GET/POST) | BE-PROF-01 to BE-PROF-04 | Done |
| 2 | Onboarding (purpose, budget, property, location, language, style) | BE-PROF-02, FE-ONBOARD-01/02/03 | Done |
| 3 | RAG with citations from allowlisted sources | BE-QUERY-10, BE-LLM-09, BE-SEARCH-06 | Done |
| 4 | Citation structure (`title, url, source_org, last_updated_at`) | BE-SEARCH-04, BE-SEARCH-07, FE-CHAT-07 | Done |
| 5 | Memory Service (GET/POST/DELETE) | BE-MEM-01 to BE-MEM-05 | Done |
| 6 | Consent management | BE-PROF-03, BE-MEM-04, BE-TRAIN-01, FE-CONSENT-01 | Done |
| 7 | Feedback collection (thumbs up/down + reason) | BE-FEED-01 to BE-FEED-03, FE-CHAT-08 | Done |
| 8 | Configurable answer style (short/step-by-step/detailed) | BE-QUERY-13 | Done |
| 9 | Retrieval personalization (area/property/budget boosting) | BE-SEARCH-02, BE-QUERY-04 | Done |
| 10 | Multi-language support | FE-I18N-01 to FE-I18N-04, BE-QUERY-19 | Done |
| 11 | Hallucination resistance / guardrails | BE-QUERY-11, BE-AGENT-06 | Done |
| 12 | PII detection | BE-LLM-08, BE-TRAIN-02 | Done |
| 13 | Conversation context (multi-turn) | BE-QUERY-09 | Done |
| 14 | Chat UI with citations + feedback | FE-CHAT-01 to FE-CHAT-13 | Done |
| 15 | Allowlisted domain enforcement on knowledge base | BE-SEARCH-06, BE-INGEST-10, BE-QUERY-15 | Done |
| 16 | Offline training pipeline (anonymized logs) | BE-TRAIN-01 to BE-TRAIN-13 | Done |
| 17 | Intent classifier training | BE-TRAIN-04 | Done |
| 18 | Reranker training | BE-TRAIN-05 | Done |
| 19 | **"Safe notice" when evidence is insufficient** | BE-QUERY-16, FE-CHAT-12 | Done (2026-03-11) |
| 20 | **Coverage assessment in response** | BE-QUERY-12, BE-LLM-10 (promoted to P1) | Done (2026-03-11) |
| 21 | **`last_updated_at` in citations** | BE-SEARCH-07 | Done (2026-03-11) |
| 22 | **Memory expiry + user dashboard + purge cron** | BE-MEM-01, BE-WORK-05, FE-MEM-01 (promoted to P1) | Done (2026-03-11) |
| 23 | **Personalized "next best actions"** | BE-QUERY-17, FE-CHAT-11 (promoted to P1) | Done (2026-03-11) |
| 24 | **Delete account -> delete all data** | BE-AUTH-07 (promoted to P1, cascading deletion) | Done (2026-03-11) |
| 25 | **Formal response contract** | BE-QUERY-18 (QueryResponse Pydantic model) | Done (2026-03-11) |
| 26 | **Explicit consent toggle UI** | FE-CONSENT-01 (WelcomeModal + MemoryDashboard) | Done (2026-03-11) |
| 27 | **Language routing at retrieval time** | BE-QUERY-19 (translate_answer) | Done (2026-03-11) |

---

## 2. Previously Partially Covered (Now Resolved)

All items from this section were resolved on 2026-03-11.

| # | Plan Item | Resolution |
|---|-----------|-----------|
| 1 | "Safe notice" when evidence is insufficient | `build_safe_notice()` returns mandatory notice for coverage < threshold; `safe_notice` is a required field in `QueryResponse` schema |
| 2 | Coverage assessment in response | `assess_coverage()` promoted to P1; always included in every response; formal `QueryResponse` Pydantic model enforces it |
| 3 | `last_updated_at` in citations | Already present in citation metadata extraction and frontend display; added as BE-SEARCH-07 requirement |
| 4 | Memory expiry + user dashboard | `purge_expired_memory` cron job added (daily at 02:00 UTC); `MemoryDashboard.tsx` promoted to P1 |
| 5 | Personalized "next best actions" | Backend `build_action_cards()` engine added (BE-QUERY-17); rule-based recommendations based on intent, query keywords, user profile, and coverage level; frontend updated to consume backend cards |
| 6 | Delete account -> delete all data | `privacy.py` now explicitly deletes `user_memory_profiles` and `agent_state_checkpoints` in addition to all other user data; 12-step cascading deletion in a single transaction |

---

## 3. Previously Not Covered (Now Resolved)

All items from this section were resolved on 2026-03-11.

| # | Plan Item | Resolution |
|---|-----------|-----------|
| 1 | Formal response contract | `QueryResponse` Pydantic model added with 26 fields: `answer`, `citations[]`, `coverage`, `safe_notice`, `action_cards[]` as required; `reasoning_trace`, `analytics_payload` as optional (BE-QUERY-18) |
| 2 | Explicit consent toggle UI | Already implemented in `WelcomeModal.tsx` (onboarding step 2) and `MemoryDashboard.tsx` (settings) — two toggles: "Save my preferences" and "Help improve the assistant"; added as FE-CONSENT-01 |
| 3 | Language routing at retrieval time | `translate_answer()` function added in `ollama.py`; always retrieves in English, translates final answer when `user_profile.language != 'en'`; supports ar, fr, zh, hi, ur (BE-QUERY-19) |

---

## 4. Priority Mismatches (All Resolved)

| Item | Previous Priority | New Priority | Status |
|------|------------------|-------------|--------|
| Coverage assessment (BE-QUERY-12, BE-LLM-10) | P2 | **P1** | Promoted |
| Action cards / next best actions (FE-CHAT-11) | P2 | **P1** | Promoted |
| Memory dashboard UI (FE-MEM-01) | P2 | **P1** | Promoted |
| Account deletion (BE-AUTH-07) | P2 | **P1** | Promoted |

---

## 5. Requirement-by-Requirement Mapping

### Plan Section 2: Profile-driven RAG + Guardrails

| Plan Requirement | Requirement ID | Status |
|-----------------|---------------|--------|
| User profile inputs (purpose, budget, timeline, property, location, language, style) | BE-PROF-02 | Covered |
| Knowledge base: only allowlisted official sources | BE-SEARCH-06, BE-INGEST-10, BE-QUERY-15 | Covered |
| RAG response contract: `answer`, `steps[]`, `checklist[]`, `citations[]`, `coverage`, `safe_notice` | BE-QUERY-18 | **Covered** |
| Hard rule 1: retrieve only from allowlisted domains | BE-SEARCH-06 | Covered |
| Hard rule 2: every claim backed by citations | BE-QUERY-10, BE-QUERY-11 | Covered |
| Hard rule 3: say "I can't confirm" when evidence is weak | BE-QUERY-16, FE-CHAT-12 | **Covered** |
| Hard rule 4: never expose sensitive user data | BE-LLM-08, BE-TRAIN-02 | Covered |

### Plan Section 3: Personalization Strategy

| Plan Requirement | Requirement ID | Status |
|-----------------|---------------|--------|
| Retrieval personalization (filter/boost by profile) | BE-SEARCH-02, BE-QUERY-04 | Covered |
| Response personalization (answer style) | BE-QUERY-13 | Covered |
| Personalized "next best actions" | BE-QUERY-17, FE-CHAT-11 | **Covered** |
| Language routing at retrieval | BE-QUERY-19 | **Covered** |

### Plan Section 4: Memory Design

| Plan Requirement | Requirement ID | Status |
|-----------------|---------------|--------|
| Store: preferred language, style, saved locations, goal tracks | BE-MEM-01, BE-MEM-02 | Covered |
| NOT store: passport, Emirates ID, bank details, addresses | BE-LLM-08 (PII detection) | Covered |
| Explicit consent toggle: "Save my preferences" | BE-PROF-03, FE-CONSENT-01 | **Covered** |
| User dashboard: view/edit/delete memory | FE-MEM-01 (P1) | **Covered** |
| Automatic expiry (6-12 months) | BE-MEM-01, BE-WORK-05 | **Covered** (with purge cron) |

### Plan Section 5: Offline Training

| Plan Requirement | Requirement ID | Status |
|-----------------|---------------|--------|
| Intent classification training data | BE-TRAIN-04 | Covered |
| Query rewriting / reranker data | BE-TRAIN-05 | Covered |
| Response style consistency training | BE-TRAIN-03 | Covered |
| Anonymized chat logs (remove PII) | BE-TRAIN-02 | Covered |
| Thumbs up/down feedback in training data | BE-TRAIN-12 | Covered |
| Consent: only opted-in users | BE-TRAIN-01 | Covered |
| Separate training dataset from production | BE-TRAIN-07, BE-TRAIN-08 | Covered |

### Plan Section 8: Safety, Compliance, Trust

| Plan Requirement | Requirement ID | Status |
|-----------------|---------------|--------|
| Clear consent toggles | BE-PROF-03, FE-CONSENT-01 | **Covered** |
| Delete account -> delete everything | BE-AUTH-07 (P1, cascading) | **Covered** |
| Store source_url, last_checked per document | BE-SEARCH-04, ingestion_progress | Covered |
| "Official sources" badge in UI | FE-CHAT-07 (i18n: `chat.official_sources`) | **Covered** |
| "Last Updated" display in UI | BE-SEARCH-07, Chatbot.tsx citation panel | **Covered** |

---

## 6. Implementation Summary (2026-03-11)

### Changes Made

| Change | File(s) Modified | Requirement |
|--------|-----------------|-------------|
| Memory purge cron job (daily at 02:00 UTC) | `worker.py` | BE-WORK-05 |
| Formal `QueryResponse` Pydantic model (26 fields) | `app/query.py` | BE-QUERY-18 |
| Backend next-best-action engine (`build_action_cards`) | `app/query.py` | BE-QUERY-17 |
| Language-aware answer translation (`translate_answer`) | `app/ollama.py`, `app/query.py` | BE-QUERY-19 |
| Complete account deletion cascade (12 steps) | `app/privacy.py` | BE-AUTH-07 |
| Frontend: prefer backend action cards | `frontend/src/components/Chatbot.tsx` | FE-CHAT-11 |

### Priority Promotions

| Requirement | Old Priority | New Priority |
|------------|-------------|-------------|
| BE-QUERY-12 (coverage assessment) | P2 | P1 |
| BE-LLM-10 (coverage assessment) | P2 | P1 |
| FE-CHAT-11 (action cards) | P2 | P1 |
| FE-MEM-01 (memory dashboard) | P2 | P1 |
| BE-AUTH-07 (account deletion) | P2 | P1 |

### New Requirements Added

| ID | Description | Priority |
|----|------------|----------|
| BE-QUERY-16 | Mandatory `safe_notice` field when citation coverage < threshold | P1 |
| BE-QUERY-17 | Backend next-best-action recommendation engine | P1 |
| BE-QUERY-18 | Formal RAG response schema (`QueryResponse` Pydantic model) | P1 |
| BE-QUERY-19 | Language-aware retrieval with answer translation | P1 |
| BE-WORK-05 | Daily cron job to purge expired `user_memory` entries | P1 |
| BE-SEARCH-07 | Include `last_updated_at` in citation response when available | P1 |
| FE-CONSENT-01 | Consent toggle components in settings and onboarding | P1 |

---

## 7. Coverage Score

| Metric | Value |
|--------|-------|
| Plan items total | 27 |
| Fully covered | 27 (100%) |
| Partially covered | 0 (0%) |
| Not covered | 0 (0%) |
| **Overall alignment** | **100%** |

All gaps from the Personalization Plan have been closed. The codebase now fully implements the vision document.
