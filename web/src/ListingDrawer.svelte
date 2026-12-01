<script lang="ts">
    import { fly } from "svelte/transition";
    import { prefersReducedMotion } from "svelte/motion";
    import { onMount } from "svelte";
    import { api, errorMessage, money, PORTALS, VERDICTS, type Judgement, type ListingDetail } from "./api";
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
    let backButton: HTMLButtonElement;
    let gallery = $state<HTMLDivElement>();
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
        backButton.focus({ preventScroll: true });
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

    function showPhoto(judgement: Judgement) {
        if (!judgement.photo || judgement.photo > photos.length) return;
        photo = judgement.photo - 1;
        gallery?.scrollIntoView({ block: "nearest" });
    }
</script>

<svelte:window onkeydown={keys} />

<section
    class="sheet"
    aria-label="Listing details"
    transition:fly={{ x: 40, duration: prefersReducedMotion.current ? 0 : 160 }}
>
    <div class="drawer-head stack">
        <button bind:this={backButton} class="btn compact" onclick={onClose}>← Back to listings</button>
    </div>
    {#if !detail}
        <p class="muted">Loading…</p>
    {:else}
        {@const listing = detail.listing}
        {@const appraisal = detail.appraisal}
        <div class="sheet-body">
            <section class="listing-overview">
                <h2>{listing.title || listing.address}</h2>
                <p class="muted">{listing.address}{listing.place.district ? ` · ${listing.place.district}` : ""}</p>
                <p class="listing-rent">{money(listing.rent_pcm)} <span class="small muted">/ month</span></p>
                <dl class="home-facts">
                    {#if listing.bedrooms != null}<div>
                            <dt>Bedrooms</dt>
                            <dd>{listing.bedrooms}</dd>
                        </div>{/if}
                    {#if listing.bathrooms != null}<div>
                            <dt>Bathrooms</dt>
                            <dd>{listing.bathrooms}</dd>
                        </div>{/if}
                    {#if listing.size_sqft}<div>
                            <dt>Floor area</dt>
                            <dd>{listing.size_sqft.toLocaleString("en-GB")} sq ft</dd>
                        </div>{/if}
                    {#if listing.furnishing}<div>
                            <dt>Furnishing</dt>
                            <dd>{listing.furnishing}</dd>
                        </div>{/if}
                    {#if listing.available}<div>
                            <dt>Available</dt>
                            <dd>{listing.available}</dd>
                        </div>{/if}
                </dl>
                <div class="row wrap">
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
            </section>
            <div class="gallery" bind:this={gallery}>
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
                <section class="appraisal-summary">
                    <div class="row between wrap">
                        <h3>Search fit</h3>
                        <span class="badge {appraisal.verdict}">
                            {VERDICTS[appraisal.verdict]} · {Math.round(appraisal.score)}/100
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
                </section>
                {#if appraisal.parts.length}
                    <details>
                        <summary>Score breakdown</summary>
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
                    </details>{/if}
                {#each groups as group}
                    <section class="assessment-group">
                        <h3>{group.title}</h3>
                        <ul class="judgements">
                            {#each group.items as judgement (judgement.criterion)}
                                <li class={judgement.outcome}>
                                    <span class="mark" aria-label={judgement.outcome}>
                                        {ICON[judgement.outcome]}
                                    </span>
                                    <div>
                                        <strong>{judgement.label}</strong>
                                        <p class="small muted">{judgement.reason}</p>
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
                    </section>
                {/each}

                {#if appraisal.risks.length}
                    <section class="assessment-group">
                        <h3>Worth checking</h3>
                        <ul class="small">
                            {#each appraisal.risks as risk}<li>{risk}</li>{/each}
                        </ul>
                    </section>
                {/if}

                <section class="note-section">
                    <h3><label for="listing-note">Your note</label></h3>
                    <textarea
                        id="listing-note"
                        rows="2"
                        bind:value={note}
                        placeholder="What you think of it. It helps the assistant learn your taste."></textarea>
                    <div class="row wrap">
                        <button class="btn" onclick={saveNote}>Save note</button>
                    </div>
                </section>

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
