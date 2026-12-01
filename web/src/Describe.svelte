<script lang="ts">
    import { api, errorMessage, type Search } from "./api";

    let {
        search,
        onChange,
        compact = false,
    }: {
        search: Search;
        onChange: (search: Search) => void;
        compact?: boolean;
    } = $props();

    /* svelte-ignore state_referenced_locally */
    let brief = $state(search.brief);
    let reading = $state(false);

    let problem = $state("");

    async function read() {
        problem = "";
        reading = true;
        try {
            onChange(await api.readBrief(search.id, brief));
        } catch (error) {
            problem = errorMessage(error);
        } finally {
            reading = false;
        }
    }
</script>

<div class="describe stack" class:compact>
    {#if !compact}
        <div>
            <h1>What kind of home are you after?</h1>
            <p class="muted">
                Say it in your own words: your budget, where (a station, an office, an area), how far you'd travel, and
                what would make a place feel right.
            </p>
        </div>
    {/if}
    <textarea rows={compact ? 4 : 6} bind:value={brief} aria-label="Describe the home you want"></textarea>
    {#if problem}<p class="warn-text" role="alert">{problem}</p>{/if}
    <div class="row">
        <button class="btn primary big" onclick={read} disabled={reading || brief.trim().length < 3}>
            {reading ? "Reading your brief…" : search.brief ? "Read it again" : "Continue"}
        </button>
        {#if reading}<span class="small muted">This takes a few seconds.</span>{/if}
    </div>
</div>
