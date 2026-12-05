<script lang="ts">
    import type { Card } from "../connection/types";
    import { money, portalCity, portalName, VERDICTS } from "../presentation";

    import ListingActions from "./ListingActions.svelte";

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
    let broken = $state(new Set<string>()); // photos that fail to load are skipped
    let photos = $derived(card.photos.filter((url) => !broken.has(url)));
    let shown = $derived(Math.min(index, Math.max(photos.length - 1, 0)));
    const step = (by: number, event: Event) => {
        event.stopPropagation();
        index = (shown + by + photos.length) % photos.length;
    };
</script>

<article class="result-card {card.verdict}" class:selected class:removed={card.removed} data-key={card.key}>
    <!-- The photo opens the home too; the arrows only change the photo. -->
    <div class="photo" role="button" tabindex="-1" onclick={onOpen} onkeydown={(e) => e.key === "Enter" && onOpen()}>
        {#if photos.length}
            <img
                src={photos[shown]}
                alt=""
                loading="lazy"
                onerror={() => (broken = new Set([...broken, photos[shown]]))}
            />
        {:else}
            <div class="no-photo small muted">No photo</div>
        {/if}
        {#if photos.length > 1}
            <button class="photo-nav prev" aria-label="Previous photo" onclick={(e) => step(-1, e)}>‹</button>
            <button class="photo-nav next" aria-label="Next photo" onclick={(e) => step(1, e)}>›</button>
            <span class="photo-count small">{shown + 1}/{photos.length}</span>
        {/if}
    </div>

    <button class="body" onclick={onOpen}>
        <span class="row between">
            <span class="badge {card.verdict}">
                {VERDICTS[card.verdict]} · {Math.round(card.score)}
            </span>
            <span class="price num">
                {money(card.rent_pcm, portalCity(card.portal))}<span class="small muted"> /month</span>
            </span>
        </span>
        <span class="title">{card.title || card.address}</span>
        <span class="small muted">
            {card.address}{card.bedrooms != null ? ` · ${card.bedrooms} bed` : ""}
        </span>
        <span class="headline small">{card.headline}</span>
        {#each card.travel as line}<span class="small">{line}</span>{/each}
        {#if card.price_drop}<span class="pill match small">
                Price down {money(card.price_drop, portalCity(card.portal))}
            </span>{/if}
        {#if !card.complete}<span class="pill small">Not fully checked</span>{/if}
        {#if card.removed}<span class="pill alert small">No longer listed</span>{/if}
    </button>
    {#if card.also_on?.length}
        <p class="also-on small">
            <span class="muted">Also on</span>
            {#each card.also_on as other, i (other.key)}
                {i ? "·" : ""}
                <a href={other.url} target="_blank" rel="noopener noreferrer">
                    {portalName(other.portal)}{#if other.rent_pcm && other.rent_pcm !== card.rent_pcm}
                        {" "}{money(other.rent_pcm, portalCity(other.portal))}{/if}
                </a>
            {/each}
        </p>
    {/if}

    <ListingActions saved={card.state === "saved"} portal={card.portal} url={card.url} {onFeedback} />
</article>
