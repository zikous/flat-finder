<script lang="ts">
    import { onDestroy, onMount } from "svelte";
    import { api, errorMessage, type AssistantStatus } from "./api";

    let { status = $bindable(null) }: { status?: AssistantStatus | null } = $props();
    let switchError = $state("");
    let wanted = $state(""); // an assistant the renter picked that cannot run; kept on screen with the red light
    let timer: ReturnType<typeof setTimeout>;
    let stopped = false;

    async function poll() {
        try {
            status = await api.assistant();
        } catch {
            /* the server is restarting; try again shortly */
        }
        if (!stopped) timer = setTimeout(poll, status?.live ? 1500 : 5000);
    }

    onMount(poll);
    onDestroy(() => {
        stopped = true;
        clearTimeout(timer);
    });

    async function choose(event: Event) {
        const select = event.currentTarget as HTMLSelectElement;
        switchError = "";
        wanted = "";
        try {
            status = await api.selectAssistant(select.value);
        } catch (caught) {
            // The server refused (not installed, or busy). Show the chosen one with a red light and the reason on
            // hover; the server keeps using the previous assistant until a working one is chosen.
            switchError = errorMessage(caught);
            wanted = select.value;
        }
    }

    let problem = $derived((wanted && switchError) || status?.problem || "");
    let tooltip = $derived(problem || (status?.live ? "Working…" : "Ready"));
</script>

{#if status}
    <div class="assistant-picker" title={tooltip}>
        <span class="live-dot" class:busy={!problem && status.live > 0} class:off={!!problem} aria-hidden="true"></span>
        <label for="assistant" class="sr-only">AI assistant</label>
        <select
            id="assistant"
            value={wanted || status.active}
            onchange={choose}
            disabled={status.live > 0}
            aria-describedby="assistant-state"
        >
            {#each status.providers as provider (provider.name)}
                <option value={provider.name}>{provider.label}</option>
            {/each}
        </select>
        <span id="assistant-state" class="sr-only" role="status">{tooltip}</span>
    </div>
{/if}
