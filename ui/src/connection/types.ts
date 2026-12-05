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

export type City = "london" | "nyc";

export type Wishlist = {
    city: City;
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
    copies?: number; // listings of homes already being checked, skipped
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
    counts: Record<Verdict, number>;
    watch: Watch | null;
    unseen_alerts: number;
    hunt: Job | null;
    changes?: string[];
};

// Another listing of the same home.
export type Elsewhere = { key: string; portal: string; url: string; rent_pcm: number | null };

// A limit that refused homes by a small margin: how many each raise of it would let through.
export type NearMiss = {
    criterion: string; // "budget", "commute:<place id>" or "near:<place id>"
    label: string;
    unit: string; // "min", "km", or the currency symbol for the budget
    steps: { raise_by: number; homes: number }[];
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
    also_on?: Elsewhere[]; // the same home on other portals, or relisted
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
