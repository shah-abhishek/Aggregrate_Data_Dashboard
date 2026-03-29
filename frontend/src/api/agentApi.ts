/**
 * Typed API helpers for the agentic RAG endpoints.
 * Import these instead of writing raw fetch calls in components.
 */

const BASE = import.meta.env.VITE_API_BASE_URL as string;

function authHeaders(): Record<string, string> {
    const token =
        localStorage.getItem('access_token') ||
        sessionStorage.getItem('access_token');
    return token ? { Authorization: `Bearer ${token}` } : {};
}

// ── Types ──────────────────────────────────────────────────────────────────

export interface TrackedEntity {
    type: 'zone' | 'project' | 'developer' | 'asset_class' | string;
    value: string;
}

export interface AgentMemoryProfile {
    user_id: string;
    risk_tolerance_score: number;   // 0.0 – 1.0
    tracked_entities: TrackedEntity[];
    compressed_history: string | null;
    updated_at: string | null;
}

export interface AgentQueryRequest {
    question: string;
    conversation_id?: string;
    top_k?: number;
    answer_style?: 'short_summary' | 'long_summary' | 'step_by_step';
    enable_agent: true;
    include_reasoning_trace?: boolean;
    web_search_mode?: 'off' | 'auto' | 'on';
}

export interface AgentQueryResponse {
    conversation_id: string;
    assistant_message_id: number;
    answer: string;
    answer_style: string;
    suggested_questions: string[];
    citations: Array<{
        title: string;
        url: string;
        source_org?: string;
        last_updated_at?: string;
    }>;
    coverage: string;
    safe_notice: string | null;
    guardrail_notice: string | null;
    matches: unknown[];
    agent_thread_id: string;
    agent_intent: 'semantic' | 'sql' | 'calculator';
    reasoning_trace?: string[];
}

// ── Memory profile ─────────────────────────────────────────────────────────

export async function getAgentMemoryProfile(): Promise<AgentMemoryProfile | null> {
    const r = await fetch(`${BASE}/memory/profile`, { headers: authHeaders() });
    if (r.status === 404) return null;
    if (!r.ok) throw new Error(`GET /memory/profile → ${r.status}`);
    const data = await r.json();
    return data.profile ?? null;
}

export async function updateAgentMemoryProfile(
    payload: Partial<Pick<AgentMemoryProfile, 'risk_tolerance_score' | 'tracked_entities' | 'compressed_history'>>
): Promise<AgentMemoryProfile> {
    const r = await fetch(`${BASE}/memory/profile`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', ...authHeaders() },
        body: JSON.stringify(payload),
    });
    if (!r.ok) throw new Error(`PUT /memory/profile → ${r.status}`);
    const data = await r.json();
    return data.profile;
}

// ── Agentic query ──────────────────────────────────────────────────────────

export async function agentQuery(
    req: AgentQueryRequest
): Promise<AgentQueryResponse> {
    const r = await fetch(`${BASE}/query`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...authHeaders() },
        body: JSON.stringify(req),
    });
    if (!r.ok) throw new Error(`POST /query (agent) → ${r.status}`);
    return r.json();
}
