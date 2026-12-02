<script lang="ts">
    // The homes found, beside the map: a filter per verdict, a sort, the cards, and one home opened in place.
    import type { Card, Verdict } from "./api";
    import ListingDrawer from "./ListingDrawer.svelte";
    import ResultCard from "./ResultCard.svelte";

    type Filter = Verdict | "saved";
    let {
        searchId,
        cards,
        counts,
        show = $bindable(),
        sort = $bindable(),
        open,
        hunting,
        onOpen,
        onClose,
        onFeedback,
        toast,
    }: {
        searchId: number;
        cards: Card[];
        counts: Record<Verdict, number>;
        show: Filter;
        sort: "score" | "price" | "newest";
        open: string | null;
        hunting: boolean;
        onOpen: (key: string) => void;
        onClose: () => void;
        onFeedback: (key: string, state: "saved" | "dismissed" | "none") => Promise<void>;
        toast: (text: string, kind?: "info" | "good" | "bad") => void;
    } = $props();

    const FILTERS: [Filter, string][] = [
        ["match", "Matches"],
        ["maybe", "Maybe"],
        ["reject", "Refused"],
        ["saved", "Saved"],
    ];
</script>

{#if open}
    {#key open}
        <ListingDrawer {searchId} listingKey={open} {onClose} {onFeedback} {toast} />
    {/key}
{:else}
    <div class="homes">
        <div class="homes-head">
            <div class="tabs" role="tablist" aria-label="Show">
                {#each FILTERS as [value, label]}
                    <button
                        role="tab"
                        class="tab {value}"
                        aria-selected={show === value}
                        onclick={() => {
                            show = value;
                            onClose();
                        }}
                    >
                        {label}
                        {#if value !== "saved"}<span class="count num">{counts[value]}</span>{/if}
                    </button>
                {/each}
            </div>
            <div class="homes-sub">
                <span class="muted small">{cards.length} home{cards.length === 1 ? "" : "s"}</span>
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
        <div class="homes-list">
            {#if cards.length === 0}
                {#if hunting}
                    {#each [1, 2, 3] as _}<div class="skeleton-card"></div>{/each}
                {:else}
                    <p class="empty">{show === "saved" ? "Nothing saved yet." : "Nothing here yet."}</p>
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
