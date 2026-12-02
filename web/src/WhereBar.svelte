<script lang="ts">
    // On the map: where you want to be (green) and where to avoid (red). A station or street on the green side is
    // a place to be near; a neighbourhood or town is an area to search inside. Every click applies at once.
    import { Popover } from "bits-ui";
    import { SvelteSet } from "svelte/reactivity";
    import { api, errorMessage, type Destination, type Suggestion } from "./api";
    import { newId, type Draft } from "./draft.svelte";
    import PlacePicker from "./PlacePicker.svelte";
    import { centroid } from "./shapes";

    let {
        draft,
        drawing = $bindable(),
        toast,
    }: {
        draft: Draft;
        drawing: { avoid: boolean; shape: "polygon" } | null;
        toast: (text: string, kind?: "info" | "good" | "bad") => void;
    } = $props();

    let side = $state<"want" | "avoid">("want");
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

    let chips = $derived([
        ...draft.wishlist.destinations.map((place) => ({
            id: place.id,
            label: place.label || place.query,
            avoid: false,
            sub: describe(place),
        })),
        ...draft.wishlist.zones.map((zone) => ({
            id: zone.id,
            label: zone.label,
            avoid: zone.avoid,
            sub: zone.radius_km ? `${zone.radius_km} km around` : "whole area",
        })),
    ]);

    async function add(found: Suggestion) {
        typed = "";
        const want = side === "want";
        if (want && found.kind === "place") return draft.addPlace(found);
        finding = true;
        try {
            const area = await api.findArea(found.detail ? `${found.label}, ${found.detail}` : found.label);
            draft.addArea(found.label, area.geometry, !want, area.point ?? found.point);
        } catch (error) {
            toast(errorMessage(error), "bad");
        } finally {
            finding = false;
        }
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
            km: place?.max_km ?? zone?.radius_km ?? (zone?.avoid ? 0.5 : 1),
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
        if (zone && !zone.avoid && how !== "area") {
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
            list.destinations.unshift(newPlace);
            draft.retime(newPlace.id);
            return draft.changed();
        }
        if (zone?.avoid && how === "km") {
            draft.avoidAround(id, km, zone.point ?? centroid(zone.geometry!));
            return draft.changed();
        }
        // The whole named area instead: its outline has to be looked up first.
        const needsOutline = (place && how === "area") || (zone?.avoid && how === "area" && zone.radius_km);
        if (!needsOutline) return;
        busy.add(id);
        try {
            const area = await api.findArea(place ? place.query : zone!.label);
            if (place) {
                list.destinations = list.destinations.filter((d) => d.id !== id);
                list.zones.unshift({
                    id: newId(),
                    label: place.label,
                    geometry: area.geometry,
                    avoid: false,
                    point: place.point,
                });
            } else if (zone) {
                zone.geometry = area.geometry;
                zone.radius_km = null;
            }
            draft.changed();
        } catch (error) {
            toast(errorMessage(error), "bad");
        } finally {
            busy.delete(id);
        }
    }

    const tabs = (avoid: boolean): [How, string][] =>
        avoid
            ? [
                  ["area", "Whole area"],
                  ["km", "Distance"],
              ]
            : [
                  ["minutes", "Travel time"],
                  ["km", "Distance"],
                  ["area", "Whole area"],
              ];
</script>

<div class="map-overlay">
    <div class="map-bar" class:needed={draft.needsWhere}>
        <div class="segmented" role="group" aria-label="Add to">
            <button aria-pressed={side === "want"} onclick={() => (side = "want")}>
                <span class="dot good"></span> Want
            </button>
            <button aria-pressed={side === "avoid"} onclick={() => (side = "avoid")}>
                <span class="dot bad"></span> Avoid
            </button>
        </div>
        <PlacePicker
            bind:value={typed}
            placeholder={side === "want" ? "Search a place or an area…" : "Search an area to avoid…"}
            onPick={add}
        />
        {#if finding}<span class="spinner"></span>{/if}
        <button
            class="btn ghost"
            aria-pressed={!!drawing}
            onclick={() => (drawing = drawing ? null : { avoid: side === "avoid", shape: "polygon" })}
        >
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20l4-1L19 8l-3-3L5 16zM14 7l3 3" /></svg>
            {drawing ? "Cancel" : "Draw"}
        </button>
    </div>

    {#if chips.length}
        <div class="map-chips">
            {#each chips as chip (chip.id)}
                <Popover.Root open={edit?.id === chip.id} onOpenChange={(open) => openEditor(chip.id, open)}>
                    <Popover.Trigger class="map-chip {chip.avoid ? 'avoid' : 'want'}">
                        {#if draft.computing.has(chip.id) || busy.has(chip.id)}
                            <span class="spinner small"></span>
                        {:else}
                            <span class="dot {chip.avoid ? 'bad' : 'good'}"></span>
                        {/if}
                        <span class="chip-label">{chip.label}</span>
                        <span class="chip-sub">{chip.sub}</span>
                    </Popover.Trigger>
                    <Popover.Portal>
                        <Popover.Content class="popover chip-editor" sideOffset={8} align="start">
                            {#if edit}
                                <div class="editor-head">
                                    <span class="dot {chip.avoid ? 'bad' : 'good'}"></span>
                                    <h3>{chip.label}</h3>
                                    <button
                                        class="icon-btn danger"
                                        aria-label={`Remove ${chip.label}`}
                                        title="Remove"
                                        onclick={() => remove(chip.id)}
                                    >
                                        <svg viewBox="0 0 24 24" aria-hidden="true">
                                            <path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3" />
                                        </svg>
                                    </button>
                                </div>
                                <div class="tabs-mini" role="tablist" aria-label="How">
                                    {#each tabs(chip.avoid) as [how, label]}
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
                                                step={chip.avoid ? 0.1 : 0.5}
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
            {/each}
        </div>
    {/if}
</div>
