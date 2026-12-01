<script lang="ts">
    import { onMount, tick } from "svelte";
    import { api, errorMessage, type Search } from "./api";
    import { on } from "./live";

    let { toast }: { toast: (text: string, kind?: "info" | "good" | "bad") => void } = $props();

    let searches = $state<Search[] | null>(null);
    let renaming = $state<number | null>(null);
    let saving = $state(false);
    let nameInput = $state<HTMLInputElement>();
    let pencil: HTMLButtonElement;
    let newName = $state("");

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

    async function create() {
        const search = await api.createSearch();
        location.hash = `#/search/${search.id}`;
    }

    async function startRename(search: Search, trigger: HTMLButtonElement) {
        pencil = trigger;
        newName = search.name;
        renaming = search.id;
        await tick();
        nameInput?.select();
    }

    async function finishRename() {
        renaming = null;
        await tick();
        pencil.focus();
    }

    async function rename(search: Search) {
        const name = newName.trim();
        if (!name || saving) return;
        saving = true;
        try {
            if (name !== search.name) {
                const updated = await api.changeSearch(search.id, { name });
                searches = searches?.map((item) => (item.id === search.id ? updated : item)) ?? null;
            }
            saving = false;
            await finishRename();
        } catch (error) {
            toast(errorMessage(error), "bad");
            saving = false;
        }
    }

    function lastHunt(search: Search): string {
        const job = search.hunt;
        if (!job) return search.ready ? "Not hunted yet" : "Needs a few answers before it can hunt";
        if (job.status === "running" || job.status === "queued") return "Hunting now…";
        if (job.status === "failed") return "Last hunt failed";
        const when = job.finished_at
            ? new Date(job.finished_at).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" })
            : "";
        return `Last hunt ${when}`;
    }
</script>

<div class="page narrow stack">
    <div class="home-heading">
        <h1>Your searches</h1>
        <button class="btn primary" onclick={create}>New search</button>
        <p class="muted">
            Describe a home in your own words. Flat Finder searches the portals and checks every listing for you.
        </p>
    </div>

    {#if searches === null}
        <p class="muted">Loading…</p>
    {:else if searches.length === 0}
        <div class="empty">
            <h2>No searches yet</h2>
        </div>
    {:else}
        <ul class="search-list">
            {#each searches as search (search.id)}
                <li class="search-card">
                    <div class="grow">
                        <div class="row search-name">
                            <a class="title" hidden={renaming === search.id} href={`#/search/${search.id}`}>
                                {search.name}
                            </a>
                            <button
                                class="rename-pencil"
                                hidden={renaming === search.id}
                                disabled={saving}
                                aria-label={`Rename ${search.name}`}
                                title="Rename search"
                                onclick={(event) => startRename(search, event.currentTarget)}
                            >
                                ✎
                            </button>
                            {#if renaming === search.id}
                                <form
                                    class="row wrap"
                                    onsubmit={(e) => {
                                        e.preventDefault();
                                        rename(search);
                                    }}
                                >
                                    <input
                                        bind:this={nameInput}
                                        bind:value={newName}
                                        disabled={saving}
                                        aria-label="Search name"
                                        onkeydown={(e) => {
                                            if (e.key === "Escape") finishRename();
                                        }}
                                    />
                                    <button class="btn" disabled={saving || !newName.trim()}>Save</button>
                                    <button type="button" class="btn quiet" disabled={saving} onclick={finishRename}>
                                        Cancel
                                    </button>
                                </form>
                            {/if}
                        </div>
                        {#if search.summary}<p class="muted small">{search.summary}</p>{/if}
                        <p class="small">
                            <span class="pill match">{search.counts.match} matches</span>
                            <span class="pill maybe">{search.counts.maybe} maybe</span>
                            <span class="pill reject">{search.counts.reject} refused</span>
                            {#if search.unseen_alerts}<span class="pill alert">{search.unseen_alerts} new</span>{/if}
                            {#if search.watch}<span class="pill">
                                    Watched every {search.watch.interval_minutes} min
                                </span>{/if}
                            <span class="muted">{lastHunt(search)}</span>
                        </p>
                    </div>
                    <div class="row wrap">
                        <a class="btn" href={`#/search/${search.id}`}>Open</a>
                        <a class="btn" href={`#/search/${search.id}/edit`}>Edit</a>
                    </div>
                </li>
            {/each}
        </ul>
    {/if}
</div>
