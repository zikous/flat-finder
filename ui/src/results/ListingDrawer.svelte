<script lang="ts">
    // One home, in the listings column: the essentials, its photos one by one with what the assistant saw in
    // each, how it fits the search, the description and the renter's note. Nothing is folded away.
    import { fly } from "svelte/transition";
    import { prefersReducedMotion } from "svelte/motion";
    import { onMount } from "svelte";
    import { api, errorMessage } from "../connection/api";
    import type { Judgement, ListingDetail } from "../connection/types";
    import { money, portalName, VERDICTS } from "../presentation";
    import ListingActions from "./ListingActions.svelte";
    import { on } from "../connection/live";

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
    let detail = $state<ListingDetail | null>(null);
    let note = $state("");
    let savedNote = $state("");
    let checking = $state(false);
    let strip = $state<HTMLDivElement>(); // the photos side by side, scrolled one at a time
    let current = $state(0); // the photo in view
    let broken = $state(new Set<string>()); // photos that fail to load are left out

    async function load() {
        try {
            const next = await api.listing(searchId, listingKey);
            if (!active) return;
            if (!detail || note === savedNote) note = savedNote = next.feedback.note;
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

    // Photos keep their gallery number (the assistant's notes refer to it) even when broken ones are left out.
    let photos = $derived(
        (detail?.listing.photos ?? [])
            .map((photo, i) => ({ ...photo, number: i + 1 }))
            .filter((photo) => !broken.has(photo.url)),
    );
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

    // Without wishes there is nothing for the assistant to look for, so the photos and text are never analysed.
    let hasWishes = $derived((detail?.appraisal.judgements ?? []).some((judgement) => judgement.group === "wishes"));

    const ICON = { pass: "✓", stretch: "≈", fail: "✕", unknown: "?" };

    // Portals send features with stray HTML entities and repeats ("Fulham &amp; Kings Road" next to "Fulham & ...").
    const decode = (text: string) => new DOMParser().parseFromString(text, "text/html").body.textContent ?? text;
    let features = $derived([
        ...new Set((detail?.listing.features ?? []).map((f) => decode(f).trim()).filter(Boolean)),
    ]);
    const availableOn = (when: string) =>
        when === "now" ? "now" : new Date(when).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
    const same = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

    function scrollToPhoto(position: number) {
        if (!strip || !photos.length) return;
        const target = (position + photos.length) % photos.length;
        strip.scrollTo({
            left: target * strip.clientWidth,
            behavior: prefersReducedMotion.current ? "auto" : "smooth",
        });
    }

    function showEvidence(judgement: Judgement) {
        const position = photos.findIndex((photo) => photo.number === judgement.photo);
        if (position < 0) return;
        strip?.scrollIntoView({ block: "nearest", behavior: "smooth" });
        scrollToPhoto(position);
    }

    async function checkNow() {
        checking = true;
        try {
            let job = await api.checkNow(searchId, listingKey);
            while (active && (job.status === "queued" || job.status === "running")) job = await api.job(job.id, 30);
            if (!active) return;
            if (job.status === "failed") toast(job.error ?? "The check failed", "bad");
            await load();
        } catch (error) {
            toast(errorMessage(error), "bad");
        } finally {
            checking = false;
        }
    }

    async function saveNote() {
        await api.feedback(searchId, listingKey, { note });
        savedNote = note;
        toast("Note saved. It helps the assistant learn what you like.", "good");
    }
</script>

<section
    class="sheet"
    aria-label="Home details"
    transition:fly={{ x: 40, duration: prefersReducedMotion.current ? 0 : 160 }}
>
    <div class="sheet-bar">
        <button bind:this={backButton} class="btn compact ghost" onclick={onClose}>
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 6l-6 6 6 6" /></svg>
            All homes
        </button>
        {#if detail}
            <span class="badge {detail.appraisal.verdict}">
                {VERDICTS[detail.appraisal.verdict]} · {Math.round(detail.appraisal.score)}
            </span>
        {/if}
    </div>

    {#if !detail}
        <p class="muted"><span class="spinner"></span> Loading…</p>
    {:else}
        {@const listing = detail.listing}
        {@const appraisal = detail.appraisal}

        {#if photos.length}
            <div class="photos">
                <div
                    class="photo-strip"
                    bind:this={strip}
                    onscroll={() => strip && (current = Math.round(strip.scrollLeft / strip.clientWidth))}
                >
                    {#each photos as photo (photo.url)}
                        <figure>
                            <img
                                src={photo.url}
                                alt={`${photo.kind === "floorplan" ? "Floorplan" : "Photo"} ${photo.number}`}
                                class:floorplan={photo.kind === "floorplan"}
                                loading="lazy"
                                onerror={() => (broken = new Set([...broken, photo.url]))}
                            />
                            {#if notes.get(photo.number) || photo.kind === "floorplan" || checking}
                                <figcaption>
                                    {notes.get(photo.number) ?? (checking ? "Reading this photo…" : "Floorplan")}
                                </figcaption>
                            {/if}
                        </figure>
                    {/each}
                </div>
                {#if photos.length > 1}
                    <button
                        class="strip-nav prev"
                        aria-label="Previous photo"
                        onclick={() => scrollToPhoto(current - 1)}
                    >
                        ‹
                    </button>
                    <button class="strip-nav next" aria-label="Next photo" onclick={() => scrollToPhoto(current + 1)}>
                        ›
                    </button>
                    <span class="strip-count small num">{Math.min(current + 1, photos.length)} / {photos.length}</span>
                {/if}
            </div>
        {/if}

        <div class="sheet-body">
            <header class="listing-overview">
                <p class="listing-rent">{money(listing.rent_pcm)} <span>a month</span></p>
                <h2>{listing.title || listing.address}</h2>
                <p class="listing-address">
                    {listing.address}{listing.place.district ? ` · ${listing.place.district}` : ""}
                </p>
                {#if detail.card.also_on?.length}
                    <p class="also-on">
                        <span class="muted">The same home is also listed on</span>
                        {#each detail.card.also_on as other, i (other.key)}
                            {i ? "·" : ""}
                            <a href={other.url} target="_blank" rel="noopener noreferrer">
                                {portalName(other.portal)}{#if other.rent_pcm}{" "}{money(other.rent_pcm)}{/if}
                            </a>
                        {/each}
                    </p>
                {/if}
                <ul class="fact-chips">
                    {#if listing.bedrooms != null}<li>
                            {listing.bedrooms === 0 ? "Studio" : `${listing.bedrooms} bed`}
                        </li>{/if}
                    {#if listing.bathrooms}<li>{listing.bathrooms} bath</li>{/if}
                    {#if listing.size_sqft && listing.size_sqft >= 100}<li>
                            {listing.size_sqft.toLocaleString("en-GB")} sq ft
                        </li>{/if}
                    {#if listing.furnishing}<li>{listing.furnishing}</li>{/if}
                    {#if listing.available}<li>Available {availableOn(listing.available)}</li>{/if}
                </ul>
                <ListingActions
                    saved={detail.feedback.state === "saved"}
                    portal={listing.portal}
                    url={listing.url}
                    onFeedback={async (state) => {
                        await onFeedback(listingKey, state);
                        if (detail) detail.feedback.state = state;
                    }}
                />
            </header>

            <section>
                <p class="headline">{appraisal.headline}</p>
                {#if appraisal.caveats.length}
                    <ul class="caveats small">
                        {#each appraisal.caveats as caveat}<li>{caveat}</li>{/each}
                    </ul>
                {/if}
                {#if !appraisal.complete && appraisal.verdict !== "reject"}
                    <button class="btn" onclick={checkNow} disabled={checking}>
                        {#if checking}<span class="spinner"></span>{/if} Check this one fully now
                    </button>
                {/if}
                {#if !hasWishes}
                    <p class="wishes-hint small">
                        No wishes were added to this search, so the photos and description were not analysed. Add things
                        like “balcony” or “not ground floor” in the criteria to get an analysis.
                    </p>
                {/if}
                {#each groups as group}
                    <h4>{group.title}</h4>
                    <ul class="judgements">
                        {#each group.items as judgement (judgement.criterion)}
                            <li class={judgement.outcome}>
                                <span class="mark" aria-label={judgement.outcome}>{ICON[judgement.outcome]}</span>
                                <div>
                                    <strong>{judgement.label}</strong>
                                    {#if !same(judgement.reason, judgement.label)}<p>{judgement.reason}</p>{/if}
                                    {#if judgement.evidence && judgement.photo}
                                        {@const shot = photos.find((photo) => photo.number === judgement.photo)}
                                        <button class="evidence-photo" onclick={() => showEvidence(judgement)}>
                                            {#if shot}<img src={shot.url} alt="" />{/if}
                                            <span>{judgement.evidence}</span>
                                        </button>
                                    {:else if judgement.evidence}
                                        <p class="small evidence">“{judgement.evidence}”</p>
                                    {/if}
                                </div>
                            </li>
                        {/each}
                    </ul>
                {/each}
            </section>

            {#if appraisal.risks.length}
                <section class="risks">
                    <h3>Worth checking</h3>
                    <ul>
                        {#each appraisal.risks as risk}<li>{risk}</li>{/each}
                    </ul>
                </section>
            {/if}

            <section>
                <h3>Description</h3>
                <p class="description">{listing.description || "No description."}</p>
                {#if features.length}
                    <ul class="feature-list">
                        {#each features as feature}<li>{feature}</li>{/each}
                    </ul>
                {/if}
            </section>

            {#if detail.price_history.length > 1}
                <section>
                    <h3>Price history</h3>
                    <ul class="price-history">
                        {#each detail.price_history as entry}
                            <li>{new Date(entry.seen_at).toLocaleDateString("en-GB")}: {money(entry.rent)}</li>
                        {/each}
                    </ul>
                </section>
            {/if}

            <section class="note-section">
                <h3><label for="listing-note">Your note</label></h3>
                <textarea
                    id="listing-note"
                    rows="3"
                    bind:value={note}
                    placeholder="What you think of it. It helps the assistant learn your taste."></textarea>
                <div><button class="btn" onclick={saveNote} disabled={note === savedNote}>Save note</button></div>
            </section>
        </div>
    {/if}
</section>
