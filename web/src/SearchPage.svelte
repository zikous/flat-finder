<script lang="ts">
    // A search, in three steps: describe the home, check what was understood, then see the homes found.
    import { Dialog } from "bits-ui";
    import { onMount, tick } from "svelte";
    import { api, errorMessage, type Card, type Job, type Search, type Verdict } from "./api";
    import { on } from "./live";
    import Describe from "./Describe.svelte";
    import HuntBar from "./HuntBar.svelte";
    import ListingDrawer from "./ListingDrawer.svelte";
    import MapView from "./MapView.svelte";
    import Questions from "./Questions.svelte";
    import ResultCard from "./ResultCard.svelte";
    import Understood from "./Understood.svelte";
    import WishlistForm from "./WishlistForm.svelte";

    type Toast = (text: string, kind?: "info" | "good" | "bad") => void;
    let { id, edit, toast }: { id: number; edit: boolean; toast: Toast } = $props();

    let search = $state<Search | null>(null);
    let job = $state<Job | null>(null);
    let cards = $state<Card[]>([]);
    let counts = $state<Record<Verdict, number>>({ match: 0, maybe: 0, reject: 0 });
    let show = $state<Verdict | "saved">("match");
    let sort = $state<"score" | "price" | "newest">("score");
    let open = $state<string | null>(null);
    let editing = $state(false);
    let manual = $state(false);
    let details = $state(false);

    let described = $derived(
        !!search &&
            (!!search.brief ||
                search.questions.length > 0 ||
                search.draft.destinations.length > 0 ||
                search.draft.zones.length > 0),
    );
    let step = $derived<"describe" | "review" | "results">(!described ? "describe" : job ? "results" : "review");
    let hunting = $derived(job?.status === "running" || job?.status === "queued");

    async function loadSearch() {
        try {
            const next = await api.search(id);
            if (!search || next.updated_at !== search.updated_at) search = next;
            job = next.hunt;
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
        if (step === "results") loadResults();
    });

    async function removeSearch() {
        if (!search || !confirm(`Delete “${search.name}” and its results?`)) return;
        try {
            await api.deleteSearch(id);
            location.hash = "#/";
        } catch (error) {
            toast(errorMessage(error), "bad");
        }
    }

    async function hunt() {
        try {
            job = await api.startHunt(id);
            editing = false;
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
</script>

{#snippet review(current: Search)}
    <div class="panel stack">
        <div class="row between">
            <h2>Here's what I understood</h2>
            <button class="btn compact" onclick={() => (details = !details)}>
                {details ? "Hide details" : "Change details"}
            </button>
        </div>
        {#if current.summary}<p>{current.summary}</p>{/if}
        <Understood wishlist={current.draft} />
    </div>
    {#if details}
        <WishlistForm search={current} onChange={updated} {toast} />
    {/if}
    <Questions search={current} onChange={updated} {toast} />
    <details class="panel">
        <summary>Change my description</summary>
        <Describe search={current} onChange={updated} compact />
    </details>
{/snippet}

{#if !search}
    <p class="page muted">Loading…</p>
{:else if step === "describe"}
    <div class="page narrow stack">
        <a class="btn compact" href="#/">← All searches</a>
        {#if manual}
            <button class="btn compact" onclick={() => (manual = false)}>← Back to description</button>
            <WishlistForm {search} onChange={updated} {toast} />
        {:else}
            <Describe {search} onChange={updated} />
            <button class="btn compact" onclick={() => (manual = true)}>Fill in the search details myself</button>
        {/if}
    </div>
{:else if step === "review"}
    <div class="page narrow stack review-page">
        <a class="btn compact" href="#/">← All searches</a>
        <div class="steps small"><span>1. Describe</span><strong>2. Check</strong><span>3. Homes</span></div>
        <div class="review-scroll stack">{@render review(search)}</div>
        <div class="go">
            <button class="btn primary big" onclick={hunt} disabled={!search.ready}>Find homes</button>
            <p class="small muted">
                {search.ready
                    ? "Searches the portals, then checks each home's travel time, text and photos for you."
                    : "Answer the questions under “Needed before searching” first."}
            </p>
        </div>
    </div>
{:else}
    <div class="results-page">
        <section class="map-column" aria-label="Search and map">
            <header class="results-head">
                <a class="btn results-back" href="#/" aria-label="All searches" title="All searches">←</a>
                <div class="search-heading">
                    <h1 title={search.name}>{search.name}</h1>
                    {#if search.summary}<p class="small muted" title={search.summary}>{search.summary}</p>{/if}
                </div>
                <button
                    class="btn edit-search-trigger"
                    aria-label="Edit search"
                    title="Edit search"
                    onclick={() => (editing = true)}
                >
                    <svg
                        width="18"
                        height="18"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        stroke-width="1.7"
                        aria-hidden="true"
                    >
                        <path d="m4 16-1 5 5-1L20 8l-4-4zM13 7l4 4" />
                    </svg>
                </button>
                <HuntBar
                    {search}
                    {job}
                    {toast}
                    onWatchChange={(watch) => {
                        if (search) search = { ...search, watch };
                    }}
                    onStarted={(started) => (job = started)}
                />
            </header>
            <div class="map-view">
                <MapView
                    homes={cards}
                    destinations={search.draft.destinations}
                    zones={search.draft.zones}
                    selected={open}
                    fitKey={show}
                    onSelect={openListing}
                />
            </div>
        </section>

        <section class="listing-column" aria-label="Homes">
            <header class="listing-filters">
                <div class="row between">
                    <h2>Listings</h2>
                    <select bind:value={sort} aria-label="Sort">
                        <option value="score">Best first</option>
                        <option value="price">Cheapest first</option>
                        <option value="newest">Newest first</option>
                    </select>
                </div>
                <div class="tabs" role="tablist">
                    {#each [["match", "Matches"], ["maybe", "Maybe"], ["reject", "Refused"]] as [verdict, label]}
                        <button
                            role="tab"
                            aria-selected={show === verdict}
                            onclick={() => selectFilter(verdict as Verdict)}
                        >
                            {label} <span class="num">{counts[verdict as Verdict]}</span>
                        </button>
                    {/each}
                    <button role="tab" aria-selected={show === "saved"} onclick={() => selectFilter("saved")}>
                        Saved
                    </button>
                </div>
            </header>
            <div class="results-body">
                {#if open}
                    {#key open}<ListingDrawer
                            searchId={id}
                            listingKey={open}
                            onClose={closeListing}
                            onFeedback={feedback}
                            {toast}
                        />{/key}
                {/if}
                <div class="cards" hidden={!!open}>
                    {#if show === "reject"}
                        <p class="small muted">
                            Homes that didn't fit, each with the reason. Useful to see what your limits rule out.
                        </p>
                    {/if}

                    {#if cards.length === 0}
                        <div class="empty small">
                            {#if hunting}
                                Homes appear here as they are checked. The first ones usually take under a minute.
                            {:else if show === "saved"}
                                Nothing saved yet. Press “Save” on a home you like.
                            {:else}
                                Nothing here. Try another tab, or edit the search to loosen it.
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
            </div>
        </section>
    </div>
{/if}

{#if search}
    <Dialog.Root
        open={edit || editing}
        onOpenChange={(value) => {
            editing = value;
            if (!value && edit) location.hash = "#/";
        }}
    >
        <Dialog.Portal>
            <Dialog.Overlay class="overlay" />
            <Dialog.Content class="edit-modal">
                <div class="drawer-head row between">
                    <Dialog.Title class="drawer-title">Edit search</Dialog.Title>
                    <Dialog.Close class="btn quiet">Close</Dialog.Close>
                </div>
                <Dialog.Description class="sr-only">
                    Change what you are looking for, then hunt again.
                </Dialog.Description>
                <div class="edit-modal-body stack">
                    {#if edit}
                        <WishlistForm
                            {search}
                            onChange={(next) => {
                                updated(next);
                                location.hash = `#/search/${id}`;
                                toast("Search details saved", "good");
                            }}
                            {toast}
                        />
                        <div><button class="btn quiet danger" onclick={removeSearch}>Delete search</button></div>
                    {:else}
                        {@render review(search)}
                        <button class="btn primary big" onclick={hunt} disabled={!search.ready || hunting}>
                            Hunt again with these changes
                        </button>
                    {/if}
                </div>
            </Dialog.Content>
        </Dialog.Portal>
    </Dialog.Root>
{/if}
