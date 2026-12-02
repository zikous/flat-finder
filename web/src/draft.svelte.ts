// The search being edited. Both the map bar and the criteria panel change this one copy; it is saved by itself
// (typing a moment later, clicks at once). The server's reply is merged in, never swapped in, so nothing on the
// page is rebuilt while the renter types: only what the server works out (travel-time areas) is taken from it.
import { api, errorMessage, type Point, type Search, type Suggestion, type Wishlist } from "./api";
import { SvelteSet } from "svelte/reactivity";
import { circle } from "./shapes";

export const newId = () => Math.random().toString(36).slice(2, 10);

const TYPING_PAUSE = 600;

export class Draft {
    saved = $state<Search>(null!); // the search as the server last confirmed it
    wishlist = $state<Wishlist>(null!);
    saving = $state(false);
    computing = new SvelteSet<string>(); // places whose travel-time area the server is working out
    #edits = 0; // counts changes, so an older reply never overwrites newer ones
    #timer: ReturnType<typeof setTimeout> | undefined;
    #pending: Promise<void> | null = null;
    #onSaved: (search: Search) => void;
    #onError: (message: string) => void;

    constructor(search: Search, onSaved: (search: Search) => void, onError: (message: string) => void) {
        this.saved = search;
        this.wishlist = structuredClone($state.snapshot(search.draft)) as Wishlist;
        this.wishlist.wishes.forEach((wish) => (wish.id ||= newId()));
        this.#onSaved = onSaved;
        this.#onError = onError;
    }

    // --- what is missing, worked out here so it updates as soon as something is typed ------------------------

    get needsBudget() {
        const { min, max } = this.wishlist.budget;
        return !max || (min != null && min > max);
    }
    get needsWhere() {
        return !this.wishlist.destinations.length && !this.wishlist.zones.length;
    }
    get ready() {
        return !this.needsBudget && !this.needsWhere;
    }
    /** A question the assistant thinks is worth answering (never blocking), for a light hint on the form. */
    suggestion(...prefixes: string[]) {
        return this.saved.questions.find((q) => !q.blocking && prefixes.some((prefix) => q.field.startsWith(prefix)));
    }
    /** The server works out this place's travel-time area again on the next save. */
    retime(id: string) {
        const place = this.wishlist.destinations.find((d) => d.id === id);
        if (!place?.max_minutes) return;
        place.reach_basis = null;
        this.computing.add(id);
    }

    /** Places saved before the current kind of travel-time area get theirs worked out again. */
    refreshOutdated() {
        const outdated = this.wishlist.destinations.filter(
            (place) => place.max_minutes && place.point && !place.reach_basis?.startsWith("v2|"),
        );
        outdated.forEach((place) => this.retime(place.id));
        if (outdated.length) this.changed();
    }

    // --- saving ------------------------------------------------------------------------------------------------

    /** Typing: saved once the renter pauses. */
    typed() {
        this.#edits += 1;
        clearTimeout(this.#timer);
        this.#timer = setTimeout(() => this.#save(), TYPING_PAUSE);
    }

    /** A click (add, remove, apply): saved at once. */
    changed() {
        this.#edits += 1;
        this.#save();
    }

    /** Wait for anything not yet saved (before a hunt starts). */
    async flush() {
        if (this.#timer) await this.#save();
        else if (this.#pending) await this.#pending;
    }

    #save(): Promise<void> {
        clearTimeout(this.#timer);
        this.#timer = undefined;
        const sent = this.#edits;
        this.saving = true;
        const request = api
            .saveWishlist(this.saved.id, $state.snapshot(this.wishlist) as Wishlist)
            .then((next) => {
                this.#absorb(next.draft);
                if (sent === this.#edits) {
                    this.saved = next;
                    this.#onSaved(next);
                }
            })
            .catch((error) => {
                this.computing.clear();
                this.#onError(errorMessage(error));
            })
            .finally(() => {
                if (this.#pending === request) {
                    this.#pending = null;
                    this.saving = false;
                }
            });
        this.#pending = request;
        return request;
    }

    /** Take what the server worked out, for the items that still are as they were sent. */
    #absorb(server: Wishlist) {
        for (const place of this.wishlist.destinations) {
            const found = server.destinations.find((d) => d.id === place.id);
            if (!found || found.max_minutes !== place.max_minutes || found.mode !== place.mode) continue;
            place.point ??= found.point;
            if (this.computing.delete(place.id) || found.reach_basis !== place.reach_basis) {
                place.reach = found.reach;
                place.reach_basis = found.reach_basis;
            }
        }
        for (const zone of this.wishlist.zones) {
            const found = server.zones.find((z) => z.id === zone.id);
            if (found && !zone.geometry) zone.geometry = found.geometry;
            if (found && !zone.point) zone.point = found.point;
        }
    }

    // --- changes -----------------------------------------------------------------------------------------------

    addPlace(found: Suggestion) {
        const id = newId();
        this.wishlist.destinations.unshift({
            id,
            label: found.label,
            query: found.detail ? `${found.label}, ${found.detail}` : found.label,
            point: found.point,
            max_km: null,
            max_minutes: 30,
            mode: "transit",
            tolerance_pct: 10,
            reach: null,
            reach_basis: null,
        });
        this.computing.add(id);
        this.changed();
    }

    addArea(label: string, geometry: GeoJSON.Geometry, avoid: boolean, point: Point | null) {
        this.wishlist.zones.unshift({ id: newId(), label, geometry, avoid, point });
        this.changed();
    }

    addDrawn(geometry: GeoJSON.Geometry, avoid: boolean) {
        const count = this.wishlist.zones.filter((zone) => zone.avoid === avoid).length + 1;
        this.addArea(`${avoid ? "Avoid" : "Area"} ${count}`, geometry, avoid, null);
    }

    remove(id: string) {
        this.wishlist.destinations = this.wishlist.destinations.filter((d) => d.id !== id);
        this.wishlist.zones = this.wishlist.zones.filter((z) => z.id !== id);
        this.changed();
    }

    /** Avoid everything within `km` of an avoided area's centre, instead of the area itself. */
    avoidAround(id: string, km: number, centre: Point) {
        const zone = this.wishlist.zones.find((z) => z.id === id);
        if (!zone) return;
        zone.point = centre;
        zone.radius_km = km;
        zone.geometry = circle(centre, km);
    }
}
