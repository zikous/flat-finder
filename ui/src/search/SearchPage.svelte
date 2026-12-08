<script lang="ts">
    // A search: one map, always in the same place, and a panel beside it that shows either the criteria or the
    // homes found. Only the panel changes between the two, so nothing on the page jumps around.
    import { onMount, tick } from "svelte";
    import { Pane, PaneGroup, PaneResizer } from "paneforge";
    import { fly } from "svelte/transition";
    import { api, errorMessage } from "../connection/api";
    import type { NearMiss, Card, Job, Search, Verdict } from "../connection/types";
    import CriteriaPanel from "./CriteriaPanel.svelte";
    import { Draft } from "./draft.svelte";
    import HomesPanel from "../results/HomesPanel.svelte";
    import HuntBar from "./HuntBar.svelte";
    import { on } from "../connection/live";
    import MapView from "../map/MapView.svelte";
    import { reading, readingDone } from "./reading.svelte";
    import WhereBar from "../map/WhereBar.svelte";

    type Toast = (text: string, kind?: "info" | "good" | "bad") => void;
    let { id, toast }: { id: number; toast: Toast } = $props();

    let search = $state<Search | null>(null);
    let draft = $state<Draft | null>(null);
    let job = $state<Job | null>(null);
    let cards = $state<Card[]>([]);
    let counts = $state<Record<Verdict, number>>({ match: 0, maybe: 0, reject: 0 });
    let verdicts = $state<Verdict[]>(["match", "maybe"]); // which homes are listed and on the map
    let savedOnly = $state(false);
    let sort = $state<"score" | "price" | "newest">("score");
    let open = $state<string | null>(null);
    let mode = $state<"criteria" | "homes">("criteria");
    let drawing = $state<{ avoid: boolean; shape: "polygon"; within?: string; label?: string } | null>(null);
    let renaming = $state(false);

    let running = $derived(job?.status === "running" || job?.status === "queued");
    let request = $derived(reading[id]); // the home page's request, while the assistant reads it

    async function loadSearch(fresh = false) {
        try {
            const next = await api.search(id);
            if (!search || next.updated_at !== search.updated_at) search = next;
            job = next.hunt;
            if (!draft || fresh) {
                draft = new Draft(
                    next,
                    (saved) => (search = saved),
                    (message) => toast(message, "bad"),
                );
                draft.refreshOutdated();
                mode = job ? "homes" : "criteria";
            }
        } catch (error) {
            toast(errorMessage(error), "bad");
            location.hash = "#/";
        }
    }

    let returnFocus: HTMLElement | null = null;
    function openListing(key: string) {
        if (!open && document.activeElement instanceof HTMLElement) returnFocus = document.activeElement;
        mode = "homes";
        open = key;
    }

    async function closeListing() {
        if (!open) return;
        open = null;
        await tick();
        returnFocus?.focus({ preventScroll: true });
    }

    // While a hunt runs, homes already listed keep their place and new ones are added at the end, so the list never
    // reshuffles under the renter's eyes. The full ranking is applied once the hunt is over (or a filter changes).
    function settle(shown: Card[], found: Card[]): Card[] {
        const latest = new Map(found.map((card) => [card.key, card]));
        const kept = shown.filter((card) => latest.has(card.key)).map((card) => latest.get(card.key)!);
        const known = new Set(kept.map((card) => card.key));
        return [...kept, ...found.filter((card) => !known.has(card.key))];
    }

    let resultsRequest = 0;
    async function loadResults(keepOrder = false) {
        const request = ++resultsRequest;
        const results = await api.results(id, { verdicts, sort, saved_only: savedOnly }).catch(() => null);
        if (!results || request !== resultsRequest) return;
        cards = keepOrder ? settle(cards, results.items) : results.items;
        counts = results.counts;
    }

    onMount(() => {
        // A request sent from the home page may still be being read: show the page now, fill it when done.
        loadSearch().then(() => {
            if (request) readingDone(id).then(() => loadSearch(true));
        });
        let refresh: ReturnType<typeof setTimeout> | undefined;
        const soon = () => {
            refresh ??= setTimeout(() => {
                refresh = undefined;
                loadResults(running);
            }, 1200);
        };
        const ours = (event: { payload?: { search_id?: number } }) => event.payload?.search_id === id;
        const stops = [
            on("job.progress", (event) => {
                // Only while it runs: a late report must never bring a stopped hunt back to life.
                const live = job?.status === "running" || job?.status === "queued";
                if (event.kind === "hunt" && ours(event) && live && job!.id === event.id) {
                    job = { ...job!, status: "running", progress: event.progress };
                }
            }),
            on("job.started", (event) => event.kind === "hunt" && ours(event) && loadSearch()),
            on("job.finished", (finished: Job) => {
                if (!ours(finished)) return;
                if (finished.kind === "hunt") job = finished;
                loadSearch();
                loadResults();
            }),
            on("hunt.listing", (event) => event.search_id === id && soon()),
        ];
        return () => {
            clearTimeout(refresh);
            stops.forEach((stop) => stop());
        };
    });

    $effect(() => {
        verdicts;
        sort;
        savedOnly;
        loadResults();
    });

    async function findHomes() {
        if (!draft || !search) return;
        await draft.flush();
        if (!search.ready) {
            toast(search.questions.find((q) => q.blocking)?.text ?? "Fill in the required fields first", "bad");
            return;
        }
        try {
            job = await api.startHunt(id);
            drawing = null;
            open = null;
            mode = "homes";
        } catch (error) {
            toast(errorMessage(error), "bad");
        }
    }

    /** Raise one limit of the search by a step, and look again: the facts already learned are reused. */
    async function raise(miss: NearMiss, by: number) {
        if (!draft) return;
        const [kind, placeId] = miss.criterion.split(":");
        const wishlist = draft.wishlist;
        const place = wishlist.destinations.find((d) => d.id === placeId);
        if (kind === "budget" && wishlist.budget.max) wishlist.budget.max += by;
        else if (kind === "commute" && place?.max_minutes) {
            place.max_minutes += by;
            draft.retime(place.id);
        } else if (kind === "near" && place?.max_km) place.max_km = Math.round((place.max_km + by) * 10) / 10;
        else return;
        draft.changed();
        await findHomes();
    }

    async function stopHunt() {
        if (!job) return;
        try {
            await api.cancelHunt(id);
            job = (await api.job(job.id, 10)) ?? job; // back once it has really stopped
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

    async function rename(name: string) {
        renaming = false;
        if (!search || !name.trim() || name.trim() === search.name) return;
        try {
            search = await api.changeSearch(id, { name: name.trim() });
        } catch (error) {
            toast(errorMessage(error), "bad");
        }
    }

    // How far from each place a home may be: the area the server worked out, or an exact circle for a distance.
    let reach = $derived(
        Object.fromEntries(
            (draft?.wishlist.destinations ?? []).flatMap((place): [string, number | GeoJSON.Geometry][] => {
                if (place.max_km) return [[place.id, place.max_km * (1 + place.tolerance_pct / 100)]];
                if (place.max_minutes && place.reach) return [[place.id, place.reach]];
                return [];
            }),
        ),
    );

    // Sites that refused the last hunt, so an empty list is never a silent "nothing found".
    let blocked = $derived(
        Object.values((job?.result?.portals ?? job?.progress?.portals ?? {}) as Record<string, any>)
            .filter((portal) => portal.status === "blocked" || portal.status === "problem")
            .map((portal) => `${portal.label}: ${portal.message || "it refused the search"}`),
    );
</script>

<div class="search-page">
    <header class="search-head">
        <a class="icon-btn" href="#/" aria-label="All searches" title="All searches">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 6l-6 6 6 6" /></svg>
        </a>
        {#if !search}
            <span class="skeleton-line"></span>
        {:else if renaming}
            <form
                class="rename"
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

        <div class="mode-switch" role="tablist" aria-label="View">
            <button role="tab" aria-selected={mode === "criteria"} onclick={() => ((mode = "criteria"), (open = null))}>
                Criteria
            </button>
            <button
                role="tab"
                aria-selected={mode === "homes"}
                disabled={!job}
                onclick={() => ((mode = "homes"), (drawing = null))}
            >
                Homes
                {#if job}<span class="count num">{counts.match + counts.maybe}</span>{/if}
            </button>
        </div>

        <span class="spacer"></span>
        {#if search && draft}
            <HuntBar
                {search}
                {job}
                ready={draft.ready && !request}
                reading={!!request}
                onFind={findHomes}
                onStop={stopHunt}
                onWatchChange={(watch) => search && (search = { ...search, watch })}
                {toast}
            />
        {/if}
    </header>

    <div class="workspace">
        <PaneGroup direction="horizontal" autoSaveId="workspace-split">
            <Pane class="map-panel" defaultSize={60} minSize={30} aria-label="Map">
                <MapView
                    homes={mode === "homes" ? cards : []}
                    destinations={draft?.wishlist.destinations ?? []}
                    zones={draft?.wishlist.zones ?? []}
                    {reach}
                    selected={open}
                    {drawing}
                    fitKey={`${mode}:${verdicts.join()}:${savedOnly}`}
                    onSelect={openListing}
                    onCancelDraw={() => (drawing = null)}
                    onDrawn={(geometry) => {
                        const within = drawing?.within ?? null; // a part being cut out of a green area
                        drawing = null;
                        draft?.addDrawn(geometry, within);
                    }}
                />
                {#if draft && mode === "criteria" && !request}
                    <WhereBar {draft} bind:drawing {toast} />
                {/if}
            </Pane>

            <PaneResizer class="split-handle" aria-label="Resize the map and the panel" />

            <Pane
                class="side-panel"
                defaultSize={40}
                minSize={26}
                aria-label={mode === "criteria" ? "Criteria" : "Homes"}
            >
                {#if request}
                    <!-- the progress card above says what is happening; the criteria fill in when it is done -->
                {:else if !draft}
                    <div class="panel-view">
                        {#each [1, 2, 3, 4] as _}<div class="skeleton-card"></div>{/each}
                    </div>
                {:else}
                    {#key mode}
                        <div class="panel-view" in:fly={{ y: 8, duration: 220 }}>
                            {#if mode === "criteria"}
                                <CriteriaPanel {draft} />
                            {:else}
                                <HomesPanel
                                    searchId={id}
                                    {cards}
                                    {counts}
                                    bind:verdicts
                                    bind:savedOnly
                                    bind:sort
                                    {open}
                                    hunting={running}
                                    {blocked}
                                    onOpen={openListing}
                                    onClose={closeListing}
                                    onFeedback={feedback}
                                    onRaise={raise}
                                    {toast}
                                />
                            {/if}
                        </div>
                    {/key}
                {/if}
            </Pane>
        </PaneGroup>
    </div>
</div>
