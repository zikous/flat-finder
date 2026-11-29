<script lang="ts">
    import { Popover, Tabs } from "bits-ui";
    import { onMount } from "svelte";
    import { api, errorMessage, type Progress, type ResultCard, type Run, type Search } from "./api";
    import ListingCard, { portalName } from "./ListingCard.svelte";
    import ListingDetail from "./ListingDetail.svelte";

    let {
        search,
        initialKey = null,
        onChanged,
        onEdit,
        onHome,
    }: {
        search: Search;
        initialKey?: string | null;
        onChanged: () => Promise<void>;
        onEdit: () => void;
        onHome: () => void;
    } = $props();

    // App.svelte re-creates this component for each search, so starting from the first value is intended.
    /* svelte-ignore state_referenced_locally */
    let cards = $state<ResultCard[]>([]);
    let loaded = $state(false);
    /* svelte-ignore state_referenced_locally */
    let run = $state<Run | null>(search.latest_run);
    let error = $state("");

    // Filters and sorting. They live here, so closing the detail panel leaves them untouched.
    let show = $state<"match" | "maybe" | "reject">("match");
    let sort = $state("best");
    let savedOnly = $state(false);
    let maxPrice = $state<number | null>(null);
    let minBeds = $state<number | null>(null);

    // A listing opened from the shortlist on the home screen starts with its details showing.
    /* svelte-ignore state_referenced_locally */
    let openKey = $state<string | null>(initialKey);
    let trigger = $state<HTMLElement | null>(null);
    let scrollBefore = 0;

    // Watch form.
    /* svelte-ignore state_referenced_locally */
    let watchInterval = $state(search.watch?.interval_minutes ?? 60);
    /* svelte-ignore state_referenced_locally */
    let watchStart = $state(search.watch?.active_start ?? "");
    /* svelte-ignore state_referenced_locally */
    let watchEnd = $state(search.watch?.active_end ?? "");

    let running = $derived(run?.status === "running");
    let criteria = $derived(search.criteria);
    // The search name already says the area and budget, so only add what it leaves out.
    let extras = $derived.by(() => {
        if (!criteria) return "";
        const bits: string[] = [];
        if (criteria.min_bedrooms !== null) bits.push(`${criteria.min_bedrooms}+ bedrooms`);
        for (const item of criteria.must_haves) bits.push(`needs ${item}`);
        for (const item of criteria.preferences)
            bits.push(item.strength === "must" ? `needs ${item.text}` : `ideally ${item.text}`);
        return bits.join(" · ");
    });

    let visible = $derived.by(() => {
        const list = cards.filter(
            (card) =>
                card.verdict === show &&
                card.state !== "dismissed" &&
                (!savedOnly || card.state === "saved") &&
                (maxPrice === null || card.price_pcm <= maxPrice) &&
                (minBeds === null || (card.bedrooms ?? 0) >= minBeds),
        );
        const order: Record<string, (a: ResultCard, b: ResultCard) => number> = {
            best: (a, b) => b.score - a.score,
            cheapest: (a, b) => a.price_pcm - b.price_pcm,
            priciest: (a, b) => b.price_pcm - a.price_pcm,
            newest: (a, b) => (b.added ?? b.first_seen).localeCompare(a.added ?? a.first_seen),
            nearest: (a, b) => (a.distance_km ?? 999) - (b.distance_km ?? 999),
        };
        return list.sort(order[sort]);
    });

    const countOf = (verdict: string) =>
        cards.filter((card) => card.verdict === verdict && card.state !== "dismissed").length;
    let matchCount = $derived(countOf("match"));
    let maybeCount = $derived(countOf("maybe"));
    let rejectCount = $derived(countOf("reject"));
    let filtersActive = $derived(maxPrice !== null || minBeds !== null || savedOnly);

    let progress = $derived<Progress | null>(run?.progress ?? null);
    let percent = $derived(
        progress && progress.to_evaluate ? Math.round((progress.evaluated / progress.to_evaluate) * 100) : 0,
    );
    let failedSources = $derived(
        Object.entries(progress?.sources ?? {}).filter(
            ([, state]) => state.status === "blocked" || state.status === "broken",
        ),
    );
    let failedNames = $derived(failedSources.map(([name]) => portalName(name)).join(", "));
    let failedDetails = $derived(
        failedSources.map(([name, state]) => `${portalName(name)}: ${state.message}`).join("\n"),
    );
    let stageText = $derived(
        progress?.stage === "scanning"
            ? `Searching ${Object.keys(progress.sources).map(portalName).join(", ")}… ${Object.values(progress.sources).reduce((sum, state) => sum + state.count, 0)} found`
            : progress?.stage === "saving"
              ? "Saving listings…"
              : `Checking listings… ${progress?.evaluated ?? 0} of ${progress?.to_evaluate ?? 0}`,
    );

    async function loadResults() {
        try {
            cards = await api.results(search.id);
            if (!loaded) {
                // First load: land on the first tab that has something in it.
                const first = (["match", "maybe", "reject"] as const).find((verdict) => countOf(verdict) > 0);
                if (first) show = first;
            }
            loaded = true;
        } catch (caught) {
            error = errorMessage(caught);
        }
    }

    // ---- live updates -------------------------------------------------

    let reloadTimer: ReturnType<typeof setTimeout> | undefined;

    function scheduleReload() {
        clearTimeout(reloadTimer);
        reloadTimer = setTimeout(loadResults, 800);
    }

    onMount(() => {
        loadResults();
        const events = new EventSource(api.eventsUrl(search.id));
        events.onmessage = async (message) => {
            const event = JSON.parse(message.data);
            if (event.type === "progress") {
                run = { ...(run ?? ({} as Run)), id: event.run_id, status: "running", progress: event.progress };
            } else if (event.type === "results_changed") {
                scheduleReload();
            } else if (event.type === "finished") {
                run = await api.getRun(event.run_id);
                await loadResults();
                await onChanged();
            }
        };
        return () => {
            events.close();
            clearTimeout(reloadTimer);
        };
    });

    // ---- actions ------------------------------------------------------

    async function searchNow() {
        error = "";
        try {
            const started = await api.startRun(search.id);
            run = await api.getRun(started.run_id);
        } catch (caught) {
            error = errorMessage(caught);
        }
    }

    async function stopRun() {
        await api.cancelRun(search.id);
    }

    async function clearResults() {
        if (!confirm("Clear all results for this search? Saved and dismissed choices for these listings are kept."))
            return;
        try {
            await api.clearResults(search.id);
            await loadResults();
            await onChanged();
        } catch (caught) {
            error = errorMessage(caught);
        }
    }

    async function setCardState(card: ResultCard, state: "saved" | "dismissed" | "none") {
        await api.feedback(search.id, card.key, state);
        card.state = state;
    }

    function open(card: ResultCard, element: HTMLElement) {
        trigger = element;
        scrollBefore = window.scrollY;
        openKey = card.key;
    }

    function close() {
        openKey = null;
        // The dialog returns focus to the card; we also put the page back where it was.
        requestAnimationFrame(() => window.scrollTo({ top: scrollBefore }));
    }

    function onDetailFeedback(key: string, state: string) {
        const card = cards.find((item) => item.key === key);
        if (card) card.state = state as ResultCard["state"];
    }

    async function startWatch() {
        try {
            await api.startWatch(search.id, watchInterval, watchStart || null, watchEnd || null);
            await onChanged();
        } catch (caught) {
            error = errorMessage(caught);
        }
    }

    async function stopWatch() {
        await api.stopWatch(search.id);
        await onChanged();
    }

    function describeInterval(minutes: number): string {
        return minutes % 60 === 0 ? `${minutes / 60} h` : `${minutes} min`;
    }

    function when(iso: string | null): string {
        return iso
            ? new Date(iso).toLocaleString("en-GB", {
                  day: "numeric",
                  month: "short",
                  hour: "2-digit",
                  minute: "2-digit",
              })
            : "";
    }
