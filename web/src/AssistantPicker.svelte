<script lang="ts">
    import { onDestroy, onMount } from "svelte";
    import { api, errorMessage, type AssistantStatus } from "./api";

    let { status = $bindable(null) }: { status?: AssistantStatus | null } = $props();
    let switchError = $state("");
    let timer: ReturnType<typeof setTimeout>;
    let errorTimer: ReturnType<typeof setTimeout>;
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
        clearTimeout(errorTimer);
    });

    async function choose(event: Event) {
        const select = event.currentTarget as HTMLSelectElement;
        switchError = "";
        try {
            status = await api.selectAssistant(select.value);
        } catch (caught) {
            // The server refused (not installed, or busy): keep the old choice and say why on the red light.
            switchError = errorMessage(caught);
            select.value = status?.active ?? select.value;
            clearTimeout(errorTimer);
            errorTimer = setTimeout(() => (switchError = ""), 10000);
        }
    }

    let problem = $derived(switchError || status?.problem || "");
    let tooltip = $derived(problem || (status?.live ? "Working…" : "Ready"));
</script>

{#if status}
    <div class="assistant-picker" title={tooltip}>
        <span class="live-dot" class:busy={!problem && status.live > 0} class:off={!!problem} aria-hidden="true"></span>
        <label for="assistant" class="sr-only">AI assistant</label>
        <select
            id="assistant"
            value={status.active}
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
