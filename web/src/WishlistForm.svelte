<script lang="ts">
    // The search criteria. Every change is saved by itself a moment later; "Where" has its own small map.
    import {
        api,
        errorMessage,
        type Destination,
        type Question,
        type Search,
        type Suggestion,
        type Wishlist,
        type Zone,
    } from "./api";
    import { Popover } from "bits-ui";
    import { onMount } from "svelte";
    import MapView from "./MapView.svelte";
    import PlacePicker from "./PlacePicker.svelte";
    import { centroid, circle } from "./shapes";

    let {
        search,
        onChange,
        toast,
    }: {
        search: Search;
        onChange: (search: Search) => void;
        toast: (text: string, kind?: "info" | "good" | "bad") => void;
    } = $props();

    // An editable copy, refreshed whenever the saved search changes.
    /* svelte-ignore state_referenced_locally */
    let draft = $state<Wishlist>(structuredClone($state.snapshot(search.draft)));
    let saving = $state(false);
    let newWish = $state({ want: "", avoid: "" }); // Enter adds it
    let drawing = $state<{ avoid: boolean; shape: "polygon" } | null>(null);
    let edits = $state(0); // counts changes, so an older save never overwrites newer typing
    let timer: ReturnType<typeof setTimeout> | undefined;

    $effect(() => {
        draft = structuredClone($state.snapshot(search.draft));
    });

    const newId = () => Math.random().toString(36).slice(2, 10);

    // What is still missing, shown on the form itself: "needed" stops a search; "suggest" is worth filling in.
    const flag = (...prefixes: string[]) =>
        search.questions.find((question) => prefixes.some((prefix) => question.field.startsWith(prefix)));
    const missing = flag;
    const tone = (question: Question | undefined) => (question ? (question.blocking ? "needed" : "suggest") : "");

    function touched() {
        edits += 1;
        clearTimeout(timer);
        timer = setTimeout(save, 700);
    }

    async function save() {
        clearTimeout(timer);
        const sent = edits;
        saving = true;
        try {
            const next = await api.saveWishlist(search.id, $state.snapshot(draft) as Wishlist);
            if (sent === edits) {
                onChange(next);
                edits = 0;
            }
        } catch (error) {
            toast(errorMessage(error), "bad");
        } finally {
            saving = false;
        }
    }

    // How far from each place a home may be: the real area the server worked out (the previous one stays drawn
    // while a new one is being worked out), or an exact circle for a distance limit.
    let reach = $derived(
        Object.fromEntries(
            draft.destinations.flatMap((place): [string, number | GeoJSON.Geometry][] => {
                if (place.max_km) return [[place.id, place.max_km * (1 + place.tolerance_pct / 100)]];
                const saved = search.draft.destinations.find((d) => d.id === place.id)?.reach;
                if (place.max_minutes && saved) return [[place.id, saved]];
                return [];
            }),
        ),
    );

    // A place saved before travel-time areas existed gets its area worked out once, when the search is opened.
    onMount(() => {
        const outdated = (place: Destination) => !place.reach || !place.reach_basis?.startsWith("v2|");
        if (search.draft.destinations.some((place) => place.max_minutes && place.point && outdated(place))) save();
    });

    // Where you want to be (green) and where to avoid (red). A station or street found on the green side is a
    // place to be near; a neighbourhood or town is an area to search inside. Everything on the red side is avoided.
    let side = $state<"want" | "avoid">("want");
    let newPlace = $state("");
    let finding = $state<"good" | "bad" | null>(null);

    const BY = { walk: "on foot", transit: "by public transport", cycle: "by bike" };
    const describePlace = (place: Destination) =>
        place.max_minutes
            ? `${place.max_minutes} min ${BY[place.mode]}`
            : place.max_km
              ? `${place.max_km} km`
              : "nearby";

    async function add(found: Suggestion, good: boolean) {
        newPlace = "";
        if (good && found.kind === "place") return addPlace(found);
        finding = good ? "good" : "bad";
        try {
            const area = await api.findArea(found.detail ? `${found.label}, ${found.detail}` : found.label);
            const point = area.point ?? found.point;
            draft.zones.unshift({ id: newId(), label: found.label, geometry: area.geometry, avoid: !good, point });
            touched();
        } catch (error) {
            toast(errorMessage(error), "bad");
        } finally {
            finding = null;
        }
    }

    function toggleDrawing(avoid: boolean) {
        drawing = drawing?.avoid === avoid ? null : { avoid, shape: "polygon" };
    }

    function addPlace(found: Suggestion) {
        const id = newId();
        draft.destinations.unshift({
            id,
            label: found.label,
            query: found.detail ? `${found.label}, ${found.detail}` : found.label,
            point: found.point,
            max_km: null,
            max_minutes: 30,
            mode: "transit",
            tolerance_pct: 10,
        });
        touched();
        openEditor(id, true); // choose the travel time straight away
    }

    function addArea(geometry: GeoJSON.Geometry, avoid: boolean) {
        drawing = null;
        const count = draft.zones.filter((zone) => zone.avoid === avoid).length + 1;
        draft.zones.push({ id: newId(), label: `${avoid ? "Avoid" : "Area"} ${count}`, geometry, avoid });
        touched();
    }

    function removeChip(id: string) {
        edit = null;
        draft.destinations = draft.destinations.filter((d) => d.id !== id);
        draft.zones = draft.zones.filter((z) => z.id !== id);
        touched();
    }

    function removePlace(index: number) {
        draft.destinations.splice(index, 1);
        touched();
    }

    function removeZone(index: number) {
        draft.zones.splice(index, 1);
        touched();
    }

    // Editing a chip: choices are kept aside until "Apply", so nothing is searched with a half-chosen value.
    type How = "area" | "minutes" | "km";
    type Edit = { id: string; how: How; minutes: number; km: number; mode: Destination["mode"] };
    let edit = $state<Edit | null>(null);
    const MINUTES = [5, 10, 15, 20, 25, 30, 40, 45, 60];

    function openEditor(id: string, open: boolean) {
        if (!open) {
            if (edit?.id === id) edit = null;
            return;
        }
        const place = draft.destinations.find((d) => d.id === id);
        const zone = draft.zones.find((z) => z.id === id);
        edit = {
            id,
            how: place ? (place.max_km ? "km" : "minutes") : zone?.radius_km ? "km" : "area",
            minutes: place?.max_minutes ?? 20,
            km: place?.max_km ?? zone?.radius_km ?? (zone?.avoid ? 0.5 : 1),
            mode: place?.mode ?? "walk",
        };
    }

    let applying = $state(false);

    async function applyEdit() {
        if (!edit || applying) return;
        const { id, how, minutes, km, mode } = edit;
        applying = true;
        const place = draft.destinations.find((d) => d.id === id);
        const zone = draft.zones.find((z) => z.id === id);
        try {
            if (place && how === "area") {
                finding = "good";
                const area = await api.findArea(place.query);
                draft.destinations = draft.destinations.filter((d) => d.id !== id);
                draft.zones.unshift({
                    id: newId(),
                    label: place.label,
                    geometry: area.geometry,
                    avoid: false,
                    point: place.point,
                });
            } else if (place) {
                place.max_minutes = how === "minutes" ? minutes : null;
                place.max_km = how === "km" ? km : null;
                place.mode = mode;
            } else if (zone && !zone.avoid && how !== "area") {
                draft.zones = draft.zones.filter((z) => z.id !== id);
                draft.destinations.unshift({
                    id: newId(),
                    label: zone.label,
                    query: zone.label,
                    point: zone.point ?? centroid(zone.geometry!),
                    max_minutes: how === "minutes" ? minutes : null,
                    max_km: how === "km" ? km : null,
                    mode,
                    tolerance_pct: 10,
                });
            } else if (zone && zone.avoid && how === "km") {
                zone.point = zone.point ?? centroid(zone.geometry!);
                zone.radius_km = km;
                zone.geometry = circle(zone.point, km);
            } else if (zone && zone.avoid && how === "area" && zone.radius_km) {
                finding = "bad";
                zone.geometry = (await api.findArea(zone.label)).geometry;
                zone.radius_km = null;
            }
            edits += 1;
            await save(); // the editor stays open, with a spinner, until the new area is worked out
        } catch (error) {
            toast(errorMessage(error), "bad");
        } finally {
            finding = null;
            applying = false;
            edit = null;
        }
    }

    function addWish(avoid: boolean) {
        const key = avoid ? "avoid" : "want";
        const text = newWish[key].trim();
        newWish[key] = "";
        if (!text || draft.wishes.some((wish) => wish.text.toLowerCase() === text.toLowerCase())) return;
        // New ones go first, so they are seen straight away.
        draft.wishes.unshift({ id: "", text, kind: avoid ? "avoid" : "nice", weight: 3, look_in: ["text", "photos"] });
        touched();
    }

    const numberOrNull = (value: string) => (value === "" ? null : Number(value));
