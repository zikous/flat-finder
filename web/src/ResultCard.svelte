<script lang="ts">
    import { money, PORTALS, VERDICTS, type Card } from "./api";

    let {
        card,
        selected = false,
        onOpen,
        onFeedback,
    }: {
        card: Card;
        selected?: boolean;
        onOpen: () => void;
        onFeedback: (state: "saved" | "dismissed" | "none") => void;
    } = $props();

    let index = $state(0);
    let failed = $state(false);
    const step = (by: number, event: Event) => {
        event.stopPropagation();
        index = (index + by + card.photos.length) % card.photos.length;
        failed = false;
    };
</script>

<article class="result-card {card.verdict}" class:selected class:removed={card.removed}>
    <!-- The photo opens the home too; the arrows only change the photo. -->
    <div class="photo" role="button" tabindex="-1" onclick={onOpen} onkeydown={(e) => e.key === "Enter" && onOpen()}>
        {#if card.photos.length && !failed}
            <img src={card.photos[index]} alt="" loading="lazy" onerror={() => (failed = true)} />
        {:else}
            <div class="no-photo small muted">No photo</div>
        {/if}
        {#if card.photos.length > 1}
            <button class="photo-nav prev" aria-label="Previous photo" onclick={(e) => step(-1, e)}>‹</button>
            <button class="photo-nav next" aria-label="Next photo" onclick={(e) => step(1, e)}>›</button>
            <span class="photo-count small">{index + 1}/{card.photos.length}</span>
        {/if}
    </div>

    <button class="body" onclick={onOpen}>
        <span class="row between">
            <span class="badge {card.verdict}">
                {VERDICTS[card.verdict]} · {Math.round(card.score)}
            </span>
            <span class="price num">{money(card.rent_pcm)}<span class="small muted"> /month</span></span>
        </span>
        <span class="title">{card.title || card.address}</span>
        <span class="small muted">
            {card.address}{card.bedrooms != null ? ` · ${card.bedrooms} bed` : ""} · {PORTALS[card.portal] ??
                card.portal}
        </span>
        <span class="headline small">{card.headline}</span>
        {#each card.travel as line}<span class="small">{line}</span>{/each}
        {#if card.price_drop}<span class="pill match small">Price down {money(card.price_drop)}</span>{/if}
        {#if !card.complete}<span class="pill small">Not fully checked</span>{/if}
        {#if card.removed}<span class="pill alert small">No longer listed</span>{/if}
    </button>

    <div class="actions">
        <button
            class="chip"
            aria-pressed={card.state === "saved"}
            onclick={() => onFeedback(card.state === "saved" ? "none" : "saved")}
        >
            {card.state === "saved" ? "Saved" : "Save"}
        </button>
        <button class="chip" onclick={() => onFeedback("dismissed")}>Not for me</button>
        <a class="chip" href={card.url} target="_blank" rel="noopener noreferrer">
            On {PORTALS[card.portal] ?? "portal"}
        </a>
    </div>
</article>
