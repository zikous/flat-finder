<script lang="ts">
    import { api, errorMessage, type Destination, type Search, type Wishlist } from "./api";
    import MapView from "./MapView.svelte";
    import PlacePicker from "./PlacePicker.svelte";

    let {
        search,
        onChange,
        toast,
    }: {
        search: Search;
        onChange: (search: Search) => void;
        toast: (text: string, kind?: "info" | "good" | "bad") => void;
    } = $props();

    // An editable copy; it is replaced whenever the saved search changes.
    /* svelte-ignore state_referenced_locally */
    let draft = $state<Wishlist>(structuredClone($state.snapshot(search.draft))); // refreshed by the effect below
    let dirty = $state(false);
    let saving = $state(false);
    let newArea = $state("");
    let newWish = $state("");

    $effect(() => {
        draft = structuredClone($state.snapshot(search.draft));
        dirty = false;
    });

    let drawing = $state<{ avoid: boolean; shape: "polygon" } | null>(null);

    function addGeometry(geometry: GeoJSON.Geometry, avoid: boolean) {
        const number = draft.zones.filter((zone) => zone.avoid === avoid).length + 1;
        draft.zones.push({ id: newId(), label: `${avoid ? "Avoid" : "Area"} ${number}`, geometry, avoid });
        drawing = null;
        touched();
    }

    const touched = () => (dirty = true);
    const newId = () => Math.random().toString(36).slice(2, 10);

    async function save() {
        saving = true;
        try {
            onChange(await api.saveWishlist(search.id, $state.snapshot(draft) as Wishlist));
            dirty = false;
        } catch (error) {
            toast(errorMessage(error), "bad");
        } finally {
            saving = false;
        }
    }

    function addPlace() {
        draft.destinations.push({
            id: newId(),
            label: "",
            query: "",
            point: null,
            max_km: null,
            max_minutes: 30,
            mode: "transit",
            tolerance_pct: 10,
        });
        touched();
    }

    function setLimit(place: Destination, kind: "minutes" | "km" | "none") {
        place.max_minutes = kind === "minutes" ? (place.max_minutes ?? 30) : null;
        place.max_km = kind === "km" ? (place.max_km ?? 3) : null;
        touched();
    }

    const limitKind = (place: Destination) => (place.max_minutes ? "minutes" : place.max_km ? "km" : "none");

    function addArea(avoid: boolean) {
        if (!newArea.trim()) return;
        draft.zones.push({ id: newId(), label: newArea.trim(), geometry: null, avoid });
        newArea = "";
        touched();
    }

    function addWish() {
        if (!newWish.trim()) return;
        draft.wishes.push({ id: "", text: newWish.trim(), kind: "nice", weight: 3, look_in: ["text", "photos"] });
        newWish = "";
        touched();
    }

    const numberOrNull = (value: string) => (value === "" ? null : Number(value));
</script>

