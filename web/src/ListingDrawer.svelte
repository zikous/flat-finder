<script lang="ts">
    import { fly } from "svelte/transition";
    import { prefersReducedMotion } from "svelte/motion";
    import { onMount, tick } from "svelte";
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
    let selectedPhoto = $state<number | null>(null);
    let allPhotos = $state(false);
    let galleryBack = $state<HTMLButtonElement>();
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
    let photo = $derived(selectedPhoto === null || !photos.length ? null : Math.min(selectedPhoto, photos.length - 1));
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

    function stepPhoto(by: number) {
        if (photo !== null) selectedPhoto = (photo + by + photos.length) % photos.length;
    }

    async function inspectPhoto(index: number) {
        selectedPhoto = index;
        await tick();
        galleryBack?.focus({ preventScroll: true });
        gallery?.scrollIntoView({ block: "nearest" });
    }

    async function closePhoto() {
        const previous = photo;
        if (previous !== null && previous >= 4) allPhotos = true;
        selectedPhoto = null;
        await tick();
        gallery?.querySelector<HTMLButtonElement>(`[data-photo="${previous}"]`)?.focus();
    }

    function keys(event: KeyboardEvent) {
        if (photo === null || !(event.target instanceof Node) || !gallery?.contains(event.target)) return;
        if (event.key === "ArrowRight") stepPhoto(1);
        else if (event.key === "ArrowLeft") stepPhoto(-1);
        else if (event.key === "Escape") closePhoto();
        else return;
        event.preventDefault();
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
        inspectPhoto(judgement.photo - 1);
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
                    {#if photo === null}
                        <div class="row between">
                            <h3>Photos <span class="muted small">({photos.length})</span></h3>
                            {#if photos.length > 4}
                                <button class="btn quiet" onclick={() => (allPhotos = !allPhotos)}>
                                    {allPhotos ? "Show fewer" : `Show all ${photos.length}`}
                                </button>
                            {/if}
                        </div>
                        <div class="photo-grid">
                            {#each allPhotos ? photos : photos.slice(0, 4) as item, i}
                                <button
                                    class="gallery-tile"
                                    data-photo={i}
                                    onclick={() => inspectPhoto(i)}
                                    aria-label={`View ${item.kind === "floorplan" ? "floorplan" : "photo"} ${i + 1}`}
                                >
                                    <img
                                        src={item.url}
                                        alt=""
                                        class:floorplan={item.kind === "floorplan"}
                                        loading="lazy"
                                    />
                                    {#if item.kind === "floorplan"}<span>Floorplan</span>{/if}
                                </button>
                            {/each}
                        </div>
                    {:else}
                        {@const item = photos[photo]}
                        <div class="photo-controls row between wrap">
                            <button class="btn quiet" bind:this={galleryBack} onclick={closePhoto}>← Photos</button>
                            <span class="small muted" aria-live="polite">
                                {item.kind === "floorplan" ? "Floorplan" : "Photo"}
                                {photo + 1} of {photos.length}
                            </span>
                            {#if photos.length > 1}
                                <div class="row">
                                    <button class="btn" aria-label="Previous photo" onclick={() => stepPhoto(-1)}>
                                        ‹
                                    </button>
                                    <button class="btn" aria-label="Next photo" onclick={() => stepPhoto(1)}>›</button>
                                </div>
                            {/if}
                        </div>
                        <img
                            class="gallery-image"
                            src={item.url}
                            alt={`${item.kind === "floorplan" ? "Floorplan" : "Photo"} ${photo + 1} of ${listing.title || listing.address}`}
                        />
                        {#if notes.get(photo + 1)}<p class="photo-note small">{notes.get(photo + 1)}</p>{/if}
                    {/if}
                {:else}
                    <p class="muted">No photos.</p>
                {/if}
            </div>

            <div class="sheet-info">
                <details open>
                    <summary>Description</summary>
                    <p class="description">{listing.description || "No description."}</p>
                    {#if listing.features.length}<ul class="small">
                            {#each listing.features as feature}<li>{feature}</li>{/each}
                        </ul>{/if}
                </details>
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
