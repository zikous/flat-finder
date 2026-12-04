// The shapes the server sends, and one function per API call.

export type Point = { lat: number; lon: number };
export type Mode = "transit" | "cycle" | "walk";
export type WishKind = "must" | "nice" | "avoid";
export type Verdict = "match" | "maybe" | "reject";

export type Destination = {
    id: string;
    label: string;
    query: string;
    point: Point | null;
    max_km: number | null;
    max_minutes: number | null;
    mode: Mode;
    tolerance_pct: number;
    reach?: GeoJSON.Geometry | null; // the real area reachable in time, worked out by the server
    reach_basis?: string | null;
};

export type Zone = {
    id: string;
    label: string;
    geometry: GeoJSON.Geometry | null;
    avoid: boolean;
    point?: Point | null; // where the area was found (named areas)
    radius_km?: number | null; // "within N km of" it, instead of the whole area
    within?: string | null; // a part left out of a wanted place or area: that one's id
};

export type Wish = {
    id: string;
    text: string;
    kind: WishKind;
    weight: number;
    look_in: ("text" | "photos")[];
};

export type Wishlist = {
    budget: { max: number | null; min: number | null; tolerance_pct: number };
    bedrooms: { min: number | null; max: number | null };
    kinds: ("flat" | "house" | "studio")[];
    furnishing: "furnished" | "unfurnished" | "any";
    move_in_by: string | null;
    destinations: Destination[];
    zones: Zone[];
    wishes: Wish[];
    rooms: boolean;
};

export type Question = {
    id: string;
    field: string;
    text: string;
    why: string;
    kind: "number" | "choice" | "multi" | "place" | "date" | "text" | "yesno";
    options: string[];
    suggested: string | null;
    blocking: boolean;
};

export type PortalProgress = {
    label: string;
    status: "scanning" | "done" | "blocked" | "problem";
    found: number;
    areas_done: number;
    areas_total: number;
    complete: boolean;
    message: string;
};

export type HuntProgress = {
    stage?: "areas" | "scanning" | "checking" | "done";
    areas?: string[];
    portals?: Record<string, PortalProgress>;
    facts?: { placed: number; opened: number; trips: number; read: number };
    checked?: { seen: number; rejected: number; finished: number; skipped: number };
    current?: { title: string; fact: "listing" | "position" | "details" | "trip" | "wish" } | null;
    budget?: { pages: number; readings: number };
    assistant_problem?: string | null;
    matches?: number;
    maybes?: number;
    eta_seconds?: number | null;
};

export type Job = {
    id: number;
    kind: string;
    payload: Record<string, any>;
    status: "queued" | "running" | "done" | "failed" | "cancelled" | "interrupted";
    trigger: "user" | "watch" | "background";
    progress: HuntProgress;
    result: Record<string, any> | null;
    error: string | null;
    created_at: string;
    started_at: string | null;
    finished_at: string | null;
};

export type Watch = {
    search_id: number;
    interval_minutes: number;
    active_start: string | null;
    active_end: string | null;
    last_run: string | null;
    next_run: string | null;
};

export type Search = {
    id: number;
    name: string;
    brief: string;
    draft: Wishlist;
    wishlist: Wishlist | null;
    questions: Question[];
    summary: string;
    threshold: number;
    version: number;
    updated_at: string;
    ready: boolean;
    country: string; // the country it was made for
    country_name: string;
    compatible: boolean; // made for the country this setup searches in
    counts: Record<Verdict, number>;
    watch: Watch | null;
    unseen_alerts: number;
    hunt: Job | null;
    changes?: string[];
};

export type Card = {
    key: string;
    portal: string;
    url: string;
    title: string;
    address: string;
    rent_pcm: number | null;
    bedrooms: number | null;
    photos: string[];
    point: Point | null;
    verdict: Verdict;
    score: number;
    headline: string;
    complete: boolean;
    travel: string[];
    caveats: string[];
    state?: "saved" | "dismissed" | "none";
    note?: string;
    removed?: boolean;
    first_seen?: string;
    price_drop?: number;
    search_id?: number;
    search_name?: string;
};

