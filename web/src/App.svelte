<script lang="ts">
    import { onMount } from "svelte";
    import { api, ApiError, errorMessage, type AssistantStatus, type Search, type ShortlistCard } from "./api";
    import Home from "./Home.svelte";
    import SearchBrief from "./SearchBrief.svelte";
    import Results from "./Results.svelte";
    import AssistantPicker from "./AssistantPicker.svelte";
    import EditSearch from "./EditSearch.svelte";

    let searches = $state<Search[]>([]);
    let currentId = $state<number | null>(null);
    let view = $state<"home" | "brief" | "results">("home");
    let openListingKey = $state<string | null>(null); // a listing to open straight away, from the shortlist
    let loading = $state(true);
    let error = $state("");
    let assistant = $state<AssistantStatus | null>(null);
    let editing = $state<Search | null>(null);

    let current = $derived(searches.find((search) => search.id === currentId) ?? null);

    async function refresh() {
        searches = await api.listSearches();
    }

    function goHome() {
        view = "home";
        openListingKey = null;
        refresh();
    }

    function openSearch(search: Search, listingKey: string | null = null) {
        currentId = search.id;
        openListingKey = listingKey;
        view = search.criteria ? "results" : "brief";
    }

    function openListing(card: ShortlistCard) {
        const search = searches.find((item) => item.id === card.search_id);
        if (search) openSearch(search, card.key);
    }

    async function newSearch() {
        try {
            const search = await api.createSearch();
            await refresh();
            openSearch(search);
        } catch (caught) {
            error = errorMessage(caught);
        }
    }

    async function startSearching(search: Search) {
        currentId = search.id;
        try {
            await api.startRun(search.id);
        } catch (caught) {
            error = errorMessage(caught);
        }
        await refresh();
        view = "results";
    }

    async function saveEdit(search: Search, searchNow: boolean) {
        editing = null;
        if (searchNow) await startSearching(search);
        else await refresh();
    }

    async function deleteEdited() {
        if (!editing || !confirm(`Delete “${editing.name}” and all its results?`)) return;
        await api.deleteSearch(editing.id);
        editing = null;
        goHome();
    }

    function rewriteEdited() {
        if (!editing) return;
        currentId = editing.id;
        editing = null;
        view = "brief";
    }

    onMount(async () => {
        try {
            await refresh();
        } catch (caught) {
            error = caught instanceof ApiError ? caught.message : "Could not reach the Flat Finder server.";
        } finally {
            loading = false;
        }
    });
</script>

<header class="topbar">
    <button class="brand" onclick={goHome} aria-label="Flat Finder home">Flat Finder</button>
    <nav class="row" aria-label="Main">
        {#if current && view !== "home"}<span class="crumb">{current.name}</span>{/if}
    </nav>
    <AssistantPicker bind:status={assistant} />
</header>

<main class="page">
    {#if error}<div class="notice error" role="alert">{error}</div>{/if}
    {#if assistant?.problem}
        <div class="notice warn">{assistant.problem}</div>
    {/if}

    {#if loading}
        <p class="muted">Loading…</p>
    {:else if view === "home" || !current}
        <Home
            {searches}
            onOpenSearch={openSearch}
            onOpenListing={openListing}
            onNew={newSearch}
            onEdit={(search) => (editing = search)}
            onChanged={refresh}
        />
    {:else}
        {#key current.id + view}
            {#if view === "brief"}
                <SearchBrief search={current} onReady={startSearching} />
            {:else}
                <Results
                    search={current}
                    initialKey={openListingKey}
                    onChanged={refresh}
                    onEdit={() => (editing = current)}
                    onHome={goHome}
                />
            {/if}
        {/key}
    {/if}
</main>

{#if editing}
    <EditSearch
        search={editing}
        onClose={() => (editing = null)}
        onSaved={saveEdit}
        onRewrite={rewriteEdited}
        onDelete={deleteEdited}
    />
{/if}
