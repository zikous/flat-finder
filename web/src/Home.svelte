<script lang="ts">
    import { onMount } from "svelte";
    import { api, ApiError, country, errorMessage, type Search } from "./api";
    import { availableCountries, selectCountry } from "./country.svelte";
    import { on } from "./live";
    import { reading, readBrief } from "./reading.svelte";

    let { toast }: { toast: (text: string, kind?: "info" | "good" | "bad") => void } = $props();

    let searches = $state<Search[] | null>(null);
    let prompt = $state("");
    let sending = $state(false);
    // Keep archived searches visible when their country provider is unavailable.
    let usable = $derived(searches?.filter((search) => search.compatible) ?? []);
    let others = $derived(searches?.filter((search) => !search.compatible) ?? []);
    const listFormat = (items: string[]) => new Intl.ListFormat(country.locale, { type: "conjunction" }).format(items);

    async function load() {
        try {
            searches = await api.searches();
        } catch (error) {
            toast(errorMessage(error), "bad");
        }
    }

    onMount(() => {
        load();
        const stops = [on("job.finished", load), on("alert.new", load)];
        return () => stops.forEach((stop) => stop());
    });

    // A request becomes a new search, opened at once: the assistant fills it in while the page is already up.
    async function send() {
        const request = prompt.trim();
        if (!request || sending) return;
        sending = true;
        try {
            const created = await api.createSearch();
            readBrief(created.id, request, async (error) => {
                toast(errorMessage(error), "bad");
                // A request for somewhere we don't search leaves nothing to show: drop the empty search.
                if (error instanceof ApiError && error.status === 422) {
                    await api.deleteSearch(created.id).catch(() => {});
                    if (location.hash === `#/search/${created.id}`) location.hash = "#/";
                }
            });
            location.hash = `#/search/${created.id}`;
        } catch (error) {
            toast(errorMessage(error), "bad");
            sending = false;
        }
    }

    async function create() {
        const search = await api.createSearch();
        location.hash = `#/search/${search.id}`;
    }

    async function remove(search: Search) {
        if (!confirm(`Delete “${search.name}” and its results?`)) return;
        try {
            await api.deleteSearch(search.id);
            searches = searches?.filter((item) => item.id !== search.id) ?? null;
            toast(`Deleted “${search.name}”`);
        } catch (error) {
            toast(errorMessage(error), "bad");
        }
    }

    function status(search: Search): { text: string; tone: "live" | "good" | "todo" | "" } {
        const job = search.hunt;
        if (reading[search.id]) return { text: "Reading your request…", tone: "live" };
        if (job?.status === "running" || job?.status === "queued") return { text: "Searching now", tone: "live" };
        if (!job)
            return search.ready ? { text: "Ready to search", tone: "good" } : { text: "Needs details", tone: "todo" };
        if (job.status === "failed") return { text: "Last search failed", tone: "todo" };
        const when = job.finished_at
            ? new Date(job.finished_at).toLocaleDateString(country.locale, { day: "numeric", month: "short" })
            : "";
        return { text: `Searched ${when}`, tone: "" };
    }
</script>

<div class="home">
    <section class="hero">
        <label>
            Search country
            <select value={country.code} disabled={sending} onchange={(e) => selectCountry(e.currentTarget.value)}>
                {#each availableCountries as option (option.code)}
                    <option value={option.code}>{option.name}</option>
                {/each}
            </select>
        </label>
        <h1>Find your next rental</h1>
        <p class="lead">
            Describe the place you want to rent in your own words. We search {listFormat(
                country.portals.map((portal) => portal.label),
            )} and check every home for you.
        </p>
        {#if country.coverage}<p>{country.coverage}</p>{/if}
        <form
            class="composer"
            onsubmit={(event) => {
                event.preventDefault();
                send();
            }}
        >
            <textarea
                rows="3"
                bind:value={prompt}
                placeholder={country.example_brief}
                aria-label="Describe the home you want"
                onkeydown={(event) => {
                    if (event.key === "Enter" && !event.shiftKey) {
                        event.preventDefault();
                        send();
                    }
                }}></textarea>
            <div class="composer-foot">
                <button type="button" class="btn ghost" onclick={create}>Set it up myself</button>
                <button class="btn primary" disabled={!prompt.trim() || sending}>
                    {#if sending}<span class="spinner light"></span>{/if}
                    Search
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6" /></svg>
                </button>
            </div>
        </form>
    </section>

    {#if searches === null}
        <div class="search-grid">
            {#each [1, 2] as _}<div class="skeleton-card"></div>{/each}
        </div>
    {:else if searches.length}
        {#if usable.length}
            <section class="saved">
                <h2>Your searches</h2>
                <ul class="search-grid">
                    {#each usable as search (search.id)}
                        {@render card(search)}
                    {/each}
                </ul>
            </section>
        {/if}
        {#if others.length}
            <section class="saved other-countries">
                <h2>Unavailable countries</h2>
                <p class="small muted">The provider for these saved searches is unavailable.</p>
                <ul class="search-grid">
                    {#each others as search (search.id)}
                        {@render card(search)}
                    {/each}
                </ul>
            </section>
        {/if}
    {/if}
</div>

{#snippet card(search: Search)}
    {@const state = status(search)}
    <li class="search-card" class:other={!search.compatible}>
        {#if search.compatible}
            <a class="card-link" href={`#/search/${search.id}`}>
                <span class="search-name">{search.name}</span>
            </a>
        {:else}
            <span class="card-link"><span class="search-name">{search.name}</span></span>
        {/if}
        <button
            class="icon-btn danger card-delete"
            aria-label={`Delete ${search.name}`}
            title="Delete"
            onclick={() => remove(search)}
        >
            <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3" />
            </svg>
        </button>
        <p class="summary small muted">{reading[search.id] ?? (search.summary || "No details yet")}</p>
        <div class="card-foot">
            <span class="status {state.tone}">
                {#if state.tone === "live"}<span class="spinner small"></span>{:else}<span class="dot"></span>{/if}
                {state.text}
            </span>
            <span class="tag">{search.country_name}</span>
            {#if search.compatible}
                <span class="counts small">
                    <span class="count match num" title="matches">{search.counts.match} matches</span>
                    <span class="count maybe num" title="maybe">{search.counts.maybe} maybe</span>
                    <span class="count reject num" title="refused">{search.counts.reject} refused</span>
                    {#if search.unseen_alerts}<span class="tag new">{search.unseen_alerts} new</span>{/if}
                    {#if search.watch}<span class="tag">Watching</span>{/if}
                </span>
            {/if}
        </div>
    </li>
{/snippet}
