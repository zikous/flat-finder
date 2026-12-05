<script lang="ts">
    import { onMount } from "svelte";
    import { api } from "./connection/api";
    import type { Alert, Job } from "./connection/types";
    import { on } from "./connection/live";
    import AlertsBell from "./shell/AlertsBell.svelte";
    import AssistantPicker from "./shell/AssistantPicker.svelte";
    import Home from "./search/Home.svelte";

    type Route = { page: "home" } | { page: "search"; id: number };
    type Toast = { id: number; text: string; kind: "info" | "good" | "bad"; href?: string };

    let route = $state<Route>(parse(location.hash));
    let toasts = $state<Toast[]>([]);
    let unseen = $state(0);
    let nextToast = 1;

    function parse(hash: string): Route {
        const match = hash.match(/^#\/search\/(\d+)\/?/);
        return match ? { page: "search", id: Number(match[1]) } : { page: "home" };
    }

    function toast(text: string, kind: Toast["kind"] = "info", href?: string) {
        const id = nextToast++;
        toasts = [...toasts, { id, text, kind, href }];
        setTimeout(() => (toasts = toasts.filter((item) => item.id !== id)), 7000);
    }

    async function countUnseen() {
        const alerts = await api.alerts().catch(() => null);
        if (alerts) unseen = Object.values(alerts.unseen).reduce((sum, n) => sum + n, 0);
    }

    $effect(() => {
        document.title = unseen ? `(${unseen}) Flat Finder` : "Flat Finder";
    });

    onMount(() => {
        const onHash = () => (route = parse(location.hash));
        window.addEventListener("hashchange", onHash);
        countUnseen();
        const stops = [
            on("alert.new", (alert: Alert) => {
                unseen += 1;
                toast(alert.message, "good", `#/search/${alert.search_id}`);
            }),
            on("alert.seen", countUnseen),
            on("job.finished", (job: Job) => {
                if (job.kind !== "hunt" || job.trigger !== "user") return;
                const href = `#/search/${job.payload.search_id}`;
                if (job.status === "done") {
                    const found = job.result?.new_matches?.length ?? 0;
                    toast(
                        found ? `Hunt finished: ${found} new match${found === 1 ? "" : "es"}` : "Hunt finished",
                        "good",
                        href,
                    );
                } else if (job.status === "failed") {
                    toast(`The hunt failed: ${job.error ?? "unknown error"}`, "bad", href);
                }
            }),
        ];
        return () => {
            window.removeEventListener("hashchange", onHash);
            stops.forEach((stop) => stop());
        };
    });
</script>

<header class="topbar">
    <a class="brand" href="#/">flat<span>finder</span></a>
    <span class="spacer"></span>
    <AlertsBell bind:unseen />
    <AssistantPicker />
</header>

<main>
    {#if route.page === "search"}
        {#key route.id}
            {#await import("./search/SearchPage.svelte")}
                <p role="status">Loading search…</p>
            {:then page}
                <page.default id={route.id} {toast} />
            {:catch}
                <p>Couldn’t load the search. <button onclick={() => location.reload()}>Reload</button></p>
            {/await}
        {/key}
    {:else}
        <Home {toast} />
    {/if}
</main>

<div class="toasts" role="status" aria-live="polite">
    {#each toasts as item (item.id)}
        <div class="toast {item.kind}">
            <span>{item.text}</span>
            {#if item.href}<a class="btn compact" href={item.href}>Open search</a>{/if}
            <button class="icon" aria-label="Dismiss" onclick={() => (toasts = toasts.filter((t) => t.id !== item.id))}>
                ×
            </button>
        </div>
    {/each}
</div>
