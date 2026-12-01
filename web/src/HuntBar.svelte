<script lang="ts">
    import { api, errorMessage, type Job, type Search } from "./api";

    let {
        search,
        job,
        toast,
        onStarted,
    }: {
        search: Search;
        job: Job | null;
        toast: (text: string, kind?: "info" | "good" | "bad") => void;
        onStarted: (job: Job) => void;
    } = $props();

    let running = $derived(job?.status === "running" || job?.status === "queued");
    let progress = $derived(job?.progress ?? {});
    let portals = $derived(Object.entries(progress.portals ?? {}));
    let checked = $derived(progress.checked);
    let share = $derived(
        checked && checked.seen
            ? Math.round(((checked.finished + checked.rejected + checked.skipped) / checked.seen) * 100)
            : 0,
    );

    const STAGES = {
        areas: "Finding the areas to search",
        scanning: "Searching the portals",
        checking: "Checking listings",
        done: "Finishing",
    };
    const INTERVALS = [
        { label: "Not watched", minutes: 0 },
        { label: "Every 30 min", minutes: 30 },
        { label: "Every hour", minutes: 60 },
        { label: "Every 3 hours", minutes: 180 },
        { label: "Once a day", minutes: 1440 },
    ];

    async function start() {
        try {
            onStarted(await api.startHunt(search.id));
        } catch (error) {
            toast(errorMessage(error), "bad");
        }
    }

    async function setWatch(minutes: number) {
        try {
            if (minutes) await api.watch(search.id, minutes);
            else await api.unwatch(search.id);
            toast(minutes ? "Watching: you'll get alerts for new matches and price drops" : "Stopped watching");
        } catch (error) {
            toast(errorMessage(error), "bad");
        }
    }

    function eta(seconds: number | null | undefined) {
        if (!seconds) return "";
        return seconds < 90 ? `about ${seconds}s left` : `about ${Math.round(seconds / 60)} min left`;
    }

    const when = (iso: string | null) =>
        iso ? new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" }) : "";
</script>

<section class="hunt-bar" aria-live="polite">
    {#if running}
        <div class="row between">
            <strong>{STAGES[progress.stage ?? "areas"]}…</strong>
            <span class="small muted">{eta(progress.eta_seconds)}</span>
            <button class="btn quiet" onclick={() => api.cancelHunt(search.id)}>Stop</button>
        </div>
        <div class="progressbar" class:indeterminate={progress.stage !== "checking"}>
            <div style="width: {progress.stage === 'checking' ? share : 100}%"></div>
        </div>
        <div class="row wrap small">
            {#each portals as [name, portal] (name)}
                <span
                    class="pill"
                    class:alert={portal.status === "blocked" || portal.status === "problem"}
                    title={portal.message}
                >
                    {portal.label}: {portal.found} found{portal.status === "blocked" ? " (blocked)" : ""}
                </span>
            {/each}
            {#if progress.facts}
                <span class="muted">
                    placed {progress.facts.placed} · journeys {progress.facts.trips} · pages read {progress.facts
                        .opened} · photos & text checked {progress.facts.read}
                </span>
            {/if}
        </div>
        {#if progress.assistant_problem}
            <p class="small warn-text">
                The assistant is unavailable, so wishes are not being checked: {progress.assistant_problem}
            </p>
        {/if}
    {:else}
        <div class="row between wrap">
            <div class="row">
                <button class="btn primary" onclick={start} disabled={!search.ready}>
                    {job ? "Hunt again" : "Hunt now"}
                </button>
                <span class="small muted">
                    {#if !search.ready}
                        Answer the questions marked “Needed to search” first.
                    {:else if job?.status === "done"}
                        Last hunt {when(job.finished_at)}: {job.result?.seen ?? 0} listings seen.
                    {:else if job?.status === "failed"}
                        The last hunt failed: {job.error}
                    {:else if job?.status === "cancelled"}
                        The last hunt was stopped.
                    {/if}
                </span>
            </div>
            <label class="inline small">
                <span class="sr-only">Watch</span>
                <select
                    value={search.watch?.interval_minutes ?? 0}
                    onchange={(e) => setWatch(Number(e.currentTarget.value))}
                    disabled={!search.ready}
                >
                    {#each INTERVALS as option}<option value={option.minutes}>{option.label}</option>{/each}
                </select>
            </label>
        </div>
        {#if job?.result?.portals}
            <div class="row wrap small">
                {#each Object.entries(job.result.portals) as [name, portal] (name)}
                    {#if (portal as any).status !== "done"}
                        <span class="pill alert" title={(portal as any).message}>
                            {(portal as any).label}: {(portal as any).message || (portal as any).status}
                        </span>
                    {/if}
                {/each}
            </div>
        {/if}
    {/if}
</section>