</script>

{#snippet needed(question: Question | undefined)}
    {#if question?.blocking}<span class="pill alert">Needed</span>{/if}
{/snippet}

<div class="wishlist">
    <div class="where-card">
        <div class="where-map">
            <MapView
                homes={[]}
                destinations={draft.destinations}
                zones={draft.zones}
                {reach}
                {drawing}
                onSelect={() => {}}
                onDrawn={addArea}
            />
            <div class="map-overlay">
                <div class="map-bar">
                    <div class="segmented" role="group" aria-label="Add to">
                        <button aria-pressed={side === "want"} onclick={() => (side = "want")}>
                            <span class="dot good"></span> Want
                        </button>
                        <button aria-pressed={side === "avoid"} onclick={() => (side = "avoid")}>
                            <span class="dot bad"></span> Avoid
                        </button>
                    </div>
                    <PlacePicker
                        bind:value={newPlace}
                        placeholder={side === "want" ? "A place or an area you want…" : "An area to avoid…"}
                        onPick={(found) => add(found, side === "want")}
                    />
                    <button
                        class="btn compact"
                        aria-pressed={!!drawing}
                        onclick={() => toggleDrawing(side === "avoid")}
                    >
                        {drawing ? "Cancel" : "Draw"}
                    </button>
                    {#if finding}<span class="spinner"></span>{/if}
                    {@render needed(missing("destinations", "zones"))}
                </div>

                {#if draft.destinations.length || draft.zones.length}
                    <div class="map-chips">
                        {#each [...draft.destinations.map( (place) => ({ id: place.id, label: place.label || place.query, avoid: false, sub: describePlace(place) }) ), ...draft.zones.map( (zone) => ({ id: zone.id, label: zone.label, avoid: zone.avoid, sub: zone.radius_km ? `${zone.radius_km} km around` : "whole area" }) )] as chip (chip.id)}
                            <Popover.Root
                                open={edit?.id === chip.id}
                                onOpenChange={(open) => openEditor(chip.id, open)}
                            >
                                <Popover.Trigger class="map-chip">
                                    <span class="dot {chip.avoid ? 'bad' : 'good'}"></span>
                                    {chip.label} <span class="muted">· {chip.sub}</span>
                                    <span class="chip-pencil" aria-hidden="true">✎</span>
                                </Popover.Trigger>
                                <Popover.Portal>
                                    <Popover.Content class="popover chip-editor" sideOffset={6} align="start">
                                        {#if edit}
                                            <div class="editor-head">
                                                <h3 class="card-title editor-title">
                                                    {chip.avoid ? "Avoid" : "Want"}: {chip.label}
                                                </h3>
                                                <button
                                                    class="editor-remove"
                                                    aria-label={`Remove ${chip.label}`}
                                                    title="Remove"
                                                    onclick={() => removeChip(chip.id)}
                                                >
                                                    <svg viewBox="0 0 24 24" aria-hidden="true">
                                                        <path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3" />
                                                    </svg>
                                                </button>
                                            </div>
                                            <div class="tabs-mini" role="tablist" aria-label="How">
                                                {#each chip.avoid ? [["area", "Whole area"], ["km", "Distance around it"]] : [["minutes", "Travel time"], ["km", "Distance"], ["area", "Whole area"]] as [how, label]}
                                                    <button
                                                        role="tab"
                                                        aria-selected={edit.how === how}
                                                        onclick={() => edit && (edit.how = how as How)}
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
                                                        <option value="walk">on foot</option>
                                                        <option value="transit">public transport</option>
                                                        <option value="cycle">bike</option>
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
                                                        km
                                                    </span>
                                                </div>
                                            {:else}
                                                <p class="small muted">Anywhere inside {chip.label}</p>
                                            {/if}
                                            <div class="editor-actions">
                                                <div class="row">
                                                    <button class="btn compact" onclick={() => (edit = null)}>
                                                        Cancel
                                                    </button>
                                                    <button
                                                        class="btn compact primary"
                                                        onclick={applyEdit}
                                                        disabled={applying}
                                                    >
                                                        {#if applying}<span class="spinner"></span> Working out…{:else}Apply{/if}
                                                    </button>
                                                </div>
                                            </div>
                                        {/if}
                                    </Popover.Content>
                                </Popover.Portal>
                            </Popover.Root>
                        {/each}
                    </div>
                {/if}
            </div>
        </div>
    </div>

    <div class="criteria">
        {#if saving}<span class="saving small muted"><span class="spinner"></span> Saving</span>{/if}
        <div class="criteria-cards">
            <div class="criteria-col">
                <section class="card {tone(flag('budget'))}" title={flag("budget")?.text}>
                    <h3 class="card-title">Budget a month {@render needed(flag("budget"))}</h3>
                    <div class="card-body">
                        <div class="pair">
                            <label class="field">
                                <span>Up to</span>
                                <span class="money">
                                    £<input
                                        type="number"
                                        min="0"
                                        step="50"
                                        value={draft.budget.max ?? ""}
                                        oninput={(e) => {
                                            draft.budget.max = numberOrNull(e.currentTarget.value);
                                            touched();
                                        }}
                                    />
                                </span>
                            </label>
                            <label class="field">
                                <span>From</span>
                                <span class="money">
                                    £<input
                                        type="number"
                                        min="0"
                                        step="50"
                                        value={draft.budget.min ?? ""}
                                        oninput={(e) => {
                                            draft.budget.min = numberOrNull(e.currentTarget.value);
                                            touched();
                                        }}
                                    />
                                </span>
                            </label>
                        </div>
                    </div>
                </section>
                <section class="card home-card">
                    <h3 class="card-title">The home</h3>
                    <div class="card-body">
                        <div class="field {tone(flag('bedrooms'))}" title={flag("bedrooms")?.text}>
                            <span>Bedrooms</span>
                            <span class="range">
                                <input
                                    type="number"
                                    min="0"
                                    aria-label="At least"
                                    placeholder="Any"
                                    value={draft.bedrooms.min ?? ""}
                                    oninput={(e) => {
                                        draft.bedrooms.min = numberOrNull(e.currentTarget.value);
                                        touched();
                                    }}
                                />
                                to
                                <input
                                    type="number"
                                    min="0"
                                    aria-label="At most"
                                    placeholder="Any"
                                    value={draft.bedrooms.max ?? ""}
                                    oninput={(e) => {
                                        draft.bedrooms.max = numberOrNull(e.currentTarget.value);
                                        touched();
                                    }}
                                />
                            </span>
                        </div>
                        <div class="chips {tone(flag('kinds', 'rooms'))}" title={flag("kinds", "rooms")?.text}>
                            {#each ["flat", "house", "studio"] as kind}
                                <button
                                    type="button"
                                    class="chip"
                                    aria-pressed={draft.kinds.includes(kind as any)}
                                    onclick={() => {
                                        draft.kinds = draft.kinds.includes(kind as any)
                                            ? draft.kinds.filter((k) => k !== kind)
                                            : [...draft.kinds, kind as any];
                                        touched();
                                    }}
                                >
                                    {kind}
                                </button>
                            {/each}
                            <button
                                type="button"
                                class="chip"
                                aria-pressed={draft.rooms}
                                onclick={() => {
                                    draft.rooms = !draft.rooms;
                                    touched();
                                }}
                            >
                                a room in a shared home
                            </button>
                        </div>
                        <div class="row wrap">
                            <label class="inline {tone(flag('furnishing'))}" title={flag("furnishing")?.text}>
                                Furnishing
                                <select bind:value={draft.furnishing} onchange={touched}>
                                    <option value="any">Any</option>
                                    <option value="furnished">Furnished</option>
                                    <option value="unfurnished">Unfurnished</option>
                                </select>
                            </label>
                            <label class="inline {tone(flag('move_in_by'))}" title={flag("move_in_by")?.text}>
                                Move in by <input type="date" bind:value={draft.move_in_by} onchange={touched} />
                            </label>
                        </div>
                    </div>
                </section>
                {#each [{ avoid: false, title: "What would make it right" }, { avoid: true, title: "What to avoid" }] as part}
                    <section
                        class="card {part.avoid ? '' : tone(flag('wishes'))}"
                        title={part.avoid ? undefined : flag("wishes")?.text}
                    >
                        <h3 class="card-title">{part.title}</h3>
                        <div class="card-body">
                            <input
                                bind:value={newWish[part.avoid ? "avoid" : "want"]}
                                placeholder={part.avoid
                                    ? "e.g. ground floor, busy road"
                                    : "e.g. a balcony, lots of light"}
                                onkeydown={(e) => e.key === "Enter" && addWish(part.avoid)}
                                aria-label={part.avoid ? "Add something to avoid" : "Add a wish"}
                            />
                            <div class="wish-list">
                                {#each draft.wishes as wish, index (wish.id || index)}
                                    {#if (wish.kind === "avoid") === part.avoid}
                                        <div class="wish-row">
                                            <input
                                                bind:value={wish.text}
                                                oninput={touched}
                                                aria-label={part.avoid ? "To avoid" : "Wish"}
                                            />
                                            {#if !part.avoid}
                                                <button
                                                    class="chip"
                                                    aria-pressed={wish.kind === "must"}
                                                    title="A must-have rules out homes without it"
                                                    onclick={() => {
                                                        wish.kind = wish.kind === "must" ? "nice" : "must";
                                                        touched();
                                                    }}
                                                >
                                                    Must
                                                </button>
                                            {/if}
                                            <button
                                                class="icon"
                                                aria-label="Remove"
                                                onclick={() => {
                                                    draft.wishes.splice(index, 1);
                                                    touched();
                                                }}
                                            >
                                                ×
                                            </button>
                                        </div>
                                    {/if}
                                {/each}
                            </div>
                        </div>
                    </section>
                {/each}
            </div>
        </div>
    </div>
</div>
