import type {
    Alert,
    AssistantStatus,
    Card,
    City,
    Job,
    ListingDetail,
    NearMiss,
    Point,
    Search,
    Suggestion,
    Verdict,
    Watch,
    Wishlist,
} from "./types";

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
    findArea: (q: string, city: City) =>
        call<{ label: string; geometry: GeoJSON.Geometry; point: Point | null }>(
            "GET",
            `/areas?q=${enc(q)}&city=${city}`,
        ),
    suggestPlaces: (q: string, city: City) => call<Suggestion[]>("GET", `/places?q=${enc(q)}&city=${city}`),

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
    nearMisses: (id: number) => call<NearMiss[]>("GET", `/searches/${id}/near-misses`),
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
