<script lang="ts">
    // A search has two screens, both without AI (that lives in the home page's request box). Check: the map and
    // the form, ending in "Find homes". Results: the map and the homes found, with "Edit search" to go back.
    import { onMount, tick } from "svelte";
    import { api, errorMessage, type Card, type Job, type Search, type Verdict } from "./api";
    import { on } from "./live";
    import HuntBar from "./HuntBar.svelte";
    import ListingDrawer from "./ListingDrawer.svelte";
    import MapView from "./MapView.svelte";
    import ResultCard from "./ResultCard.svelte";
    import WishlistForm from "./WishlistForm.svelte";

    type Toast = (text: string, kind?: "info" | "good" | "bad") => void;
    let { id, toast }: { id: number; toast: Toast } = $props();

    let search = $state<Search | null>(null);
    let job = $state<Job | null>(null);
    let cards = $state<Card[]>([]);
    let counts = $state<Record<Verdict, number>>({ match: 0, maybe: 0, reject: 0 });
    let show = $state<Verdict | "saved">("match");
    let sort = $state<"score" | "price" | "newest">("score");
    let open = $state<string | null>(null);
    let mode = $state<"check" | "results" | null>(null); // null until the search is loaded
    let renaming = $state(false);

    async function loadSearch() {
        try {
            const next = await api.search(id);
            if (!search || next.updated_at !== search.updated_at) search = next;
            job = next.hunt;
            mode ??= job ? "results" : "check";
        } catch (error) {
            toast(errorMessage(error), "bad");
            location.hash = "#/";
        }
    }

    let returnFocus: HTMLElement | null = null;
    function openListing(key: string) {
        if (!open && document.activeElement instanceof HTMLElement) returnFocus = document.activeElement;
        open = key;
    }

    async function closeListing() {
        open = null;
        await tick();
        returnFocus?.focus({ preventScroll: true });
    }

    let filterChosen = false;
    function selectFilter(filter: Verdict | "saved") {
        filterChosen = true;
        show = filter;
        open = null;
    }

    let resultsRequest = 0;
    async function loadResults() {
        const request = ++resultsRequest;
        const verdicts: Verdict[] = show === "saved" ? ["match", "maybe"] : [show];
        const results = await api.results(id, { verdicts, sort, saved_only: show === "saved" });
        if (request !== resultsRequest) return;
        cards = results.items;
        counts = results.counts;
        if (!filterChosen && show === "match" && !counts.match && counts.maybe) show = "maybe";
    }

    onMount(() => {
        loadSearch();
        let refresh: ReturnType<typeof setTimeout> | undefined;
        const soon = () => {
            if (refresh) return;
            refresh = setTimeout(() => {
                refresh = undefined;
                loadResults();
            }, 1500);
        };
        const ours = (event: { payload?: { search_id?: number } }) => event.payload?.search_id === id;
        const stops = [
            on("job.progress", (event) => {
                if (event.kind === "hunt" && ours(event) && job && job.id === event.id) {
                    job = { ...job, status: "running", progress: event.progress };
                }
            }),
            on("job.started", (event) => event.kind === "hunt" && ours(event) && loadSearch()),
            on("job.finished", (finished: Job) => {
                if (!ours(finished)) return;
                if (finished.kind === "hunt") job = finished;
                loadSearch();
                loadResults();
            }),
            on("hunt.listing", (event) => {
                // The list is re-read in batches, so it doesn't jump on every listing.
                if (event.search_id === id) soon();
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
        loadResults();
    });

    function huntStarted(started: Job) {
        job = started;
        mode = "results";
        open = null;
    }

    async function findHomes() {
        try {
            huntStarted(await api.startHunt(id));
        } catch (error) {
            toast(errorMessage(error), "bad");
        }
    }

    async function feedback(key: string, state: "saved" | "dismissed" | "none") {
        await api.feedback(id, key, { state });
        if (state === "dismissed") {
            cards = cards.filter((card) => card.key !== key);
            if (open === key) open = null;
            toast("Hidden. A note on the next one helps the assistant learn why.");
        } else {
            cards = cards.map((card) => (card.key === key ? { ...card, state } : card));
        }
    }

    const updated = (next: Search) => (search = next);

    async function rename(name: string) {
        renaming = false;
        if (!search || !name.trim() || name.trim() === search.name) return;
        try {
            search = await api.changeSearch(id, { name: name.trim() });
        } catch (error) {
            toast(errorMessage(error), "bad");
        }
    }

    const FILTERS: [Verdict | "saved", string][] = [
        ["match", "Matches"],
        ["maybe", "Maybe"],
        ["reject", "Refused"],
        ["saved", "Saved"],
    ];
</script>

{#if !search}
    <p class="page muted"><span class="spinner"></span> Loading…</p>
{:else}
    <div class="search-page">
        <header class="search-bar">
            <a class="btn compact" href="#/" aria-label="All searches" title="All searches">←</a>
            {#if renaming}
                <form
                    onsubmit={(event) => {
                        event.preventDefault();
                        rename((event.currentTarget.elements.namedItem("name") as HTMLInputElement).value);
                    }}
                >
                    <!-- svelte-ignore a11y_autofocus -->
                    <input
                        name="name"
                        value={search.name}
                        aria-label="Search name"
                        autofocus
                        onblur={(e) => rename(e.currentTarget.value)}
                    />
                </form>
            {:else}
                <button class="title-button" title="Rename" onclick={() => (renaming = true)}>
                    <h1>{search.name}</h1>
                </button>
            {/if}
            {#if mode === "check"}
                <span class="spacer"></span>
                {#if job}<button class="btn quiet" onclick={() => (mode = "results")}>Back to the homes</button>{/if}
                <button class="btn primary" onclick={findHomes} disabled={!search.ready || job?.status === "running"}>
                    {job ? "Search again" : "Find homes"}
                </button>
            {/if}
            {#if mode === "results"}
                <button class="btn compact" onclick={() => ((mode = "check"), (open = null))}>Edit search</button>
                <HuntBar
                    {search}
                    {job}
                    {toast}
                    onWatchChange={(watch) => {
                        if (search) search = { ...search, watch };
                    }}
                    onStarted={huntStarted}
                />
            {/if}
        </header>

        {#snippet map(homes: Card[])}
            <section class="map-panel" aria-label="Map">
                <MapView
                    {homes}
                    destinations={search!.draft.destinations}
                    zones={search!.draft.zones}
                    reach={Object.fromEntries(
                        search!.draft.destinations.filter((d) => d.reach).map((d) => [d.id, d.reach!]),
                    )}
                    selected={open}
                    fitKey={show}
                    onSelect={openListing}
                />
            </section>
        {/snippet}

        {#if mode === "check"}
            <div class="check-body">
                <WishlistForm {search} onChange={updated} {toast} />
            </div>
        {:else}
            <div class="results-body">
                {@render map(cards)}
                <section class="side-panel" aria-label="Homes">
                    {#if open}
                        {#key open}
                            <ListingDrawer
                                searchId={id}
                                listingKey={open}
                                onClose={closeListing}
                                onFeedback={feedback}
                                {toast}
                            />
                        {/key}
                    {:else}
                        <div class="filters">
                            <div class="chips">
                                {#each FILTERS as [value, label]}
                                    <button
                                        class="chip"
                                        aria-pressed={show === value}
                                        onclick={() => selectFilter(value)}
                                    >
                                        {label}
                                        {#if value !== "saved"}<span class="num">{counts[value]}</span>{/if}
                                    </button>
                                {/each}
                            </div>
                            <select bind:value={sort} aria-label="Sort">
                                <option value="score">Best first</option>
                                <option value="price">Cheapest first</option>
                                <option value="newest">Newest first</option>
                            </select>
                        </div>
                        <div class="side-scroll cards">
                            {#if cards.length === 0}
                                <div class="empty small">
                                    {#if job?.status === "running" || job?.status === "queued"}
                                        <span class="spinner"></span> Homes appear here as they are checked.
                                    {:else if show === "saved"}
                                        Nothing saved yet.
                                    {:else}
                                        Nothing here.
                                    {/if}
                                </div>
                            {/if}
                            {#each cards as card (card.key)}
                                <ResultCard
                                    {card}
                                    selected={open === card.key}
                                    onOpen={() => openListing(card.key)}
                                    onFeedback={(state) => feedback(card.key, state)}
                                />
                            {/each}
                        </div>
                    {/if}
                </section>
            </div>
        {/if}
    </div>
{/if}