export type Judgement = {
    criterion: string;
    label: string;
    group: "price" | "location" | "wishes" | "freshness" | "size" | "filters";
    outcome: "pass" | "stretch" | "fail" | "unknown";
    value: number;
    confidence: number;
    reason: string;
    evidence: string;
    photo: number | null;
    hard: boolean;
};

export type Appraisal = {
    verdict: Verdict;
    score: number;
    headline: string;
    judgements: Judgement[];
    parts: { group: string; value: number; weight: number; confidence: number }[];
    reasons: string[];
    caveats: string[];
    risks: string[];
    photo_notes: { photo: number; note: string }[];
    condition: string;
    complete: boolean;
};

export type Listing = {
    portal: string;
    url: string;
    title: string;
    address: string;
    rent_pcm: number | null;
    bedrooms: number | null;
    bathrooms: number | null;
    kind: string | null;
    furnishing: string | null;
    available: string | null;
    size_sqft: number | null;
    description: string;
    features: string[];
    photos: { url: string; kind: "photo" | "floorplan" }[];
    place: { point: Point | null; precision: string; postcode: string | null; district: string | null };
    added: string | null;
    detailed: boolean;
};

export type ListingDetail = {
    listing: Listing;
    appraisal: Appraisal;
    card: Card;
    price_history: { rent: number; seen_at: string }[];
    feedback: { state: "saved" | "dismissed" | "none"; note: string };
};

export type Suggestion = { label: string; detail: string; point: Point; kind: "place" | "area" };
export type Alert = {
    id: number;
    search_id: number;
    listing_key: string | null;
    kind: string;
    message: string;
    seen: number;
    created_at: string;
};
export type AssistantStatus = {
    active: string;
    working: number;
    problem: string | null;
    tools: { name: string; label: string; installed: boolean }[];
};

export class ApiError extends Error {
    constructor(
        message: string,
        public status = 0,
        public retry = false,
    ) {
        super(message);
    }
}

export function errorMessage(error: unknown): string {
    return error instanceof Error ? error.message : String(error);
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
    let response: Response;
    try {
        response = await fetch(`/api${path}`, {
            method,
            headers: body === undefined ? {} : { "Content-Type": "application/json" },
            body: body === undefined ? undefined : JSON.stringify(body),
        });
    } catch {
        throw new ApiError("Can't reach Flat Finder. Is it still running?", 0, true);
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
        const detail = typeof data.detail === "string" ? data.detail : "Something went wrong";
        throw new ApiError(detail, response.status, Boolean(data.retry));
    }
    return data as T;
}

const enc = encodeURIComponent;

