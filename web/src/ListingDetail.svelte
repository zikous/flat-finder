<script lang="ts">
    import { Accordion, Dialog } from "bits-ui";
    import { onMount } from "svelte";
    import { api, errorMessage, type Detail } from "./api";
    import { bedrooms, distance, listedAgo, money, portalName, verdictLabel } from "./ListingCard.svelte";

    let {
        searchId,
        listingKey,
        returnFocusTo,
        onClose,
        onFeedback,
    }: {
        searchId: number;
        listingKey: string;
        returnFocusTo: HTMLElement | null;
        onClose: () => void;
        onFeedback: (key: string, state: string) => void;
    } = $props();

    let detail = $state<Detail | null>(null);
    let error = $state("");
    let note = $state("");
    let noteSaved = $state(false);
    let activePhoto = $state(0);

    function stepPhoto(direction: number) {
        const count = detail?.listing.photos.length ?? 0;
        if (count > 1) activePhoto = (activePhoto + direction + count) % count;
    }

    // Left and right arrow keys flip through the photos (unless the renter is typing).
    function onKey(event: KeyboardEvent) {
        if ((event.target as HTMLElement).matches("input, textarea, select")) return;
        if (event.key === "ArrowLeft") stepPhoto(-1);
        if (event.key === "ArrowRight") stepPhoto(1);
    }

    const factorNames: Record<string, string> = {
        price: "Price",
        preferences: "Preference fit",
        freshness: "Freshness",
        proximity: "Proximity",
    };

    onMount(async () => {
        try {
            detail = await api.detail(searchId, listingKey);
            note = detail.feedback.note;
        } catch (caught) {
            error = errorMessage(caught);
        }
    });

    async function setState(state: string) {
        if (!detail) return;
        await api.feedback(searchId, listingKey, state);
        detail.feedback.state = state;
        onFeedback(listingKey, state);
    }

    async function saveNote() {
        await api.feedback(searchId, listingKey, undefined, note);
        noteSaved = true;
        setTimeout(() => (noteSaved = false), 2000);
    }

    function evidenceLabel(status: string) {
        return status === "met" ? "Confirmed" : status === "unmet" ? "Not as wanted" : "Not mentioned";
    }
</script>

<svelte:window onkeydown={onKey} />