</script>

<div class="stack-lg">
    <div class="page-head">
        <div class="stack tight">
            <button class="btn quiet back" onclick={onHome}>← All searches</button>
            <h1>{search.name}</h1>
            {#if extras}<p class="muted">{extras}</p>{/if}
        </div>
        <div class="row">
            {#if running}
                <button class="btn" onclick={stopRun}>Stop</button>
            {:else}
                <button class="btn primary" onclick={searchNow}>Search now</button>
            {/if}

            <Popover.Root>
                <Popover.Trigger
                    class="btn"
                    aria-label={search.watch ? "Watching: change alerts" : "Get alerts for this search"}
                >
                    {#if search.watch}<span class="dot" aria-hidden="true"></span>{/if}Alerts
                </Popover.Trigger>
                <Popover.Portal>
                    <Popover.Content class="popover" sideOffset={8} align="end">
                        <p><strong>Get alerts for this search</strong></p>
                        <p class="small muted">
                            Flat Finder re-runs this search in the background. New matches and price drops show up here
                            as an alert.
                        </p>
                        <div>
                            <label for="interval">Check every</label>
                            <select id="interval" bind:value={watchInterval}>
                                {#each [15, 30, 60, 180, 360, 720] as minutes}<option value={minutes}>
                                        {describeInterval(minutes)}
                                    </option>{/each}
                            </select>
                        </div>
                        <details>
                            <summary class="small">Only at certain hours</summary>
                            <div class="filters" style="margin-top: var(--space-2)">
                                <div>
                                    <label for="from">From</label><input
                                        id="from"
                                        type="time"
                                        bind:value={watchStart}
                                    />
                                </div>
                                <div>
                                    <label for="to">Until</label><input id="to" type="time" bind:value={watchEnd} />
                                </div>
                            </div>
                        </details>
                        <div class="row">
                            <button class="btn primary" onclick={startWatch} disabled={!!watchStart !== !!watchEnd}>
                                {search.watch ? "Update" : "Turn on alerts"}
                            </button>
                            {#if search.watch}<button class="btn" onclick={stopWatch}>Turn off</button>{/if}
                        </div>
                        {#if search.watch}
                            <p class="small muted">Next check {when(search.watch.next_run)}.</p>
                        {/if}
                    </Popover.Content>
                </Popover.Portal>
            </Popover.Root>

            <Popover.Root>
                <Popover.Trigger class="btn" aria-label="More actions">⋯</Popover.Trigger>
                <Popover.Portal>
                    <Popover.Content class="popover menu" sideOffset={8} align="end">
                        <button class="menu-item" onclick={onEdit}>Edit search</button>
                        <button class="menu-item danger" onclick={clearResults} disabled={running || !cards.length}>
                            Clear results
                        </button>
                    </Popover.Content>
                </Popover.Portal>
            </Popover.Root>
        </div>
    </div>

    {#if error}<div class="notice error" role="alert">{error}</div>{/if}

    {#if running && progress}
        <div class="notice run" role="status" aria-live="polite">
            <span>{stageText}</span>
            {#if progress.stage === "scoring" && progress.to_evaluate}
                <div class="progressbar" aria-hidden="true"><div style="width: {percent}%"></div></div>
            {:else}
                <div class="progressbar indeterminate" aria-hidden="true"><div></div></div>
            {/if}
        </div>
    {:else if run?.status === "interrupted"}
        <div class="notice warn">
            The last search was interrupted when the server stopped. Search again to finish it.
        </div>
    {:else if run?.status === "failed"}
        <div class="notice error">The last search failed{run.error ? `: ${run.error}` : "."}</div>
    {/if}

    {#if failedSources.length || progress?.warnings?.length}
        <div class="notice warn" role="status" title={failedDetails}>
            {#if failedSources.length}
                {failedNames} couldn't be searched this time; the rest were.
            {/if}
            {#each progress?.warnings ?? [] as warning}<span> {warning}.</span>{/each}
        </div>
    {/if}

    <div class="controlbar">
        <Tabs.Root bind:value={show}>
            <Tabs.List class="tabs" aria-label="Which listings to show">
                <Tabs.Trigger class="tab" value="match">
                    Matches <span class="count num">{matchCount}</span>
                </Tabs.Trigger>
                <Tabs.Trigger class="tab" value="maybe">
                    Maybes <span class="count num">{maybeCount}</span>
                </Tabs.Trigger>
                <Tabs.Trigger class="tab" value="reject">
                    Rejected <span class="count num">{rejectCount}</span>
                </Tabs.Trigger>
            </Tabs.List>
        </Tabs.Root>

        <Popover.Root>
            <Popover.Trigger class="btn">
                Sort &amp; filter{#if filtersActive}<span class="dot" aria-hidden="true"></span>{/if}
            </Popover.Trigger>
            <Popover.Portal>
                <Popover.Content class="popover" sideOffset={8} align="end">
                    <div>
                        <label for="sort">Sort by</label>
                        <select id="sort" bind:value={sort}>
                            <option value="best">Best match</option>
                            <option value="cheapest">Rent, low to high</option>
                            <option value="priciest">Rent, high to low</option>
                            <option value="newest">Newest</option>
                            <option value="nearest">Nearest</option>
                        </select>
                    </div>
                    <div class="filters">
                        <div>
                            <label for="maxprice">Max rent (£)</label><input
                                id="maxprice"
                                type="number"
                                min="0"
                                step="50"
                                bind:value={maxPrice}
                            />
                        </div>
                        <div>
                            <label for="minbeds">Min bedrooms</label><input
                                id="minbeds"
                                type="number"
                                min="0"
                                max="10"
                                bind:value={minBeds}
                            />
                        </div>
                    </div>
                    <label class="check"><input type="checkbox" bind:checked={savedOnly} /> Saved only</label>
                    {#if filtersActive}
                        <button
                            class="btn"
                            onclick={() => {
                                maxPrice = null;
                                minBeds = null;
                                savedOnly = false;
                            }}
                        >
                            Clear filters
                        </button>
                    {/if}
                </Popover.Content>
            </Popover.Portal>
        </Popover.Root>
    </div>

    {#if !loaded}
        <div class="grid" aria-hidden="true">
            {#each [1, 2, 3, 4, 5, 6] as n (n)}
                <div class="card">
                    <div class="skeleton photo"></div>
                    <div class="card-body">
                        <div class="skeleton" style="height: 1.6rem; width: 45%"></div>
                        <div class="skeleton" style="height: 1rem"></div>
                        <div class="skeleton" style="height: 1rem; width: 70%"></div>
                    </div>
                </div>
            {/each}
        </div>
    {:else if visible.length}
        <div class="grid">
            {#each visible as card (card.key)}
                <ListingCard {card} selected={card.key === openKey} onOpen={open} onFeedback={setCardState} />
            {/each}
        </div>
    {:else if running}
        <p class="muted">Results appear here as they are checked.</p>
    {:else if !cards.length}
        <div class="empty">
            <h2>Nothing yet</h2>
            <p class="muted">Search the portals for flats that fit what you described.</p>
            <button class="btn primary" onclick={searchNow}>Search now</button>
        </div>
    {:else}
        <div class="empty">
            <h2>
                {filtersActive ? "Nothing fits those filters" : show === "match" ? "No matches yet" : "Nothing here"}
            </h2>
            <p class="muted">
                {#if filtersActive}
                    Clear the filters to see everything in this tab.
                {:else if show === "match" && maybeCount}
                    {maybeCount}
                    {maybeCount === 1 ? "flat is" : "flats are"} close. Have a look at the maybes, or loosen what you're looking
                    for.
                {:else}
                    Try a higher budget or a wider area.
                {/if}
            </p>
            <div class="row">
                {#if show === "match" && maybeCount && !filtersActive}<button
                        class="btn primary"
                        onclick={() => (show = "maybe")}
                    >
                        See maybes
                    </button>{/if}
                <button class="btn" onclick={onEdit}>Edit search</button>
            </div>
        </div>
    {/if}
</div>

{#if openKey}
    <ListingDetail
        searchId={search.id}
        listingKey={openKey}
        returnFocusTo={trigger}
        onClose={close}
        onFeedback={onDetailFeedback}
    />
{/if}
