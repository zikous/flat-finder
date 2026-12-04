<script lang="ts">
    import { onMount } from "svelte";
    import { api, loadCountry, type Alert, type Job } from "./api";
    import { on } from "./live";
    import AlertsBell from "./AlertsBell.svelte";
    import AssistantPicker from "./AssistantPicker.svelte";
    import Home from "./Home.svelte";
    import SearchPage from "./SearchPage.svelte";

    type Route = { page: "home" } | { page: "search"; id: number };
    type Toast = { id: number; text: string; kind: "info" | "good" | "bad"; href?: string };

    let route = $state<Route>(parse(location.hash));
    let toasts = $state<Toast[]>([]);
    let unseen = $state(0);
    let nextToast = 1;
    let ready = $state(false); // the country is known: amounts, dates and portals are written its way

    let loadError = $state(false);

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
        loadCountry()
            .then(() => (ready = true))
            .catch(() => (loadError = true));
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
    {#if loadError}
        <p>Couldn’t load the available countries. <button onclick={() => location.reload()}>Retry</button></p>
    {:else if !ready}
        <!-- a moment: the country's settings are on their way -->
    {:else if route.page === "search"}
        {#key route.id}
            <SearchPage id={route.id} {toast} />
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
