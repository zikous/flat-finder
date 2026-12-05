<script lang="ts">
    // The search's actions, in the same place on both screens: find homes (or stop), the hunt's details, watching.
    import { Popover } from "bits-ui";
    import { api, errorMessage } from "../connection/api";
    import type { Job, Search, Watch } from "../connection/types";
    import { FACTS, STAGES } from "../presentation";

    let {
        search,
        job,
        ready,
        reading = false,
        onFind,
        onStop,
        onWatchChange,
        toast,
    }: {
        search: Search;
        job: Job | null;
        ready: boolean;
        reading?: boolean; // the assistant is still reading the request typed on the home page
        onFind: () => Promise<void>;
        onStop: () => Promise<void>;
        onWatchChange: (watch: Watch | null) => void;
        toast: (text: string, kind?: "info" | "good" | "bad") => void;
    } = $props();

    let running = $derived(job?.status === "running" || job?.status === "queued");
    let progress = $derived(job?.progress ?? {});
    let portals = $derived(Object.entries(progress.portals ?? {}));
    let starting = $state(false);
    // The button is the progress bar: it fills as the last homes are checked.
    let seen = $derived(progress.checked?.seen ?? 0);
    let done = $derived((progress.checked?.finished ?? 0) + (progress.checked?.rejected ?? 0));
    // While the sites are still being searched the total isn't known, so it sweeps instead of filling.
    let share = $derived(progress.stage === "checking" && seen ? done / seen : null);
    let status = $derived(
        [
            STAGES[progress.stage ?? "areas"],
            seen ? `${seen} found, ${done} checked` : "",
            progress.current ? `${FACTS[progress.current.fact]} ${progress.current.title}` : "",
        ]
            .filter(Boolean)
            .join("\n"),
    );
    let stopping = $state(false);

    const INTERVALS = [
        { label: "Off", minutes: 0 },
        { label: "Every 30 min", minutes: 30 },
        { label: "Every hour", minutes: 60 },
        { label: "Every 3 hours", minutes: 180 },
        { label: "Once a day", minutes: 1440 },
    ];

    async function find() {
        starting = true;
        await onFind().finally(() => (starting = false));
    }

    async function stop() {
        stopping = true;
        await onStop().finally(() => (stopping = false));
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
            toast(minutes ? "Automatic checks on" : "Automatic checks off");
        } catch (error) {
            select.value = String(search.watch?.interval_minutes ?? 0);
            toast(errorMessage(error), "bad");
        } finally {
            savingWatch = false;
        }
    }

    const when = (iso: string | null) =>
        iso ? new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" }) : "";
</script>

<div class="hunt-bar">
    <Popover.Root>
        <Popover.Trigger class="btn ghost" aria-label="Automatic checks">
            <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d="M12 7v5l3 2M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z" />
            </svg>
            {search.watch ? "Watching" : "Watch"}
        </Popover.Trigger>
        <Popover.Portal>
            <Popover.Content class="popover" align="end" sideOffset={8}>
                <label class="field">
                    <span>Check for new homes automatically</span>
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

    {#if job}
        <Popover.Root>
            <Popover.Trigger class="btn ghost" aria-label="Last search details">
                <svg viewBox="0 0 24 24" aria-hidden="true">
                    <path d="M12 11v6M12 7.5v.01M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z" />
                </svg>
                Details
            </Popover.Trigger>
            <Popover.Portal>
                <Popover.Content class="popover hunt-details" align="end" sideOffset={8}>
                    <h3>{running ? STAGES[progress.stage ?? "areas"] : "Last search"}</h3>
                    {#if !running}
                        <p class="small muted">
                            {#if job.status === "done"}
                                {when(job.finished_at)} · {job.result?.seen ?? 0} homes looked at
                            {:else if job.status === "failed"}
                                It failed: {job.error}
                            {:else if job.status === "cancelled"}
                                Stopped {when(job.finished_at)}
                            {/if}
                        </p>
                    {/if}
                    {#if portals.length}
                        <ul class="portal-list small">
                            {#each portals as [name, portal] (name)}
                                <li title={portal.message}>
                                    <span
                                        class="dot {portal.status === 'done' || portal.status === 'scanning'
                                            ? 'good'
                                            : 'bad'}"
                                    ></span>
                                    {portal.label}
                                    <span class="muted">
                                        {portal.found} found{portal.status === "blocked"
                                            ? " · blocked"
                                            : ""}{portal.status === "problem" ? " · problem" : ""}
                                    </span>
                                </li>
                            {/each}
                        </ul>
                    {/if}
                    {#if seen}
                        <p class="small muted">{seen} homes found · {done} checked</p>
                    {/if}
                    {#if progress.copies}
                        <p class="small muted">
                            {progress.copies} repeat listing{progress.copies === 1 ? "" : "s"} skipped (same home as one already
                            checked)
                        </p>
                    {/if}
                    {#if progress.facts}
                        <p class="small muted">
                            {progress.facts.placed} placed · {progress.facts.trips} journeys · {progress.facts.opened} pages
                            read · {progress.facts.read} checked by the assistant
                        </p>
                    {/if}
                    {#if running && progress.current}
                        <p class="small muted">{FACTS[progress.current.fact]} {progress.current.title}</p>
                    {/if}
                    {#if progress.assistant_problem}
                        <p class="small bad-text">The assistant is unavailable: {progress.assistant_problem}</p>
                    {/if}
                </Popover.Content>
            </Popover.Portal>
        </Popover.Root>
    {/if}

    {#if running}
        <button
            class="btn stop hunt-progress"
            class:sweeping={share === null}
            style:--share={share ?? 0}
            onclick={stop}
            disabled={stopping}
            title={status}
            aria-label={`Stop. ${status}`}
        >
            {#if stopping}
                <span class="spinner"></span> Stopping
            {:else}
                <span class="stop-square"></span> Stop
            {/if}
        </button>
    {:else if reading}
        <button class="btn primary hunt-progress sweeping" disabled>
            <span class="spinner light"></span> Reading
        </button>
    {:else}
        <button class="btn primary" onclick={find} disabled={!ready || starting}>
            {#if starting}<span class="spinner light"></span>{/if}
            {job ? "Search again" : "Find homes"}
        </button>
    {/if}
</div>