<section class="panel stack wishlist">
    <div class="row between">
        <h2>Details</h2>
        <button class="btn primary" onclick={save} disabled={!dirty || saving}>
            {saving ? "Saving…" : "Save changes"}
        </button>
    </div>

    <fieldset>
        <legend>Budget a month</legend>
        <div class="row">
            <label class="inline">
                Up to £<input
                    type="number"
                    value={draft.budget.max ?? ""}
                    oninput={(e) => {
                        draft.budget.max = numberOrNull(e.currentTarget.value);
                        touched();
                    }}
                />
            </label>
            <label class="inline">
                From £<input
                    type="number"
                    value={draft.budget.min ?? ""}
                    oninput={(e) => {
                        draft.budget.min = numberOrNull(e.currentTarget.value);
                        touched();
                    }}
                />
            </label>
        </div>
    </fieldset>

    <fieldset>
        <legend>The home</legend>
        <div class="row wrap">
            <label class="inline">
                Bedrooms from <input
                    type="number"
                    min="0"
                    value={draft.bedrooms.min ?? ""}
                    oninput={(e) => {
                        draft.bedrooms.min = numberOrNull(e.currentTarget.value);
                        touched();
                    }}
                />
            </label>
            <label class="inline">
                to <input
                    type="number"
                    min="0"
                    value={draft.bedrooms.max ?? ""}
                    oninput={(e) => {
                        draft.bedrooms.max = numberOrNull(e.currentTarget.value);
                        touched();
                    }}
                />
            </label>
        </div>
        <div class="chips">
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
            <label class="inline">
                Furnishing
                <select bind:value={draft.furnishing} onchange={touched}>
                    <option value="any">Any</option>
                    <option value="furnished">Furnished</option>
                    <option value="unfurnished">Unfurnished</option>
                </select>
            </label>
            <label class="inline">
                Move in by <input type="date" bind:value={draft.move_in_by} onchange={touched} />
            </label>
        </div>
    </fieldset>

    <fieldset>
        <legend>Places that matter</legend>
        {#each draft.destinations as place, index (place.id)}
            <div class="place">
                <div class="row">
                    <input
                        class="label-input"
                        bind:value={place.label}
                        oninput={touched}
                        placeholder="Name, e.g. work"
                        aria-label="Name"
                    />
                    <button
                        class="icon"
                        aria-label="Remove place"
                        onclick={() => {
                            draft.destinations.splice(index, 1);
                            touched();
                        }}
                    >
                        ×
                    </button>
                </div>
                <PlacePicker
                    bind:value={place.query}
                    onType={() => {
                        place.point = null;
                        touched();
                    }}
                    onPick={(found) => {
                        place.point = found.point;
                        place.label ||= found.label;
                        touched();
                    }}
                />
                {#if !place.point && place.query}<p class="small warn-text">
                        Not found on the map yet: pick a suggestion.
                    </p>{/if}
                <div class="row wrap">
                    <select
                        value={limitKind(place)}
                        onchange={(e) => setLimit(place, e.currentTarget.value as any)}
                        aria-label="Limit"
                    >
                        <option value="minutes">Travel time</option>
                        <option value="km">Distance</option>
                        <option value="none">No limit</option>
                    </select>
                    {#if place.max_minutes}
                        <label class="inline">
                            within <input
                                type="number"
                                min="5"
                                max="180"
                                bind:value={place.max_minutes}
                                oninput={touched}
                            /> min
                        </label>
                        <select bind:value={place.mode} onchange={touched} aria-label="How">
                            <option value="transit">public transport</option>
                            <option value="cycle">bike</option>
                            <option value="walk">on foot</option>
                        </select>
                    {:else if place.max_km}
                        <label class="inline">
                            within <input
                                type="number"
                                min="0.5"
                                step="0.5"
                                bind:value={place.max_km}
                                oninput={touched}
                            /> km
                        </label>
                    {/if}
                </div>
            </div>
        {/each}
        <button class="btn quiet" onclick={addPlace}>Add a place</button>
    </fieldset>

    <fieldset>
        <legend>Areas</legend>
        {#each draft.zones as zone, index (zone.id)}
            <div class="row zone-row">
                <span class="pill" class:alert={zone.avoid}>{zone.avoid ? "Avoid" : "Search in"}</span>
                <input class="label-input" bind:value={zone.label} oninput={touched} aria-label="Area name" />
                {#if !zone.geometry}<span class="small warn-text">no outline yet</span>{/if}
                <button
                    class="icon"
                    aria-label="Remove area"
                    onclick={() => {
                        draft.zones.splice(index, 1);
                        touched();
                    }}
                >
                    ×
                </button>
            </div>
        {/each}
        <div class="row wrap">
            <input bind:value={newArea} placeholder="An area by name, e.g. Hackney" aria-label="Area name" />
            <button class="btn quiet" onclick={() => addArea(false)}>Search in</button>
            <button class="btn quiet" onclick={() => addArea(true)}>Avoid</button>
        </div>
        <div class="row wrap">
            <button class="btn quiet" onclick={() => (drawing = { avoid: false, shape: "polygon" })}>
                Draw an area to search
            </button>
            <button class="btn quiet" onclick={() => (drawing = { avoid: true, shape: "polygon" })}>
                Draw an area to avoid
            </button>
        </div>
        {#if drawing}
            <MapView
                homes={[]}
                destinations={draft.destinations}
                zones={draft.zones}
                {drawing}
                onSelect={() => {}}
                onDrawn={addGeometry}
            />
            <button class="btn compact" onclick={() => (drawing = null)}>Cancel drawing</button>
        {/if}
    </fieldset>

    <fieldset>
        <legend>What would make it right</legend>
        {#each draft.wishes as wish, index (wish.id || index)}
            <div class="wish">
                <input class="label-input" bind:value={wish.text} oninput={touched} aria-label="Wish" />
                <div class="row wrap">
                    <select bind:value={wish.kind} onchange={touched} aria-label="How much">
                        <option value="must">Must have</option>
                        <option value="nice">Nice to have</option>
                        <option value="avoid">Deal-breaker</option>
                    </select>
                    <label class="inline small">
                        Matters <input type="range" min="1" max="5" bind:value={wish.weight} oninput={touched} />
                    </label>
                    <span class="small muted">
                        Checked in {wish.look_in
                            .join(" and ")
                            .replace("photos", "the photos")
                            .replace("text", "the text")}
                    </span>
                    <button
                        class="icon"
                        aria-label="Remove wish"
                        onclick={() => {
                            draft.wishes.splice(index, 1);
                            touched();
                        }}
                    >
                        ×
                    </button>
                </div>
            </div>
        {/each}
        <div class="row">
            <input
                bind:value={newWish}
                placeholder="e.g. a balcony, quiet street, modern kitchen"
                onkeydown={(e) => e.key === "Enter" && addWish()}
                aria-label="New wish"
            />
            <button class="btn quiet" onclick={addWish}>Add</button>
        </div>
    </fieldset>
</section>
