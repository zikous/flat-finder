<script lang="ts">
    import { onMount } from "svelte";
    import { api, errorMessage } from "../connection/api";
    import type { AssistantStatus } from "../connection/types";
    import { on } from "../connection/live";

    let status = $state<AssistantStatus | null>(null);
    let wanted = $state(""); // an assistant the renter picked that can't run: it stays shown, with a red light
    let refusal = $state("");

    onMount(() => {
        api.assistant().then((value) => (status = value));
        return on("assistant.status", (value: AssistantStatus) => (status = value));
    });

    async function choose(event: Event) {
        const name = (event.currentTarget as HTMLSelectElement).value;
        refusal = wanted = "";
        try {
            status = await api.selectAssistant(name);
        } catch (error) {
            // Not installed, or busy: the server keeps the previous assistant until one that works is chosen.
            refusal = errorMessage(error);
            wanted = name;
        }
    }

    let problem = $derived((wanted && refusal) || status?.problem || "");
    let tooltip = $derived(problem || (status?.working ? "Working…" : "Ready"));
</script>

{#if status}
    <div class="assistant" title={tooltip}>
        <span class="light" class:busy={!problem && status.working > 0} class:off={!!problem} aria-hidden="true"></span>
        <label for="assistant" class="sr-only">AI assistant</label>
        <select id="assistant" value={wanted || status.active} onchange={choose} disabled={status.working > 0}>
            {#each status.tools as tool (tool.name)}
                <option value={tool.name}>{tool.label}</option>
            {/each}
        </select>
        <span class="sr-only" role="status">{tooltip}</span>
    </div>
{/if}
