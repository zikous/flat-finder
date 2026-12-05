<script lang="ts">
    // On the map: where you want to be, in green. A station or street is a place to be near; a neighbourhood or
    // town is an area to search inside. A part of a green area can be left out (a street you dislike, a noisy
    // estate): it is cut out of that area, so avoiding only ever means "not this bit of where I want to be".
    import { Popover } from "bits-ui";
    import { SvelteSet } from "svelte/reactivity";
    import { api, errorMessage } from "../connection/api";
    import type { Destination, Suggestion } from "../connection/types";
    import { newId, type Draft } from "../search/draft.svelte";
    import PlacePicker from "./PlacePicker.svelte";
    import { centroid, circle } from "./shapes";

    let {
        draft,
        drawing = $bindable(),
        toast,
    }: {
        draft: Draft;
        drawing: { avoid: boolean; shape: "polygon"; within?: string; label?: string } | null;
        toast: (text: string, kind?: "info" | "good" | "bad") => void;
    } = $props();

    let typed = $state("");
    let finding = $state(false); // looking up an area's outline
    const busy = new SvelteSet<string>(); // chips being changed into another kind

    const BY = { walk: "on foot", transit: "by transit", cycle: "by bike" };
    const describe = (place: Destination) =>
        place.max_minutes
            ? `${place.max_minutes} min ${BY[place.mode]}`
            : place.max_km
              ? `${place.max_km} km`
              : "nearby";

    // Every wanted place or area, with the parts left out of it. A part with no green area around it (the
    // assistant can set one up from a request) stays on its own, in red, so it can still be seen and removed.
    let parts = $derived(draft.wishlist.zones.filter((zone) => zone.avoid));
    let chips = $derived([
        ...draft.wishlist.destinations.map((place) => ({
            id: place.id,
            label: place.label || place.query,
            avoid: false,
            sub: describe(place),
        })),
        ...draft.wishlist.zones
            .filter((zone) => !zone.avoid)
            .map((zone) => ({
                id: zone.id,
                label: zone.label,
                avoid: false,
                sub: zone.radius_km ? `${zone.radius_km} km around` : "whole area",
            })),
    ]);
    let wanted = $derived(new Set(chips.map((chip) => chip.id)));
    let loose = $derived(
        parts
            .filter((part) => !part.within || !wanted.has(part.within))
            .map((part) => ({ id: part.id, label: part.label, avoid: true, sub: "left out" })),
    );
    const partsOf = (id: string) => parts.filter((part) => part.within === id);

    async function outline(found: Suggestion) {
        const area = await api.findArea(
            found.detail ? `${found.label}, ${found.detail}` : found.label,
            draft.wishlist.city,
        );
        return { geometry: area.geometry, point: area.point ?? found.point };
    }

    async function add(found: Suggestion) {
        typed = "";
        if (found.kind === "place") return draft.addPlace(found);
        finding = true;
        try {
            const area = await outline(found);
            draft.addArea(found.label, area.geometry, area.point);
        } catch (error) {
            toast(errorMessage(error), "bad");
        } finally {
            finding = false;
        }
    }

    // Leaving out a part of a green area: a neighbourhood's outline, or a small circle around a street or station.
    let cutting = $state("");
    let cutOpen = $state<string | null>(null);
    async function leaveOut(within: string, found: Suggestion) {
        cutting = "";
        busy.add(within);
        try {
            const area = await outline(found).catch(() => {
                if (!found.point) throw new Error(`Couldn't find the outline of ${found.label}`);
                return { geometry: circle(found.point, 0.4), point: found.point };
            });
            draft.addArea(found.label, area.geometry, area.point, within);
        } catch (error) {
            toast(errorMessage(error), "bad");
        } finally {
            busy.delete(within);
        }
    }

    function drawPart(within: string, label: string) {
        edit = null;
        drawing = { avoid: true, shape: "polygon", within, label };
    }

    // Editing a chip: the choice is kept aside until "Apply", then applied at once and the editor closes.
    type How = "area" | "minutes" | "km";
    type Edit = { id: string; how: How; minutes: number; km: number; mode: Destination["mode"] };
    let edit = $state<Edit | null>(null);
    const MINUTES = [5, 10, 15, 20, 25, 30, 40, 45, 60];

    function openEditor(id: string, open: boolean) {
        if (!open) {
            if (edit?.id === id) edit = null;
            return;
        }
        const place = draft.wishlist.destinations.find((d) => d.id === id);
        const zone = draft.wishlist.zones.find((z) => z.id === id);
        edit = {
            id,
            how: place ? (place.max_km ? "km" : "minutes") : zone?.radius_km ? "km" : "area",
            minutes: place?.max_minutes ?? 20,
            km: place?.max_km ?? zone?.radius_km ?? 1,
            mode: place?.mode ?? "walk",
        };
    }

    function remove(id: string) {
        edit = null;
        draft.remove(id);
    }

    async function apply() {
        if (!edit) return;
        const { id, how, minutes, km, mode } = edit;
        edit = null;
        const list = draft.wishlist;
        const place = list.destinations.find((d) => d.id === id);
        const zone = list.zones.find((z) => z.id === id);

        if (place && how !== "area") {
            const retime = how === "minutes" && (place.max_minutes !== minutes || place.mode !== mode);
            place.max_minutes = how === "minutes" ? minutes : null;
            place.max_km = how === "km" ? km : null;
            place.mode = mode;
            if (retime) draft.retime(id);
            return draft.changed();
        }
        if (zone && how !== "area") {
            const newPlace: Destination = {
                id: newId(),
                label: zone.label,
                query: zone.label,
                point: zone.point ?? centroid(zone.geometry!),
                max_minutes: how === "minutes" ? minutes : null,
                max_km: how === "km" ? km : null,
                mode,
                tolerance_pct: 10,
                reach: null,
                reach_basis: null,
            };
            list.zones = list.zones.filter((z) => z.id !== id);
            for (const part of list.zones) if (part.within === id) part.within = newPlace.id; // parts stay cut out
            list.destinations.unshift(newPlace);
            draft.retime(newPlace.id);
            return draft.changed();
        }
        // The whole named area instead: its outline has to be looked up first.
        if (!place || how !== "area") return;
        busy.add(id);
        try {
            const area = await api.findArea(place.query, draft.wishlist.city);
            const zoneId = newId();
            list.destinations = list.destinations.filter((d) => d.id !== id);
            for (const part of list.zones) if (part.within === id) part.within = zoneId;
            list.zones.unshift({
                id: zoneId,
                label: place.label,
                geometry: area.geometry,
                avoid: false,
                point: place.point,
            });
            draft.changed();
        } catch (error) {
            toast(errorMessage(error), "bad");
        } finally {
            busy.delete(id);
        }
    }

    const TABS: [How, string][] = [
        ["minutes", "Travel time"],
        ["km", "Distance"],
        ["area", "Whole area"],
    ];
