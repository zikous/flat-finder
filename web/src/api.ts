// Every HTTP call to the Python server lives here.

export interface Preference {
    text: string;
    strength: "must" | "nice";
    weight: number;
}

export interface Criteria {
    max_rent: number | null;
    min_rent: number | null;
    min_bedrooms: number | null;
    max_bedrooms: number | null;
    property_type: string;
    furnishing: string;
    available_from: string | null;
    available_by: string | null;
    location: string | null;
    all_london: boolean;
    max_distance_km: number | null;
    excluded_areas: string[];
    must_haves: string[];
    deal_breakers: string[];
    preferences: Preference[];
    lifestyle_notes: string | null;
    room_search: boolean;
    strict_distance: boolean;
}

export interface Issue {
    field: string;
    kind: string;
    question: string;
    blocking: boolean;
}

export interface SourceState {
    status: "scanning" | "done" | "blocked" | "broken";
    count: number;
    complete: boolean;
    message: string;
}

export interface Progress {
    stage: string;
    sources: Record<string, SourceState>;
    warnings: string[];
    evaluated: number;
    to_evaluate: number;
    new: number;
    price_drops: number;
}

export interface Run {
    id: number;
    search_id: number;
    status: string;
    trigger: string;
    started_at: string;
    finished_at: string | null;
    progress: Progress;
    error: string | null;
}

export interface Watch {
    interval_minutes: number;
    active_start: string | null;
    active_end: string | null;
    enabled: number;
    last_run: string | null;
    next_run: string | null;
    baseline_done: number;
}

export interface Search {
    id: number;
    name: string;
    brief: string;
    draft: Criteria;
    criteria: Criteria | null;
    version: number;
    threshold: number;
    counts: { match: number; maybe: number; reject: number };
    watch: Watch | null;
    latest_run: Run | null;
    active_run_id: number | null;
    notifications: { id: number; kind: string; message: string; created_at: string }[];
    updated_at: string;
}

export interface BriefResult {
    search: Search;
    summary: string;
    issues: Issue[];
    blocking: Issue | null;
    ready: boolean;
}

export interface ResultCard {
    key: string;
    portal: string;
    url: string;
    title: string;
    address: string;
    area: string;
    price_pcm: number;
    bedrooms: number | null;
    photos: string[]; // every photo of the listing, first one is the cover
    added: string | null;
    first_seen: string;
    verdict: "match" | "maybe" | "reject";
    score: number;
    headline: string;
    distance_km: number | null;
    state: "none" | "saved" | "dismissed";
    removed: boolean;
    price_drop: { from: number; to: number } | null;
}

export interface ShortlistCard extends ResultCard {
    search_id: number;
    search_name: string;
}

export interface Evidence {
    preference: string;
    status: "met" | "unmet" | "unknown";
    quote: string;
    source: "text" | "photo"; // whether the evidence is in the description or a photo
    photo: number | null; // for photo evidence, which photo (1 is the first)
}

export interface PhotoNote {
    photo: number; // 1 is the first
    note: string;
}

export interface Detail {
    card: ResultCard;
    listing: {
        description: string;
        features: string[];
        photos: string[];
        url: string;
        address: string;
        title: string;
        portal: string;
        furnishing: string | null;
        available: string | null;
        property_type: string | null;
        bedrooms: number | null;
        price_pcm: number;
    };
    verdict: {
        score: number;
        breakdown: Record<string, number>;
        reasons: string[];
        risks: string[];
        evidence: Evidence[];
        photo_notes: PhotoNote[];
        distance_km: number | null;
        headline: string;
    };
    price_history: { price: number; seen_at: string }[];
    feedback: { state: string; note: string };
}

export interface AssistantStatus {
    active: string;
    live: number;
    problem: string | null;
    providers: { name: string; label: string; installed: boolean; active: boolean }[];
}

export class ApiError extends Error {
    constructor(
        message: string,
        public retry = false,
    ) {
        super(message);
    }
}

export function errorMessage(error: unknown): string {
    return error instanceof Error ? error.message : String(error);
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
    const response = await fetch(path, {
        method,
        headers: body === undefined ? undefined : { "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
        throw new ApiError(data.detail ?? `Request failed (${response.status})`, Boolean(data.retry));
    }
    return data as T;
}

const base = (id: number) => `/api/searches/${id}`;

export const api = {
    assistant: () => request<AssistantStatus>("GET", "/api/assistant"),
    selectAssistant: (provider: string) => request<AssistantStatus>("PUT", "/api/assistant", { provider }),
    listSearches: () => request<Search[]>("GET", "/api/searches"),
    createSearch: () => request<Search>("POST", "/api/searches"),
    shortlist: () => request<ShortlistCard[]>("GET", "/api/shortlist"),
    deleteSearch: (id: number) => request<unknown>("DELETE", base(id)),
    readBrief: (id: number, brief: string) => request<BriefResult>("POST", `${base(id)}/brief`, { brief }),
    reply: (id: number, text: string) => request<BriefResult>("POST", `${base(id)}/reply`, { text }),
    setCriteria: (id: number, criteria: Criteria) => request<BriefResult>("PUT", `${base(id)}/criteria`, criteria),
    rename: (id: number, name: string) => request<Search>("PUT", `${base(id)}/name`, { name }),
    startRun: (id: number) => request<{ run_id: number; already_running: boolean }>("POST", `${base(id)}/runs`),
    cancelRun: (id: number) => request<{ cancelled: boolean }>("POST", `${base(id)}/cancel`),
    getRun: (runId: number) => request<Run>("GET", `/api/runs/${runId}`),
    results: (id: number) => request<ResultCard[]>("GET", `${base(id)}/results`),
    clearResults: (id: number) => request<unknown>("DELETE", `${base(id)}/results`),
    detail: (id: number, key: string) => request<Detail>("GET", `${base(id)}/listing?key=${encodeURIComponent(key)}`),
    feedback: (id: number, key: string, state?: string, note?: string) =>
        request<{ state: string; note: string }>("PUT", `${base(id)}/feedback?key=${encodeURIComponent(key)}`, {
            state,
            note,
        }),
    startWatch: (id: number, interval_minutes: number, active_start: string | null, active_end: string | null) =>
        request<Watch>("PUT", `${base(id)}/watch`, { interval_minutes, active_start, active_end }),
    stopWatch: (id: number) => request<unknown>("DELETE", `${base(id)}/watch`),
    eventsUrl: (id: number) => `${base(id)}/events`,
};
