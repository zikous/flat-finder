<script lang="ts">
    import { onMount } from "svelte";
    import { api, errorMessage, type Card, type Job, type MapPoint, type Search, type Verdict } from "./api";
    import { on } from "./live";
    import HuntBar from "./HuntBar.svelte";
    import Interview from "./Interview.svelte";
    import ListingDrawer from "./ListingDrawer.svelte";
    import MapView from "./MapView.svelte";
    import ResultCard from "./ResultCard.svelte";
    import WishlistForm from "./WishlistForm.svelte";

    let { id, toast }: { id: number; toast: (text: string, kind?: "info" | "good" | "bad") => void } = $props();

    let search = $state<Search | null>(null);
    let job = $state<Job | null>(null);
    let cards = $state<Card[]>([]);
    let points = $state<MapPoint[]>([]);
    let counts = $state<Record<Verdict, number>>({ match: 0, maybe: 0, reject: 0 });
    let show = $state<"match" | "maybe" | "saved">("match");
    let sort = $state<"score" | "price" | "newest">("score");
    let view = $state<"split" | "list" | "map">("split");
    let open = $state<string | null>(null);
    let drawing = $state<{ avoid: boolean; shape: "polygon" | "circle" } | null>(null);
    let setupOpen = $state(true);

    async function loadSearch() {
        try {
            search = await api.search(id);
            job = search.hunt;
            setupOpen = !search.ready || !job;
        } catch (error) {
            toast(errorMessage(error), "bad");
            location.hash = "#/";
        }
    }

    async function loadResults() {
        const verdicts: Verdict[] = show === "saved" ? ["match", "maybe"] : [show];
        const [results, map] = await Promise.all([
            api.results(id, { verdicts, sort, saved_only: show === "saved" }),
            api.mapPoints(id),
        ]);
        cards = results.items;
        counts = results.counts;
        points = map;
    }

    onMount(() => {
        loadSearch().then(loadResults);
        let refresh: ReturnType<typeof setTimeout>;
        const soon = () => {
            clearTimeout(refresh);
            refresh = setTimeout(loadResults, 1500);
        };
        const stops = [
            on("job.progress", (event) => {
                if (event.kind === "hunt" && event.payload.search_id === id && job?.id === event.id) {
                    job = { ...job!, status: "running", progress: event.progress };
                }
            }),
            on("job.started", (event) => {
                if (event.kind === "hunt" && event.payload.search_id === id) loadSearch();
            }),
            on("job.finished", (finished: Job) => {
                if (finished.payload.search_id === id) {
                    if (finished.kind === "hunt") job = finished;
                    loadSearch();
                    loadResults();
                }
            }),
            on("hunt.listing", (event) => {
                if (event.search_id !== id) return;
                const card: Card = event.card;
                if (card.point) {
                    points = [
                        ...points.filter((p) => p.key !== card.key),
                        {
                            key: card.key,
                            point: card.point,
                            verdict: card.verdict,
                            score: card.score,
                            rent_pcm: card.rent_pcm,
                        },
                    ];
                }
                soon(); // the list itself is re-read in batches, so it doesn't jump around on every listing
            }),
        ];
        return () => {
            clearTimeout(refresh);
            stops.forEach((stop) => stop());
        };
    });

    $effect(() => {
        show;
        sort;
        if (search) loadResults();
    });

    async function feedback(key: string, state: "saved" | "dismissed" | "none") {
        await api.feedback(id, key, { state });
        if (state === "dismissed") {
            cards = cards.filter((card) => card.key !== key);
            if (open === key) open = null;
            toast("Hidden. Add a note next time to teach the assistant why.");
        } else {
            cards = cards.map((card) => (card.key === key ? { ...card, state } : card));
        }
    }

    async function zoneDrawn(geometry: GeoJSON.Geometry, avoid: boolean) {
        drawing = null;
        if (!search) return;
        const wishlist = $state.snapshot(search.draft);
        const count = wishlist.zones.filter((zone) => zone.avoid === avoid).length + 1;
        wishlist.zones.push({
            id: Math.random().toString(36).slice(2, 10),
            label: `${avoid ? "Avoid" : "Area"} ${count}`,
            geometry,
            avoid,
        });
        search = await api.saveWishlist(id, wishlist as any);
        toast(avoid ? "Area to avoid added" : "Area added: hunts now search inside it");
    }
</script>

{#if search}
    <div class="search-page view-{view}">
        <aside class="setup" class:collapsed={!setupOpen}>
            <div class="row between">
                <a class="link small" href="#/">← All searches</a>
                <button class="link small" onclick={() => (setupOpen = !setupOpen)}>
                    {setupOpen ? "Hide setup" : "Edit search"}
                </button>
            </div>
            <h1>{search.name}</h1>
            {#if setupOpen}
                <Interview {search} onChange={(updated) => (search = updated)} {toast} />
                <WishlistForm
                    {search}
                    onChange={(updated) => (search = updated)}
                    onDraw={(avoid) => (drawing = { avoid, shape: "polygon" })}
                    {toast}
                />
            {:else}
                <p class="muted small">{search.summary}</p>
            {/if}
        </aside>

        <section class="results">
            <HuntBar {search} {job} {toast} onStarted={(started) => (job = started)} />

            <div class="toolbar row between wrap">
                <div class="tabs" role="tablist">
                    <button role="tab" aria-selected={show === "match"} onclick={() => (show = "match")}>
                        Matches <span class="num">{counts.match}</span>
                    </button>
                    <button role="tab" aria-selected={show === "maybe"} onclick={() => (show = "maybe")}>
                        Maybe <span class="num">{counts.maybe}</span>
                    </button>
                    <button role="tab" aria-selected={show === "saved"} onclick={() => (show = "saved")}>Saved</button>
                </div>
                <div class="row">
                    <select bind:value={sort} aria-label="Sort">
                        <option value="score">Best first</option>
                        <option value="price">Cheapest first</option>
                        <option value="newest">Newest first</option>
                    </select>
                    <div class="segmented" role="group" aria-label="Layout">
                        {#each ["split", "list", "map"] as option}
                            <button aria-pressed={view === option} onclick={() => (view = option as any)}>
                                {option}
                            </button>
                        {/each}
                    </div>
                </div>
            </div>

            <div class="results-body">
                {#if view !== "list"}
                    <MapView
                        {points}
                        destinations={search.draft.destinations}
                        zones={search.draft.zones}
                        selected={open}
                        {drawing}
                        onSelect={(key) => (open = key)}
                        onDrawn={zoneDrawn}
                    />
                {/if}
                {#if view !== "map"}
                    <div class="cards">
                        {#if cards.length === 0}
                            <div class="empty small">
                                {#if !job}
                                    Describe what you want, then press “Hunt now”.
                                {:else if job.status === "running" || job.status === "queued"}
                                    Listings appear here as they are checked…
                                {:else if show === "saved"}
                                    Nothing saved yet.
                                {:else}
                                    Nothing here yet. Try the other tab, or loosen the wishlist.
                                {/if}
                            </div>
                        {/if}
                        {#each cards as card (card.key)}
                            <ResultCard
                                {card}
                                selected={open === card.key}
                                onOpen={() => (open = card.key)}
                                onFeedback={(state) => feedback(card.key, state)}
                            />
                        {/each}
                    </div>
                {/if}
            </div>
        </section>
    </div>

    {#if open}
        {#key open}
            <ListingDrawer
                searchId={id}
                listingKey={open}
                onClose={() => (open = null)}
                onFeedback={feedback}
                {toast}
            />
        {/key}
    {/if}
{:else}
    <p class="page muted">Loading…</p>
{/if}