<Dialog.Root open={true} onOpenChange={(open) => !open && onClose()}>
    <Dialog.Portal>
        <Dialog.Overlay class="overlay" />
        <Dialog.Content
            class="sheet"
            onCloseAutoFocus={(event) => {
                event.preventDefault();
                returnFocusTo?.focus({ preventScroll: true });
            }}
        >
            <div class="sheet-head">
                <Dialog.Title class="sheet-title">{detail ? detail.listing.address : "Listing"}</Dialog.Title>
                <Dialog.Close class="btn">Close</Dialog.Close>
            </div>
            <Dialog.Description class="sr-only">Details, score and your notes for this listing.</Dialog.Description>

            {#if error}
                <div class="notice error" role="alert">{error}</div>
            {:else if !detail}
                <div class="skeleton" style="aspect-ratio: 4 / 3"></div>
                <div class="skeleton" style="height: 2rem; width: 50%"></div>
                <div class="skeleton" style="height: 6rem"></div>
            {:else}
                {@const listing = detail.listing}
                {@const verdict = detail.verdict}

                {#if listing.photos.length}
                    <div class="hero">
                        {#if listing.photos.length > 1}
                            <button class="photo-nav prev" aria-label="Previous photo" onclick={() => stepPhoto(-1)}>
                                ‹
                            </button>
                            <button class="photo-nav next" aria-label="Next photo" onclick={() => stepPhoto(1)}>
                                ›
                            </button>
                            <span class="photo-count num" aria-hidden="true">
                                {activePhoto + 1} / {listing.photos.length}
                            </span>
                        {/if}
                        <img
                            src={listing.photos[activePhoto]}
                            alt="Photo {activePhoto + 1} of {listing.photos.length}"
                        />
                    </div>
                    {@const note = verdict.photo_notes?.find((item) => item.photo === activePhoto + 1)}
                    {#if note}<p class="photo-note small">{note.note}</p>{/if}
                    {#if listing.photos.length > 1}
                        <div class="thumbs" role="group" aria-label="Choose a photo">
                            {#each listing.photos as photo, index}
                                <button
                                    class="thumb"
                                    class:active={index === activePhoto}
                                    class:noted={verdict.photo_notes?.some((item) => item.photo === index + 1)}
                                    aria-label="Show photo {index + 1}"
                                    aria-pressed={index === activePhoto}
                                    onclick={() => (activePhoto = index)}
                                >
                                    <img src={photo} alt="" loading="lazy" />
                                </button>
                            {/each}
                        </div>
                    {/if}
                {/if}

                <div class="stack tight">
                    <div class="price-line">
                        <span class="rent big num">{money(listing.price_pcm)}</span>
                        <span class="muted">pcm</span>
                        {#if detail.card.verdict !== "match"}<span class="badge {detail.card.verdict}">
                                {verdictLabel[detail.card.verdict]}
                            </span>{/if}
                    </div>
                    <p>{verdict.headline}</p>
                    <p class="small muted">
                        {[
                            bedrooms(listing.bedrooms),
                            distance(verdict.distance_km),
                            listing.furnishing,
                            listing.available ? `Available ${listing.available}` : "",
                            `via ${portalName(listing.portal)}`,
                        ]
                            .filter(Boolean)
                            .join("  ·  ")}
                    </p>
                </div>

                <div class="row">
                    <a class="btn primary" href={listing.url} target="_blank" rel="noopener noreferrer">
                        View on {portalName(listing.portal)}
                    </a>
                    <button
                        class="btn"
                        aria-pressed={detail.feedback.state === "saved"}
                        onclick={() => setState(detail!.feedback.state === "saved" ? "none" : "saved")}
                    >
                        {detail.feedback.state === "saved" ? "Saved" : "Save"}
                    </button>
                    <button
                        class="btn"
                        aria-pressed={detail.feedback.state === "dismissed"}
                        onclick={() => setState(detail!.feedback.state === "dismissed" ? "none" : "dismissed")}
                    >
                        {detail.feedback.state === "dismissed" ? "Dismissed" : "Not interested"}
                    </button>
                </div>

                {#if verdict.evidence.length || verdict.risks.length}
                    <section aria-labelledby="fit">
                        <h3 id="fit">How it fits</h3>
                        {#if verdict.evidence.length}
                            <ul class="evidence">
                                {#each verdict.evidence as item}
                                    <li class={item.status}>
                                        <strong>{item.preference}</strong>
                                        <span class="tag {item.status}">{evidenceLabel(item.status)}</span>
                                        {#if item.source === "photo" && item.photo}
                                            <button class="tag link" onclick={() => (activePhoto = item.photo! - 1)}>
                                                photo {item.photo}
                                            </button>
                                        {:else if item.source === "photo"}<span class="tag">from photos</span>{/if}
                                        {#if item.quote}<blockquote>“{item.quote}”</blockquote>{/if}
                                    </li>
                                {/each}
                            </ul>
                        {/if}
                        {#if verdict.risks.length}
                            <div class="chips">
                                {#each verdict.risks as risk}<span class="chip avoid">{risk}</span>{/each}
                            </div>
                        {/if}
                    </section>
                {/if}

                <Accordion.Root type="multiple" class="folds">
                    <Accordion.Item value="about" class="fold">
                        <Accordion.Header>
                            <Accordion.Trigger class="fold-trigger">Description</Accordion.Trigger>
                        </Accordion.Header>
                        <Accordion.Content class="fold-body">
                            <p class="small prose">{listing.description || "No description was available."}</p>
                            {#if listing.features.length}
                                <ul class="small feature-list">
                                    {#each listing.features as feature}<li>{feature}</li>{/each}
                                </ul>
                            {/if}
                        </Accordion.Content>
                    </Accordion.Item>

                    <Accordion.Item value="score" class="fold">
                        <Accordion.Header>
                            <Accordion.Trigger class="fold-trigger">
                                Score: {Math.round(verdict.score)} out of 100
                            </Accordion.Trigger>
                        </Accordion.Header>
                        <Accordion.Content class="fold-body">
                            <div class="factors">
                                {#each Object.entries(verdict.breakdown) as [name, value]}
                                    <div class="factor">
                                        <span>{factorNames[name] ?? name}</span>
                                        <div class="bar"><div style="width: {value}%"></div></div>
                                        <span class="num">{Math.round(value)}</span>
                                    </div>
                                {/each}
                            </div>
                            <ul class="small reasons">
                                {#each verdict.reasons as reason}<li>{reason}</li>{/each}
                            </ul>
                        </Accordion.Content>
                    </Accordion.Item>

                    {#if detail.price_history.length > 1}
                        <Accordion.Item value="history" class="fold">
                            <Accordion.Header>
                                <Accordion.Trigger class="fold-trigger">Price history</Accordion.Trigger>
                            </Accordion.Header>
                            <Accordion.Content class="fold-body">
                                <table>
                                    <thead><tr><th scope="col">Seen</th><th scope="col">Rent</th></tr></thead>
                                    <tbody>
                                        {#each detail.price_history as point}
                                            <tr>
                                                <td>{new Date(point.seen_at).toLocaleDateString("en-GB")}</td><td
                                                    class="num"
                                                >
                                                    {money(point.price)}
                                                </td>
                                            </tr>
                                        {/each}
                                    </tbody>
                                </table>
                            </Accordion.Content>
                        </Accordion.Item>
                    {/if}

                    <Accordion.Item value="note" class="fold">
                        <Accordion.Header>
                            <Accordion.Trigger class="fold-trigger">
                                My note{note ? " ·" : ""} <span class="muted small">{note ? "added" : ""}</span>
                            </Accordion.Trigger>
                        </Accordion.Header>
                        <Accordion.Content class="fold-body">
                            <label for="note" class="sr-only">Note</label>
                            <textarea
                                id="note"
                                bind:value={note}
                                style="min-height: 4rem"
                                placeholder="Viewing times, questions for the agent…"></textarea>
                            <div class="row">
                                <button class="btn" onclick={saveNote}>Save note</button>
                                {#if noteSaved}<span class="small muted" role="status">Saved</span>{/if}
                            </div>
                        </Accordion.Content>
                    </Accordion.Item>
                </Accordion.Root>
            {/if}
        </Dialog.Content>
    </Dialog.Portal>
</Dialog.Root>
