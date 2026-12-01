<script lang="ts">
    import { onMount } from "svelte";
    import { api, errorMessage, type Search } from "./api";
    import { on } from "./live";

    let { toast }: { toast: (text: string, kind?: "info" | "good" | "bad") => void } = $props();

    let searches = $state<Search[] | null>(null);
    let renaming = $state<number | null>(null);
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

    async function rename(search: Search) {
        renaming = null;
        if (newName.trim() && newName !== search.name) {
            await api.changeSearch(search.id, { name: newName.trim() });
            await load();
        }
    }

    async function remove(search: Search) {
        if (!confirm(`Delete “${search.name}” and its results?`)) return;
        await api.deleteSearch(search.id);
        await load();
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
    <div class="row between">
        <div>
            <h1>Your searches</h1>
            <p class="muted">
                Describe a home in your own words. Flat Finder searches the portals and checks every listing for you.
            </p>
        </div>
        <button class="btn primary" onclick={create}>New search</button>
    </div>

    {#if searches === null}
        <p class="muted">Loading…</p>
    {:else if searches.length === 0}
        <div class="empty">
            <h2>No searches yet</h2>
            <p class="muted">
                Start with something like “up to £2,000 a month, 30 minutes from my office, with a balcony”.
            </p>
            <button class="btn primary" onclick={create}>Start a search</button>
        </div>
    {:else}
        <ul class="search-list">
            {#each searches as search (search.id)}
                <li class="search-card">
                    <div class="grow">
                        {#if renaming === search.id}
                            <input
                                class="rename"
                                bind:value={newName}
                                onblur={() => rename(search)}
                                onkeydown={(e) => e.key === "Enter" && rename(search)}
                                aria-label="Search name"
                            />
                        {:else}
                            <a class="title" href={`#/search/${search.id}`}>{search.name}</a>
                        {/if}
                        {#if search.summary}<p class="muted small">{search.summary}</p>{/if}
                        <p class="small">
                            <span class="pill match">{search.counts.match} matches</span>
                            <span class="pill maybe">{search.counts.maybe} maybe</span>
                            {#if search.unseen_alerts}<span class="pill alert">{search.unseen_alerts} new</span>{/if}
                            {#if search.watch}<span class="pill">
                                    Watched every {search.watch.interval_minutes} min
                                </span>{/if}
                            <span class="muted">{lastHunt(search)}</span>
                        </p>
                    </div>
                    <div class="row">
                        <a class="btn" href={`#/search/${search.id}`}>Open</a>
                        <button
                            class="btn quiet"
                            onclick={() => {
                                renaming = search.id;
                                newName = search.name;
                            }}
                        >
                            Rename
                        </button>
                        <button class="btn quiet danger" onclick={() => remove(search)}>Delete</button>
                    </div>
                </li>
            {/each}
        </ul>
    {/if}
</div>
