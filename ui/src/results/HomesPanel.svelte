<script lang="ts">
    // The homes found, beside the map: which verdicts to show (any mix), saved only, a sort, the cards, and one
    // home opened in place.
    import { api } from "../connection/api";
    import type { Card, NearMiss, Verdict } from "../connection/types";
    import NearMisses from "./NearMisses.svelte";
    import ListingDrawer from "./ListingDrawer.svelte";
    import ResultCard from "./ResultCard.svelte";

    let {
        searchId,
        cards,
        counts,
        verdicts = $bindable(),
        savedOnly = $bindable(),
        sort = $bindable(),
        open,
        hunting,
        blocked,
        onOpen,
        onClose,
        onFeedback,
        onRaise,
        toast,
    }: {
        searchId: number;
        cards: Card[];
        counts: Record<Verdict, number>;
        verdicts: Verdict[];
        savedOnly: boolean;
        sort: "score" | "price" | "newest";
        open: string | null;
        hunting: boolean;
        blocked: string[];
        onOpen: (key: string) => void;
        onClose: () => void;
        onFeedback: (key: string, state: "saved" | "dismissed" | "none") => Promise<void>;
        onRaise: (miss: NearMiss, by: number) => void;
        toast: (text: string, kind?: "info" | "good" | "bad") => void;
    } = $props();

    // Coming back from a home, the list is where it was: same scroll position, the home just looked at in view.
    let list = $state<HTMLElement>();
    let scrolled = 0;
    let lastOpened: string | null = null;
    $effect.pre(() => {
        if (open) {
            lastOpened = open;
            scrolled = list?.scrollTop ?? scrolled; // the list is still on the page here, just before it goes
        }
    });
    $effect(() => {
        if (open || !list) return;
        list.scrollTop = scrolled;
        const card = lastOpened
            ? [...list.children].find((el) => (el as HTMLElement).dataset.key === lastOpened)
            : null;
        (card as HTMLElement | undefined)?.scrollIntoView({ block: "nearest" });
    });

    // What a small raise of one limit would let through, once a hunt has finished.
    let misses = $state<NearMiss[]>([]);
    $effect(() => {
        counts.reject;
        if (hunting) return;
        api.nearMisses(searchId)
            .then((found) => (misses = found))
            .catch(() => (misses = []));
    });

    const FILTERS: [Verdict, string][] = [
        ["match", "Matches"],
        ["maybe", "Maybe"],
        ["reject", "Refused"],
    ];

    // At least one stays on: switching off the last one would only ever show an empty list.
    function toggle(verdict: Verdict) {
        const on = verdicts.includes(verdict);
        if (on && verdicts.length === 1) return;
        verdicts = on ? verdicts.filter((v) => v !== verdict) : [...verdicts, verdict];
        onClose();
    }
</script>

{#if open}
    {#key open}
        <ListingDrawer {searchId} listingKey={open} {onClose} {onFeedback} {toast} />
    {/key}
{:else}
    <div class="homes">
        <div class="homes-head">
            <div class="filters" role="group" aria-label="Show">
                {#each FILTERS as [value, label]}
                    <button
                        class="filter {value}"
                        aria-pressed={verdicts.includes(value)}
                        onclick={() => toggle(value)}
                    >
                        <span class="check" aria-hidden="true"></span>
                        {label}
                        <span class="count num">{counts[value]}</span>
                    </button>
                {/each}
            </div>
            {#if verdicts.includes("reject") && misses.length}
                <NearMisses {misses} {onRaise} />
            {/if}
            <div class="homes-sub">
                <span class="muted small">{cards.length} home{cards.length === 1 ? "" : "s"}</span>
                <span class="spacer"></span>
                <button
                    class="btn ghost compact saved-toggle"
                    aria-pressed={savedOnly}
                    onclick={() => (savedOnly = !savedOnly)}
                >
                    <svg viewBox="0 0 24 24" aria-hidden="true">
                        <path fill={savedOnly ? "currentColor" : "none"} d="M6 4h12v17l-6-4-6 4z" />
                    </svg>
                    Saved
                </button>
                <label class="sort small">
                    <span class="muted">Sort</span>
                    <select bind:value={sort}>
                        <option value="score">Best first</option>
                        <option value="price">Cheapest first</option>
                        <option value="newest">Newest first</option>
                    </select>
                </label>
            </div>
        </div>
        <div class="homes-list" bind:this={list}>
            {#each blocked as problem}<p class="blocked-note small">{problem}</p>{/each}
            {#if cards.length === 0}
                {#if hunting}
                    <p class="empty">Homes show up here as soon as they have been checked.</p>
                {:else if savedOnly}
                    <p class="empty">Nothing saved among these yet.</p>
                {:else if counts.reject > 0 && !counts.match && !counts.maybe}
                    <div class="empty">
                        <p>No matches. {counts.reject} homes were refused.</p>
                        <button class="btn" onclick={() => (verdicts = ["reject"])}>See why they were refused</button>
                    </div>
                {:else}
                    <p class="empty">Nothing here yet.</p>
                {/if}
            {/if}
            {#each cards as card (card.key)}
                <ResultCard
                    {card}
                    onOpen={() => onOpen(card.key)}
                    onFeedback={(state) => onFeedback(card.key, state)}
                />
            {/each}
        </div>
    </div>
{/if}
