<script lang="ts">
    import { onMount } from "svelte";
    import { api, errorMessage, money, PORTALS, type Judgement, type ListingDetail } from "./api";
    import { on } from "./live";

    let {
        searchId,
        listingKey,
        onClose,
        onFeedback,
        toast,
    }: {
        searchId: number;
        listingKey: string;
        onClose: () => void;
        onFeedback: (key: string, state: "saved" | "dismissed" | "none") => Promise<void>;
        toast: (text: string, kind?: "info" | "good" | "bad") => void;
    } = $props();

    let active = true;
    let detail = $state<ListingDetail | null>(null);
    let photo = $state(0);
    let note = $state("");
    let checking = $state(false);

    async function load() {
        try {
            const next = await api.listing(searchId, listingKey);
            if (!active) return;
            if (!detail || note === detail.feedback.note) note = next.feedback.note;
            detail = next;
        } catch (error) {
            if (active) {
                toast(errorMessage(error), "bad");
                onClose();
            }
        }
    }

    onMount(() => {
        load();
        const stop = on("hunt.listing", (event) => {
            if (event.search_id === searchId && event.card.key === listingKey) load();
        });
        return () => {
            active = false;
            stop();
        };
    });

    let photos = $derived(detail?.listing.photos ?? []);
    let notes = $derived(new Map((detail?.appraisal.photo_notes ?? []).map((n) => [n.photo, n.note])));
    let groups = $derived.by(() => {
        const all = detail?.appraisal.judgements ?? [];
        return [
            { title: "Your wishes", items: all.filter((j) => j.group === "wishes") },
            { title: "Where it is", items: all.filter((j) => j.group === "location") },
            {
                title: "Money and basics",
                items: all.filter((j) => ["price", "filters", "freshness", "size"].includes(j.group)),
            },
        ].filter((group) => group.items.length);
    });

    const ICON = { pass: "✓", stretch: "≈", fail: "✕", unknown: "?" };
    const PART = {
        price: "Price",
        location: "Location",
        wishes: "Wishes",
        freshness: "Freshness",
        size: "Size",
    } as Record<string, string>;

    function keys(event: KeyboardEvent) {
        if (!(event.target instanceof Element) || !event.target.closest(".gallery") || !photos.length) return;
        if (event.key === "ArrowRight") photo = (photo + 1) % photos.length;
        if (event.key === "ArrowLeft") photo = (photo - 1 + photos.length) % photos.length;
    }

    async function checkNow() {
        checking = true;
        try {
            await api.checkNow(searchId, listingKey);
            toast("Checking this listing now: the page updates when it's done");
        } catch (error) {
            toast(errorMessage(error), "bad");
        } finally {
            checking = false;
        }
    }

    async function saveNote() {
        await api.feedback(searchId, listingKey, { note });
        toast("Note saved: it helps the assistant learn what you like");
    }

    const showPhoto = (judgement: Judgement) => judgement.photo && (photo = judgement.photo - 1);
</script>

<svelte:window onkeydown={keys} />

