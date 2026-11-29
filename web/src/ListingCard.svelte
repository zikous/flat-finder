<script module lang="ts">
    // Small display helpers shared by the card and the detail panel.
    export function money(value: number | null | undefined): string {
        return value === null || value === undefined ? "" : `£${value.toLocaleString("en-GB")}`;
    }

    export function bedrooms(count: number | null): string {
        if (count === null) return "";
        return count === 0 ? "Studio" : `${count} bed${count === 1 ? "" : "s"}`;
    }

    export function distance(km: number | null): string {
        return km === null ? "" : `${km.toFixed(1)} km away`;
    }

    export function portalName(portal: string): string {
        return (
            { rightmove: "Rightmove", onthemarket: "OnTheMarket", zoopla: "Zoopla", spareroom: "SpareRoom" }[portal] ??
            portal
        );
    }

    export function listedAgo(iso: string | null): string {
        if (!iso) return "";
        const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000);
        if (days <= 0) return "Listed today";
        if (days === 1) return "Listed yesterday";
        return `Listed ${days} days ago`;
    }

    export const verdictLabel = { match: "Match", maybe: "Maybe", reject: "Rejected" } as const;
</script>

<script lang="ts">
    import type { ResultCard } from "./api";

    let {
        card,
        selected = false,
        onOpen,
        onFeedback,
    }: {
        card: ResultCard;
        selected?: boolean;
        onOpen: (card: ResultCard, trigger: HTMLElement) => void;
        onFeedback: (card: ResultCard, state: "saved" | "dismissed" | "none") => void;
    } = $props();

    // The card shows every photo of the listing, one at a time.
    let index = $state(0);
    let failed = $state<Record<number, boolean>>({});
    let photoCount = $derived(card.photos.length);

    function step(direction: number) {
        index = (index + direction + photoCount) % photoCount;
        new Image().src = card.photos[(index + direction + photoCount) % photoCount]; // load the next one ahead
    }
    let label = $derived(`${card.address}, ${money(card.price_pcm)} a month`);
    let isNew = $derived(!!card.added && Date.now() - new Date(card.added).getTime() < 2 * 86_400_000);
</script>

<article class="card" class:selected class:dismissed={card.state === "dismissed"} class:removed={card.removed}>
    <div class="photo-wrap">
        <a
            class="card-open"
            href="#listing"
            aria-label="Open details: {label}"
            onclick={(event) => {
                event.preventDefault();
                onOpen(card, event.currentTarget);
            }}
        >
            {#if card.photos[index] && !failed[index]}
                <img
                    class="photo"
                    src={card.photos[index]}
                    alt=""
                    loading="lazy"
                    onerror={() => (failed[index] = true)}
                />
            {:else}
                <div class="photo placeholder">No photo</div>
            {/if}
        </a>

        {#if photoCount > 1}
            <button class="photo-nav prev" aria-label="Previous photo of {label}" onclick={() => step(-1)}>‹</button>
            <button class="photo-nav next" aria-label="Next photo of {label}" onclick={() => step(1)}>›</button>
            <span class="photo-count num" aria-hidden="true">{index + 1} / {photoCount}</span>
        {/if}

        {#if card.verdict !== "match"}
            <span class="badge overlay-left {card.verdict}">{verdictLabel[card.verdict]}</span>
        {:else if isNew}
            <span class="badge overlay-left match">New</span>
        {/if}

        <div class="photo-actions">
            <button
                class="icon-btn"
                aria-pressed={card.state === "saved"}
                aria-label="{card.state === 'saved' ? 'Remove from shortlist' : 'Save to shortlist'}: {label}"
                title={card.state === "saved" ? "Saved" : "Save"}
                onclick={() => onFeedback(card, card.state === "saved" ? "none" : "saved")}
            >
                <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
                    <path
                        d="M12 20.500s-7.500-4.600-8.900-9.400C2.200 7.800 4.100 5 7 5c1.900 0 3.400 1 5 3 1.600-2 3.100-3 5-3 2.900 0 4.800 2.800 3.900 6.100-1.400 4.800-8.900 9.400-8.900 9.400z"
                        fill={card.state === "saved" ? "currentColor" : "none"}
                        stroke="currentColor"
                        stroke-width="1.8"
                        stroke-linejoin="round"
                    />
                </svg>
            </button>
            <button
                class="icon-btn"
                aria-pressed={card.state === "dismissed"}
                aria-label="{card.state === 'dismissed' ? 'Restore' : 'Dismiss'}: {label}"
                title={card.state === "dismissed" ? "Restore" : "Not interested"}
                onclick={() => onFeedback(card, card.state === "dismissed" ? "none" : "dismissed")}
            >
                <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
                    {#if card.state === "dismissed"}
                        <path
                            d="M4 12a8 8 0 1 0 3-6.200M4 4v4h4"
                            fill="none"
                            stroke="currentColor"
                            stroke-width="1.8"
                            stroke-linecap="round"
                            stroke-linejoin="round"
                        />
                    {:else}
                        <path
                            d="M6 6l12 12M18 6L6 18"
                            fill="none"
                            stroke="currentColor"
                            stroke-width="1.8"
                            stroke-linecap="round"
                        />
                    {/if}
                </svg>
            </button>
        </div>
    </div>

    <div class="card-body">
        <div class="price-line">
            <span class="rent num">{money(card.price_pcm)}</span>
            <span class="muted small">pcm</span>
            {#if card.price_drop}<span class="badge drop">Reduced</span>{/if}
        </div>
        <p class="area">{card.area || card.address}</p>
        <p class="small muted num">
            {[bedrooms(card.bedrooms), distance(card.distance_km).replace(" away", "")].filter(Boolean).join("  ·  ")}
        </p>
        <p class="reason">{card.removed ? "No longer listed" : card.headline}</p>
    </div>
</article>
