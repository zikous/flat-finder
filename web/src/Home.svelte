<script lang="ts">
    import { onMount } from "svelte";
    import { api, errorMessage, type Search } from "./api";
    import { on } from "./live";

    let { toast }: { toast: (text: string, kind?: "info" | "good" | "bad") => void } = $props();

    let searches = $state<Search[] | null>(null);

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

    let prompt = $state("");
    let reading = $state<Record<number, string>>({}); // searches the assistant is still filling: id -> request

    // A request becomes a new search at once; the assistant fills it in the background. The box clears, so the
    // next request can be sent straight away. Each search then waits for the renter to check and confirm it.
    async function send() {
        const request = prompt.trim();
        if (!request) return;
        prompt = "";
        try {
            const created = await api.createSearch();
            reading[created.id] = request;
            searches = [created, ...(searches ?? [])];
            const filled = await api.readBrief(created.id, request);
            searches = searches?.map((item) => (item.id === filled.id ? filled : item)) ?? null;
        } catch (error) {
            toast(errorMessage(error), "bad");
            await load();
        } finally {
            for (const [id, text] of Object.entries(reading)) if (text === request) delete reading[Number(id)];
        }
    }

    const needed = (search: Search) => search.questions.filter((question) => question.blocking).length;

    async function create() {
        const search = await api.createSearch();
        location.hash = `#/search/${search.id}`;
    }

    function lastHunt(search: Search): string {
        const job = search.hunt;
        if (!job) return "";
        if (job.status === "running" || job.status === "queued") return "Hunting now…";
        if (job.status === "failed") return "Last hunt failed";
        const when = job.finished_at
            ? new Date(job.finished_at).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" })
            : "";
        return `Last hunt ${when}`;
    }
</script>

<div class="page narrow stack">
    <form
        class="express"
        onsubmit={(event) => {
            event.preventDefault();
            send();
        }}
    >
        <h1>What home are you looking for?</h1>
        <textarea
            rows="3"
            bind:value={prompt}
            placeholder="e.g. Up to £2,000 a month, 1 bedroom, under 30 minutes by public transport to King's Cross, with a balcony"
            aria-label="Describe the home you want"
            onkeydown={(event) => {
                if (event.key === "Enter" && !event.shiftKey) {
                    event.preventDefault();
                    send();
                }
            }}></textarea>
        <div class="row between wrap">
            <button class="btn primary" disabled={!prompt.trim()}>Send</button>
            <button type="button" class="btn quiet" onclick={create}>Set it up myself</button>
        </div>
    </form>

    {#if searches?.length}<h2>Your searches</h2>{/if}
    {#if searches === null}
        <p class="muted">Loading…</p>
    {:else if searches.length}
        <ul class="search-list">
            {#each searches as search (search.id)}
                <li class="search-card">
                    <!-- The whole card opens the search: its title link covers the card. -->
                    <div class="row between">
                        <a class="title card-link" href={`#/search/${search.id}`}>{search.name}</a>
                        <div class="card-actions row">
                            <button class="btn compact danger" onclick={() => remove(search)}>Delete</button>
                        </div>
                    </div>
                    {#if reading[search.id]}
                        <p class="request small"><span class="spinner"></span> Reading “{reading[search.id]}”…</p>
                    {:else}
                        {#if search.summary}<p class="muted small">{search.summary}</p>{/if}
                        {#if !search.hunt}
                            <p class="next-step small {search.ready ? 'ok' : 'todo'}">
                                {search.ready
                                    ? "Ready: check it and confirm →"
                                    : `${needed(search) || "A few"} important question${needed(search) === 1 ? "" : "s"} to answer →`}
                            </p>
                        {/if}
                    {/if}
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
                </li>
            {/each}
        </ul>
    {/if}
</div>
