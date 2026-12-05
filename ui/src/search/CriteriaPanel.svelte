<script lang="ts">
    // The rest of the search, beside the map: budget, the home itself, and what would make it right or wrong.
    import type { City } from "../connection/types";
    import { CITIES } from "../presentation";
    import { newId, type Draft } from "./draft.svelte";

    let { draft }: { draft: Draft } = $props();

    let list = $derived(draft.wishlist);
    let newWish = $state({ want: "", avoid: "" }); // Enter adds it

    const KINDS = ["flat", "house", "studio"] as const;
    const numberOrNull = (value: string) => (value === "" ? null : Number(value));
    const hint = (...prefixes: string[]) => draft.suggestion(...prefixes)?.text;

    function addWish(avoid: boolean) {
        const key = avoid ? "avoid" : "want";
        const text = newWish[key].trim();
        newWish[key] = "";
        if (!text || list.wishes.some((wish) => wish.text.toLowerCase() === text.toLowerCase())) return;
        list.wishes.unshift({
            id: newId(),
            text,
            kind: avoid ? "avoid" : "nice",
            weight: 3,
            look_in: ["text", "photos"],
        });
        draft.changed();
    }

    function removeWish(id: string) {
        list.wishes = list.wishes.filter((wish) => wish.id !== id);
        draft.changed();
    }

    // Places and areas belong to one city: moving the search to another starts them afresh.
    function moveTo(city: City) {
        if (city === list.city) return;
        const places = list.destinations.length + list.zones.length;
        if (places && !confirm(`Search in ${CITIES[city].label} instead? Your places and areas will be cleared.`))
            return;
        list.city = city;
        list.destinations = [];
        list.zones = [];
        draft.changed();
    }

    function toggleKind(kind: (typeof KINDS)[number]) {
        list.kinds = list.kinds.includes(kind) ? list.kinds.filter((k) => k !== kind) : [...list.kinds, kind];
        draft.changed();
    }
</script>

{#snippet required(missing: boolean)}
    <span class="tag needed" class:shown={missing} aria-hidden={!missing}>Required</span>
{/snippet}

<div class="criteria">
    <section class="card">
        <header class="card-head"><h3>City</h3></header>
        <div class="toggles">
            {#each Object.entries(CITIES) as [name, city]}
                <button
                    type="button"
                    class="toggle"
                    aria-pressed={list.city === name}
                    onclick={() => moveTo(name as City)}
                >
                    {city.label}
                </button>
            {/each}
        </div>
    </section>

    <section class="card" class:needed={draft.needsBudget}>
        <header class="card-head">
            <h3>Budget a month</h3>
            {@render required(draft.needsBudget)}
        </header>
        <div class="pair">
            <label class="field">
                <span>Up to</span>
                <span class="affix">
                    <span>{CITIES[list.city].currency}</span>
                    <input
                        type="number"
                        min="0"
                        step="50"
                        placeholder="2,000"
                        value={list.budget.max ?? ""}
                        oninput={(e) => {
                            list.budget.max = numberOrNull(e.currentTarget.value);
                            draft.typed();
                        }}
                    />
                </span>
            </label>
            <label class="field">
                <span>From</span>
                <span class="affix">
                    <span>{CITIES[list.city].currency}</span>
                    <input
                        type="number"
                        min="0"
                        step="50"
                        placeholder="Any"
                        value={list.budget.min ?? ""}
                        oninput={(e) => {
                            list.budget.min = numberOrNull(e.currentTarget.value);
                            draft.typed();
                        }}
                    />
                </span>
            </label>
        </div>
    </section>

    <section class="card">
        <header class="card-head"><h3>The home</h3></header>
        <div class="pair">
            <div class="field" class:suggest={hint("bedrooms")} title={hint("bedrooms")}>
                <span>Bedrooms</span>
                <span class="range">
                    <input
                        type="number"
                        min="0"
                        aria-label="At least"
                        placeholder="Any"
                        value={list.bedrooms.min ?? ""}
                        oninput={(e) => {
                            list.bedrooms.min = numberOrNull(e.currentTarget.value);
                            draft.typed();
                        }}
                    />
                    <span class="muted">–</span>
                    <input
                        type="number"
                        min="0"
                        aria-label="At most"
                        placeholder="Any"
                        value={list.bedrooms.max ?? ""}
                        oninput={(e) => {
                            list.bedrooms.max = numberOrNull(e.currentTarget.value);
                            draft.typed();
                        }}
                    />
                </span>
            </div>
            <label class="field" class:suggest={hint("furnishing")} title={hint("furnishing")}>
                <span>Furnishing</span>
                <select bind:value={list.furnishing} onchange={() => draft.changed()}>
                    <option value="any">Any</option>
                    <option value="furnished">Furnished</option>
                    <option value="unfurnished">Unfurnished</option>
                </select>
            </label>
        </div>
        <div class="pair">
            <div class="field" class:suggest={hint("kinds", "rooms")} title={hint("kinds", "rooms")}>
                <span>Type</span>
                <div class="toggles">
                    {#each KINDS as kind}
                        <button
                            type="button"
                            class="toggle"
                            aria-pressed={list.kinds.includes(kind)}
                            onclick={() => toggleKind(kind)}
                        >
                            {kind}
                        </button>
                    {/each}
                    <button
                        type="button"
                        class="toggle"
                        aria-pressed={list.rooms}
                        title="Also look at rooms in shared homes"
                        onclick={() => {
                            list.rooms = !list.rooms;
                            draft.changed();
                        }}
                    >
                        room
                    </button>
                </div>
            </div>
            <label class="field" class:suggest={hint("move_in_by")} title={hint("move_in_by")}>
                <span>Move in by</span>
                <input type="date" bind:value={list.move_in_by} onchange={() => draft.changed()} />
            </label>
        </div>
    </section>

    {#each [{ avoid: false, title: "Would make it right", example: "e.g. a balcony, lots of light" }, { avoid: true, title: "Deal-breakers", example: "e.g. ground floor, busy road" }] as part}
        <section
            class="card wishes"
            class:suggest={!part.avoid && hint("wishes")}
            title={part.avoid ? undefined : hint("wishes")}
        >
            <header class="card-head">
                <h3><span class="dot {part.avoid ? 'bad' : 'good'}"></span>{part.title}</h3>
            </header>
            <input
                class="add-input"
                bind:value={newWish[part.avoid ? "avoid" : "want"]}
                placeholder={part.example}
                onkeydown={(e) => e.key === "Enter" && addWish(part.avoid)}
                aria-label={part.avoid ? "Add something to avoid" : "Add a wish"}
            />
            <ul class="wish-list">
                {#each list.wishes as wish (wish.id)}
                    {#if (wish.kind === "avoid") === part.avoid}
                        <li class="wish-row">
                            <input
                                bind:value={wish.text}
                                oninput={() => draft.typed()}
                                aria-label={part.avoid ? "To avoid" : "Wish"}
                            />
                            {#if !part.avoid}
                                <button
                                    class="toggle"
                                    aria-pressed={wish.kind === "must"}
                                    title="A must-have rules out homes without it"
                                    onclick={() => {
                                        wish.kind = wish.kind === "must" ? "nice" : "must";
                                        draft.changed();
                                    }}
                                >
                                    Must
                                </button>
                            {/if}
                            <button class="icon-btn" aria-label="Remove" onclick={() => removeWish(wish.id)}>
                                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>
                            </button>
                        </li>
                    {/if}
                {/each}
            </ul>
        </section>
    {/each}
</div>
