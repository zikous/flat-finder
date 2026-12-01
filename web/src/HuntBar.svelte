<script lang="ts">
    import { Popover } from "bits-ui";
    import { api, errorMessage, type Job, type Search, type Watch } from "./api";

    let {
        search,
        job,
        toast,
        onStarted,
        onWatchChange,
    }: {
        search: Search;
        job: Job | null;
        toast: (text: string, kind?: "info" | "good" | "bad") => void;
        onStarted: (job: Job) => void;
        onWatchChange: (watch: Watch | null) => void;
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
        { label: "Off", minutes: 0 },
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

    let savingWatch = $state(false);
    async function setWatch(select: HTMLSelectElement) {
        const minutes = Number(select.value);
        savingWatch = true;
        try {
            if (minutes) onWatchChange(await api.watch(search.id, minutes));
            else {
                await api.unwatch(search.id);
                onWatchChange(null);
            }
            toast(minutes ? "Automatic checks enabled" : "Automatic checks turned off");
        } catch (error) {
            select.value = String(search.watch?.interval_minutes ?? 0);
            toast(errorMessage(error), "bad");
        } finally {
            savingWatch = false;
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
    <div class="row hunt-controls">
        {#if running}
            <strong class="hunt-stage">{STAGES[progress.stage ?? "areas"]}…</strong>
            <button class="btn" onclick={() => api.cancelHunt(search.id)}>Stop</button>
        {:else}
            <button class="btn primary" onclick={start} disabled={!search.ready}>
                {job ? "Hunt again" : "Hunt now"}
            </button>
        {/if}
        <Popover.Root>
            <Popover.Trigger class="btn quiet" aria-label="Hunt details" title="Hunt details">Details</Popover.Trigger>
            <Popover.Portal>
                <Popover.Content class="popover stack" align="end" sideOffset={6}>
                    <h3>Hunt details</h3>
                    {#if running}
                        <p>{STAGES[progress.stage ?? "areas"]}… {eta(progress.eta_seconds)}</p>
                        <div class="row wrap small">
                            {#each portals as [name, portal] (name)}
                                <span
                                    class="pill"
                                    class:alert={portal.status === "blocked" || portal.status === "problem"}
                                    title={portal.message}
                                >
                                    {portal.label}: {portal.found} found{portal.status === "blocked"
                                        ? " (blocked)"
                                        : ""}
                                </span>
                            {/each}
                            {#if progress.facts}
                                <span class="muted">
                                    placed {progress.facts.placed} · journeys {progress.facts.trips} · pages read {progress
                                        .facts.opened} · photos & text checked {progress.facts.read}
                                </span>
                            {/if}
                        </div>
                        {#if progress.assistant_problem}
                            <p class="small warn-text">
                                The assistant is unavailable, so wishes are not being checked: {progress.assistant_problem}
                            </p>
                        {/if}
                    {:else}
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
                </Popover.Content>
            </Popover.Portal>
        </Popover.Root>
        <Popover.Root>
            <Popover.Trigger class="btn watch-trigger" aria-label="Watch settings">
                {search.watch ? "Watching" : "Watch"} <span aria-hidden="true">▾</span>
            </Popover.Trigger>
            <Popover.Portal>
                <Popover.Content class="popover stack" align="end" sideOffset={6}>
                    <label class="watch-frequency">
                        Automatic checks
                        <select
                            value={search.watch?.interval_minutes ?? 0}
                            onchange={(e) => setWatch(e.currentTarget)}
                            disabled={savingWatch || !search.ready}
                        >
                            {#each INTERVALS as option}<option value={option.minutes}>{option.label}</option>{/each}
                        </select>
                    </label>
                </Popover.Content>
            </Popover.Portal>
        </Popover.Root>
    </div>
    {#if running}
        <div class="progressbar" class:indeterminate={progress.stage !== "checking"}>
            <div style="width: {progress.stage === 'checking' ? share : 100}%"></div>
        </div>
    {/if}
</section>
