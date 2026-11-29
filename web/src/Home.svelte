<script lang="ts">
    import { onMount } from "svelte";
    import { api, type Search, type ShortlistCard } from "./api";
    import ListingCard from "./ListingCard.svelte";

    let {
        searches,
        onOpenSearch,
        onOpenListing,
        onNew,
        onEdit,
        onChanged,
    }: {
        searches: Search[];
        onOpenSearch: (search: Search) => void;
        onOpenListing: (card: ShortlistCard) => void;
        onNew: () => void;
        onEdit: (search: Search) => void;
        onChanged: () => Promise<void>;
    } = $props();

    let shortlist = $state<ShortlistCard[]>([]);
    let busyId = $state<number | null>(null);

    let alerts = $derived(
        searches
            .flatMap((search) => search.notifications.map((alert) => ({ ...alert, searchName: search.name })))
            .sort((a, b) => b.created_at.localeCompare(a.created_at))
            .slice(0, 5),
    );
    let anyRunning = $derived(searches.some((search) => search.active_run_id !== null));

    async function loadShortlist() {
        shortlist = await api.shortlist();
    }

    onMount(() => {
        loadShortlist();
        // Keep run status fresh while anything is searching.
        const timer = setInterval(() => anyRunning && onChanged().then(loadShortlist), 4000);
        return () => clearInterval(timer);
    });

    async function searchNow(search: Search) {
        busyId = search.id;
        try {
            await api.startRun(search.id);
            await onChanged();
        } finally {
            busyId = null;
        }
    }

    async function toggleSaved(card: ShortlistCard, state: "saved" | "dismissed" | "none") {
        await api.feedback(card.search_id, card.key, state);
        await loadShortlist();
        await onChanged();
    }

    function ago(iso: string | null): string {
        if (!iso) return "Never searched";
        const minutes = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
        if (minutes < 1) return "Just now";
        if (minutes < 60) return `${minutes} min ago`;
        if (minutes < 1440) return `${Math.round(minutes / 60)} h ago`;
        return `${Math.round(minutes / 1440)} d ago`;
    }

    function runLabel(search: Search): string {
        if (search.active_run_id) return "Searching now…";
        const run = search.latest_run;
        if (!run) return "Not searched yet";
        if (run.status === "failed") return `Last search failed ${ago(run.finished_at)}`;
        if (run.status === "interrupted") return "Last search was interrupted";
        return `Searched ${ago(run.finished_at)}`;
    }
</script>

<div class="stack-lg">
    <div class="page-head">
        <div>
            <h1>Your searches</h1>
            <p class="muted">Everything you are looking for, in one place.</p>
        </div>
        <button class="btn primary" onclick={onNew}>New search</button>
    </div>

    {#if searches.length === 0}
        <div class="empty">
            <h2>Start your first search</h2>
            <p class="muted">
                Describe the flat you want in your own words and Flat Finder will look across the portals.
            </p>
            <button class="btn primary" onclick={onNew}>Describe what you want</button>
        </div>
    {:else}
        <div class="search-grid">
            {#each searches as search (search.id)}
                <article class="search-card">
                    <button class="search-open" onclick={() => onOpenSearch(search)} aria-label="Open {search.name}">
                        <h2>{search.name}</h2>
                        <p class="headline num">
                            {#if !search.criteria}
                                <span class="muted">Needs a few details</span>
                            {:else if search.counts.match}
                                <strong>{search.counts.match}</strong>
                                {search.counts.match === 1 ? "match" : "matches"}{#if search.counts.maybe}<span
                                        class="muted"
                                    >
                                        · {search.counts.maybe} maybe
                                    </span>{/if}
                            {:else if search.counts.maybe}
                                <span class="muted">No matches yet · {search.counts.maybe} maybe</span>
                            {:else}
                                <span class="muted">No results yet</span>
                            {/if}
                        </p>
                        <p class="small muted">
                            {#if search.watch}<span class="dot" aria-hidden="true"></span>Alerts on ·
                            {/if}{runLabel(search)}
                        </p>
                    </button>
                    <div class="search-foot">
                        <button
                            class="btn small"
                            onclick={() => searchNow(search)}
                            disabled={!search.criteria || search.active_run_id !== null || busyId === search.id}
                        >
                            {search.active_run_id ? "Searching…" : "Search now"}
                        </button>
                        <button class="btn quiet small" onclick={() => onEdit(search)} aria-label="Edit {search.name}">
                            Edit
                        </button>
                    </div>
                </article>
            {/each}
        </div>

        <section class="stack" aria-labelledby="shortlist">
            <div class="page-head">
                <h2 id="shortlist">Shortlist <span class="muted num">{shortlist.length}</span></h2>
            </div>
            {#if shortlist.length}
                <div class="grid">
                    {#each shortlist as card (card.search_id + card.key)}
                        <div class="stack tight">
                            <ListingCard
                                {card}
                                onOpen={() => onOpenListing(card)}
                                onFeedback={(_, state) => toggleSaved(card, state)}
                            />
                            <p class="small muted">From “{card.search_name}”</p>
                        </div>
                    {/each}
                </div>
            {:else}
                <div class="empty">
                    <p class="muted">Tap the heart on any listing to keep it here.</p>
                </div>
            {/if}
        </section>

        {#if alerts.length}
            <section class="stack" aria-labelledby="alerts">
                <h2 id="alerts">Recent alerts</h2>
                <ul class="alerts">
                    {#each alerts as alert (alert.id)}
                        <li>
                            <strong>{alert.message}</strong>
                            <span class="small muted">· {alert.searchName} · {ago(alert.created_at)}</span>
                        </li>
                    {/each}
                </ul>
            </section>
        {/if}
    {/if}
</div>