</script>

<div class="map-overlay">
    <div class="map-bar" class:needed={draft.needsWhere}>
        <svg class="map-bar-icon" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM20 20l-4-4" />
        </svg>
        <PlacePicker
            bind:value={typed}
            city={draft.wishlist.city}
            placeholder="Add a place to be near, or an area to live in…"
            onPick={add}
        />
        {#if finding}<span class="spinner"></span>{/if}
        <!-- A polygon with its corner points, like a drawing tool: the icon is the whole button -->
        <button
            class="btn ghost tool"
            aria-pressed={!!drawing}
            aria-label={drawing ? "Stop drawing" : "Draw an area"}
            title={drawing ? "Stop drawing" : "Draw an area on the map"}
            onclick={() => (drawing = drawing ? null : { avoid: false, shape: "polygon" })}
        >
            <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d="M6 7l11-2 3 9-8 6-7-4z" />
                <circle cx="6" cy="7" r="1.6" />
                <circle cx="17" cy="5" r="1.6" />
                <circle cx="20" cy="14" r="1.6" />
                <circle cx="12" cy="20" r="1.6" />
                <circle cx="5" cy="16" r="1.6" />
            </svg>
        </button>
    </div>

    {#if chips.length}
        <div class="map-chips">
            {#each [...chips, ...loose] as chip (chip.id)}
                {@const cut = chip.avoid ? [] : partsOf(chip.id)}
                <div class="chip-group">
                    <div class="chip-pill {chip.avoid ? 'avoid' : 'want'}">
                        <span class="map-chip">
                            {#if draft.computing.has(chip.id) || busy.has(chip.id)}
                                <span class="spinner small"></span>
                            {:else}
                                <span class="dot {chip.avoid ? 'bad' : 'good'}"></span>
                            {/if}
                            <span class="chip-label">{chip.label}</span>
                            <span class="chip-sub">{chip.sub}</span>
                        </span>
                        {#if !chip.avoid}
                            <Popover.Root
                                open={edit?.id === chip.id}
                                onOpenChange={(open) => openEditor(chip.id, open)}
                            >
                                <Popover.Trigger
                                    class="chip-action"
                                    title={`Edit ${chip.label}`}
                                    aria-label={`Edit ${chip.label}`}
                                >
                                    <svg viewBox="0 0 24 24" aria-hidden="true">
                                        <path d="M4 20l4-1L19 8l-3-3L5 16zM14 7l3 3" />
                                    </svg>
                                </Popover.Trigger>
                                <Popover.Portal>
                                    <Popover.Content class="popover chip-editor" sideOffset={8} align="start">
                                        {#if edit}
                                            <div class="editor-head">
                                                <span class="dot {chip.avoid ? 'bad' : 'good'}"></span>
                                                <h3>{chip.label}</h3>
                                            </div>

                                            <div class="tabs-mini" role="tablist" aria-label="How">
                                                {#each TABS as [how, label]}
                                                    <button
                                                        role="tab"
                                                        aria-selected={edit.how === how}
                                                        onclick={() => edit && (edit.how = how)}
                                                    >
                                                        {label}
                                                    </button>
                                                {/each}
                                            </div>
                                            {#if edit.how === "minutes"}
                                                <div class="editor-fields">
                                                    <label for="edit-minutes">Within</label>
                                                    <select id="edit-minutes" bind:value={edit.minutes}>
                                                        {#each [...new Set( [...MINUTES, edit.minutes] )].sort((a, b) => a - b) as minutes}
                                                            <option value={minutes}>{minutes} min</option>
                                                        {/each}
                                                    </select>
                                                    <label for="edit-mode">By</label>
                                                    <select id="edit-mode" bind:value={edit.mode}>
                                                        <option value="walk">On foot</option>
                                                        <option value="transit">Public transport</option>
                                                        <option value="cycle">Bike</option>
                                                    </select>
                                                </div>
                                            {:else if edit.how === "km"}
                                                <div class="editor-fields">
                                                    <label for="edit-km">Within</label>
                                                    <span class="with-unit">
                                                        <input
                                                            id="edit-km"
                                                            type="number"
                                                            min="0.1"
                                                            step="0.5"
                                                            bind:value={edit.km}
                                                        />
                                                        <span>km</span>
                                                    </span>
                                                </div>
                                            {:else}
                                                <p class="editor-note">Anywhere inside {chip.label}</p>
                                            {/if}
                                            <div class="editor-actions">
                                                <button class="btn" onclick={() => (edit = null)}>Cancel</button>
                                                <button class="btn primary" onclick={apply}>Apply</button>
                                            </div>
                                        {/if}
                                    </Popover.Content>
                                </Popover.Portal>
                            </Popover.Root>
                        {/if}
                        {#if !chip.avoid}
                            <Popover.Root
                                open={cutOpen === chip.id}
                                onOpenChange={(open) => (cutOpen = open ? chip.id : null)}
                            >
                                <Popover.Trigger
                                    class="chip-action"
                                    title={`Leave a part of ${chip.label} out`}
                                    aria-label={`Leave a part of ${chip.label} out`}
                                >
                                    <svg viewBox="0 0 24 24" aria-hidden="true">
                                        <path d="M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM8 12h8" />
                                    </svg>
                                </Popover.Trigger>
                                <Popover.Portal>
                                    <Popover.Content class="popover chip-editor" sideOffset={8} align="start">
                                        <h3>Leave out of {chip.label}</h3>
                                        <p class="editor-note">
                                            Homes there won't be shown. Pick a street, estate or neighbourhood, or draw
                                            the part yourself.
                                        </p>
                                        <PlacePicker
                                            bind:value={cutting}
                                            city={draft.wishlist.city}
                                            placeholder="Search a street, estate or area"
                                            onPick={(found) => ((cutOpen = null), leaveOut(chip.id, found))}
                                        />
                                        <button
                                            class="btn"
                                            onclick={() => ((cutOpen = null), drawPart(chip.id, chip.label))}
                                        >
                                            <svg viewBox="0 0 24 24" aria-hidden="true">
                                                <path d="M4 20l4-1L19 8l-3-3L5 16zM14 7l3 3" />
                                            </svg>
                                            Draw it on the map
                                        </button>
                                    </Popover.Content>
                                </Popover.Portal>
                            </Popover.Root>
                        {/if}
                        <button
                            class="chip-action danger"
                            title={`Remove ${chip.label}`}
                            aria-label={`Remove ${chip.label}`}
                            onclick={() => remove(chip.id)}
                        >
                            <svg viewBox="0 0 24 24" aria-hidden="true">
                                <path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3" />
                            </svg>
                        </button>
                    </div>

                    {#each cut as part (part.id)}
                        <span class="part-chip">
                            <span class="part-name">Not {part.label}</span>
                            <button
                                class="part-remove"
                                aria-label={`Include ${part.label} again`}
                                title="Include it again"
                                onclick={() => draft.remove(part.id)}
                            >
                                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>
                            </button>
                        </span>
                    {/each}
                </div>
            {/each}
        </div>
    {/if}
</div>
