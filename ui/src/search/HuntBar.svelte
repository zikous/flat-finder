<script lang="ts">
    // The search's actions, in the same place on both screens: find homes (or stop), the hunt's details, watching.
    import { Popover, Progress } from "bits-ui";
    import { api, errorMessage } from "../connection/api";
    import { FACTS } from "../presentation";
    import type { Job, Search, Watch } from "../connection/types";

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
    let seen = $derived(progress.checked?.seen ?? 0);
    let done = $derived((progress.checked?.finished ?? 0) + (progress.checked?.rejected ?? 0));
    let share = $derived(progress.stage === "checking" && seen ? done / seen : null);
    let problem = $derived(
        Object.values(progress.portals ?? {}).some((p) => p.status === "blocked" || p.status === "problem"),
    );
    let label = $derived(
        running
            ? [progress.stage === "checking" ? "Checking homes" : "Searching sites", seen ? `${done}/${seen}` : ""]
                  .filter(Boolean)
                  .join(" · ")
            : job?.status === "done"
              ? `${job.result?.seen ?? 0} homes looked at`
              : job?.status === "failed"
                ? "Last search failed"
                : "Last search stopped",
    );
    let eta = $derived(
        running && progress.eta_seconds ? `about ${Math.max(1, Math.round(progress.eta_seconds / 60))} min left` : "",
    );
    // The second line: what it is doing right now, or how each site did.
    let detail = $derived.by(() => {
        if (progress.assistant_problem) return `The assistant is unavailable: ${progress.assistant_problem}`;
        if (running && progress.current) return `${FACTS[progress.current.fact]} ${progress.current.title}`;
        const sites = Object.values(progress.portals ?? {}).map(
            (p) => `${p.label} ${p.status === "blocked" ? "blocked" : p.status === "problem" ? "problem" : p.found}`,
        );
        return (job?.status === "failed" ? job.error : sites.join(" · ")) ?? "";
    });
    let starting = $state(false);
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

    <!-- One button: while running a thin progress line runs along its bottom edge; the tooltip says what it is reading. -->
    {#if running}
        <button
            class="btn stop"
            onclick={stop}
            disabled={stopping}
            title={[label, eta, detail].filter(Boolean).join(" · ")}
        >
            {#if stopping}
                <span class="spinner"></span> Stopping
            {:else}
                <Progress.Root class="bar" value={share === null ? null : Math.round(share * 100)} max={100}>
                    <span style:width={share === null ? undefined : `${share * 100}%`}></span>
                </Progress.Root>
                Stop search{share === null ? "" : ` · ${Math.round(share * 100)}%`}
            {/if}
        </button>
    {:else if reading}
        <button class="btn primary" disabled><span class="spinner light"></span> Reading…</button>
    {:else}
        <button class="btn primary" onclick={find} disabled={!ready || starting}>
            {#if starting}<span class="spinner light"></span>{/if}
            {job ? "Search again" : "Find homes"}
            {#if job && (problem || job.status === "failed")}<span class="dot bad" title={detail}></span>{/if}
        </button>
    {/if}
</div>