<section class="sheet" aria-label="Listing details">
    <div class="drawer-head stack">
        <button class="btn compact" onclick={onClose}>← Back to listings</button>
        <h2>{detail ? detail.listing.title || detail.listing.address : "Listing"}</h2>
    </div>
    {#if !detail}
        <p class="muted">Loading…</p>
    {:else}
        {@const listing = detail.listing}
        {@const appraisal = detail.appraisal}
        <div class="sheet-body">
            <div class="gallery">
                {#if photos.length}
                    <div class="hero">
                        <img src={photos[photo].url} alt={`Photo ${photo + 1}`} />
                        {#if photos.length > 1}
                            <button
                                class="photo-nav prev"
                                aria-label="Previous photo"
                                onclick={() => (photo = (photo - 1 + photos.length) % photos.length)}
                            >
                                ‹
                            </button>
                            <button
                                class="photo-nav next"
                                aria-label="Next photo"
                                onclick={() => (photo = (photo + 1) % photos.length)}
                            >
                                ›
                            </button>
                        {/if}
                        <span class="photo-count small">
                            {photos[photo].kind === "floorplan" ? "Floorplan" : "Photo"}
                            {photo + 1} of {photos.length}
                        </span>
                    </div>
                    {#if notes.get(photo + 1)}<p class="photo-note small">
                            Assistant: {notes.get(photo + 1)}
                        </p>{/if}
                    <div class="thumbs">
                        {#each photos as item, i}
                            <button
                                class="thumb"
                                class:current={i === photo}
                                class:noted={notes.has(i + 1)}
                                onclick={() => (photo = i)}
                                aria-label={`Show photo ${i + 1}`}
                            >
                                <img src={item.url} alt="" loading="lazy" />
                            </button>
                        {/each}
                    </div>
                {:else}
                    <p class="muted">No photos.</p>
                {/if}
            </div>

            <div class="sheet-info">
                <div class="facts row wrap">
                    <span class="badge {appraisal.verdict}">
                        {appraisal.verdict} · {Math.round(appraisal.score)}/100
                    </span>
                    <strong class="num">{money(listing.rent_pcm)} a month</strong>
                    {#if listing.bedrooms != null}<span>{listing.bedrooms} bed</span>{/if}
                    {#if listing.bathrooms}<span>{listing.bathrooms} bath</span>{/if}
                    {#if listing.size_sqft}<span>{listing.size_sqft.toLocaleString("en-GB")} sq ft</span>{/if}
                    {#if listing.furnishing}<span>{listing.furnishing}</span>{/if}
                    {#if listing.available}<span>Available {listing.available}</span>{/if}
                    <span class="muted">
                        {listing.address}{listing.place.district ? ` · ${listing.place.district}` : ""}
                    </span>
                </div>

                <p class="headline">{appraisal.headline}</p>
                {#if appraisal.caveats.length}
                    <ul class="caveats small">
                        {#each appraisal.caveats as caveat}<li>{caveat}</li>{/each}
                    </ul>
                {/if}
                {#if !appraisal.complete && appraisal.verdict !== "reject"}
                    <button class="btn" onclick={checkNow} disabled={checking}>Check this one fully now</button>
                {/if}

                <div class="parts">
                    {#each appraisal.parts as part}
                        <div
                            class="part"
                            title={`counts for ${Math.round(part.weight)}%, ${Math.round(part.confidence * 100)}% sure`}
                        >
                            <span class="small">{PART[part.group] ?? part.group}</span>
                            <div class="bar"><div style="width: {part.value}%"></div></div>
                            <span class="small num">{Math.round(part.value)}</span>
                        </div>
                    {/each}
                </div>

                {#each groups as group}
                    <h3>{group.title}</h3>
                    <ul class="judgements">
                        {#each group.items as judgement (judgement.criterion)}
                            <li class={judgement.outcome}>
                                <span class="mark" aria-label={judgement.outcome}>
                                    {ICON[judgement.outcome]}
                                </span>
                                <div>
                                    <strong>{judgement.label}</strong>
                                    <span class="small"> {judgement.reason}</span>
                                    {#if judgement.evidence}
                                        <p class="small evidence">
                                            {#if judgement.photo}
                                                <button class="btn compact" onclick={() => showPhoto(judgement)}>
                                                    {judgement.evidence}
                                                </button>
                                            {:else}“{judgement.evidence}”{/if}
                                            {#if judgement.confidence < 0.7 && judgement.confidence > 0}<span
                                                    class="muted"
                                                >
                                                    (not sure)
                                                </span>{/if}
                                        </p>
                                    {/if}
                                </div>
                            </li>
                        {/each}
                    </ul>
                {/each}

                {#if appraisal.risks.length}
                    <h3>Worth checking</h3>
                    <ul class="small">
                        {#each appraisal.risks as risk}<li>{risk}</li>{/each}
                    </ul>
                {/if}

                <h3>Your note</h3>
                <textarea
                    rows="2"
                    bind:value={note}
                    placeholder="What you think of it. It helps the assistant learn your taste."></textarea>
                <div class="row wrap">
                    <button class="btn" onclick={saveNote}>Save note</button>
                    <button
                        class="btn"
                        onclick={async () => {
                            if (!detail) return;
                            const state = detail.feedback.state === "saved" ? "none" : "saved";
                            await onFeedback(listingKey, state);
                            detail.feedback.state = state;
                        }}
                    >
                        {detail.feedback.state === "saved" ? "Saved" : "Save"}
                    </button>
                    <button class="btn quiet" onclick={() => onFeedback(listingKey, "dismissed")}> Not for me </button>
                    <a class="btn quiet" href={listing.url} target="_blank" rel="noopener noreferrer">
                        Open on {PORTALS[listing.portal] ?? "the portal"}
                    </a>
                </div>

                <details>
                    <summary>Description</summary>
                    <p class="description">{listing.description || "No description."}</p>
                    {#if listing.features.length}<ul class="small">
                            {#each listing.features as feature}<li>{feature}</li>{/each}
                        </ul>{/if}
                </details>
                {#if detail.price_history.length > 1}
                    <details>
                        <summary>Price history</summary>
                        <ul class="small">
                            {#each detail.price_history as entry}<li>
                                    {new Date(entry.seen_at).toLocaleDateString("en-GB")}: {money(entry.rent)}
                                </li>{/each}
                        </ul>
                    </details>
                {/if}
            </div>
        </div>
    {/if}
</section>