export const api = {
    searches: () => call<Search[]>("GET", "/searches"),
    search: (id: number) => call<Search>("GET", `/searches/${id}`),
    createSearch: (name = "New search") => call<Search>("POST", "/searches", { name }),
    changeSearch: (id: number, changes: { name?: string; threshold?: number }) =>
        call<Search>("PATCH", `/searches/${id}`, changes),
    deleteSearch: (id: number) => call<unknown>("DELETE", `/searches/${id}`),

    readBrief: (id: number, brief: string) => call<Search>("POST", `/searches/${id}/brief`, { brief }),
    answer: (id: number, answers: Record<string, string>, note = "") =>
        call<Search>("POST", `/searches/${id}/answers`, { answers, note }),
    saveWishlist: (id: number, wishlist: Wishlist) => call<Search>("PUT", `/searches/${id}/wishlist`, wishlist),
    findArea: (q: string) =>
        call<{ label: string; geometry: GeoJSON.Geometry; point: Point | null }>("GET", `/areas?q=${enc(q)}`),
    suggestPlaces: (q: string) => call<Suggestion[]>("GET", `/places?q=${enc(q)}`),

    startHunt: (id: number) => call<Job>("POST", `/searches/${id}/hunt`),
    cancelHunt: (id: number) => call<{ cancelled: boolean }>("DELETE", `/searches/${id}/hunt`),
    job: (id: number, wait = 0) => call<Job>("GET", `/jobs/${id}?wait=${wait}`),

    results: (
        id: number,
        params: { verdicts: Verdict[]; sort: string; saved_only?: boolean; include_dismissed?: boolean },
    ) => {
        const query = new URLSearchParams({ sort: params.sort, limit: "200" });
        params.verdicts.forEach((verdict) => query.append("verdict", verdict));
        if (params.saved_only) query.set("saved_only", "true");
        if (params.include_dismissed) query.set("include_dismissed", "true");
        return call<{ counts: Record<Verdict, number>; items: Card[] }>("GET", `/searches/${id}/results?${query}`);
    },
    listing: (id: number, key: string) => call<ListingDetail>("GET", `/searches/${id}/listings/${enc(key)}`),
    checkNow: (id: number, key: string) => call<Job>("POST", `/searches/${id}/listings/${enc(key)}/check`),
    feedback: (id: number, key: string, change: { state?: string; note?: string }) =>
        call<{ state: string; note: string }>("PUT", `/searches/${id}/listings/${enc(key)}/feedback`, change),

    watch: (id: number, interval_minutes: number) => call<Watch>("PUT", `/searches/${id}/watch`, { interval_minutes }),
    unwatch: (id: number) => call<unknown>("DELETE", `/searches/${id}/watch`),
    alerts: () => call<{ items: Alert[]; unseen: Record<string, number> }>("GET", "/alerts"),
    alertsSeen: () => call<unknown>("POST", "/alerts/seen"),

    assistant: () => call<AssistantStatus>("GET", "/assistant"),
    selectAssistant: (name: string) => call<AssistantStatus>("PUT", "/assistant", { name }),
};

// The country the server searches in: how amounts and dates are written, which portals, the examples shown. It is
// loaded once before the app is shown (see App.svelte); until then it reads as the UK, so nothing is ever blank.
export type CountryInfo = {
    code: string;
    name: string;
    currency: string;
    symbol: string;
    locale: string;
    coverage: string;
    map_center: [number, number];
    map_zoom: number;
    place_hint: string;
    example_brief: string;
    portals: { name: string; label: string }[];
};
export const country: CountryInfo = {
    code: "gb",
    name: "United Kingdom",
    currency: "GBP",
    symbol: "£",
    locale: "en-GB",
    coverage: "",
    map_center: [-1.9, 52.5],
    map_zoom: 5.5,
    place_hint: "A place, station, street or postcode",
    example_brief: "",
    portals: [],
};
export async function loadCountry() {
    const found = await call<{ active: CountryInfo }>("GET", "/country").catch(() => null);
    if (found) Object.assign(country, found.active);
}

export const money = (amount: number | null | undefined) =>
    amount == null
        ? "—"
        : new Intl.NumberFormat(country.locale, {
              style: "currency",
              currency: country.currency,
              maximumFractionDigits: 0,
          }).format(amount);

export const VERDICTS: Record<Verdict, string> = { match: "Match", maybe: "Maybe", reject: "Refused" };

export const STAGES: Record<NonNullable<HuntProgress["stage"]>, string> = {
    areas: "Finding the areas to search",
    scanning: "Searching the portals",
    checking: "Checking the homes",
    done: "Finishing",
};

// What the hunt is finding out about the home it is on.
export const FACTS: Record<string, string> = {
    listing: "Looking at",
    position: "Placing on the map",
    trip: "Timing the journey from",
    details: "Opening the listing for",
    wish: "Reading the ad and photos of",
};

export const portalLabel = (name: string) => country.portals.find((portal) => portal.name === name)?.label ?? name;
