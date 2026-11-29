<script lang="ts">
    import { money } from "./ListingCard.svelte";
    import { api, ApiError, type BriefResult, type Criteria, type Search } from "./api";

    let { search, onReady }: { search: Search; onReady: (search: Search) => void } = $props();

    // The draft starts from the saved brief; after that only the renter edits it.
    /* svelte-ignore state_referenced_locally */
    let brief = $state(search.brief);
    let reply = $state("");
    let result = $state<BriefResult | null>(null);
    let busy = $state(false);
    let error = $state<ApiError | null>(null);
    let lastAction = $state<(() => Promise<void>) | null>(null);

    // A search that already has valid criteria opens with its summary showing.
    let criteria = $derived<Criteria | null>(result?.search.draft ?? (search.criteria ? search.draft : null));
    let ready = $derived(result ? result.ready : search.criteria !== null);
    let question = $derived(result?.blocking ?? result?.issues.find((issue) => issue.question) ?? null);

    async function run(action: () => Promise<BriefResult>) {
        busy = true;
        error = null;
        lastAction = async () => run(action);
        try {
            result = await action();
        } catch (caught) {
            error = caught instanceof ApiError ? caught : new ApiError(String(caught));
        } finally {
            busy = false;
        }
    }

    const readBrief = () => run(() => api.readBrief(search.id, brief));

    async function sendReply() {
        const text = reply.trim();
        if (!text) return;
        await run(() => api.reply(search.id, text));
        if (!error) reply = "";
    }

    function summaryRows(c: Criteria): { label: string; value: string }[] {
        const rows: { label: string; value: string }[] = [];
        if (c.max_rent)
            rows.push({
                label: "Budget",
                value: `${c.min_rent ? money(c.min_rent) + " to " : "Up to "}${money(c.max_rent)} a month`,
            });
        if (c.all_london) rows.push({ label: "Area", value: "Anywhere in London" });
        else if (c.location) {
            const distance = c.max_distance_km ? `within ${c.max_distance_km} km of ` : "near ";
            rows.push({ label: "Area", value: distance + c.location });
        }
        if (c.min_bedrooms !== null || c.max_bedrooms !== null) {
            const low = c.min_bedrooms ?? 0;
            rows.push({
                label: "Bedrooms",
                value:
                    c.max_bedrooms !== null && c.max_bedrooms !== low
                        ? `${low} to ${c.max_bedrooms}`
                        : `${low}${c.max_bedrooms === null ? "+" : ""}`,
            });
        }
        if (c.property_type !== "any") rows.push({ label: "Type", value: c.property_type });
        if (c.furnishing !== "either") rows.push({ label: "Furnishing", value: c.furnishing });
        if (c.available_by) rows.push({ label: "Move in by", value: c.available_by });
        if (c.excluded_areas.length) rows.push({ label: "Excluded areas", value: c.excluded_areas.join(", ") });
        return rows;
    }
</script>

<div class="stack narrow">
    <div>
        <h1>Find a flat</h1>
        <p class="muted">Describe what you want in your own words. Say what you need and what would just be nice.</p>
    </div>

    <div>
        <label for="brief">What are you looking for?</label>
        <textarea
            id="brief"
            bind:value={brief}
            placeholder="Up to £1,800 a month near Brixton. A balcony would be nice."></textarea>
    </div>
    <div class="row">
        <button class="btn primary" onclick={readBrief} disabled={busy || !brief.trim()}>
            {busy && !reply ? "Reading…" : "Read my brief"}
        </button>
    </div>

    {#if error}
        <div class="notice error" role="alert">
            <p>{error.message}</p>
            {#if error.retry && lastAction}
                <p class="small">
                    Your brief is saved. <button class="btn quiet" onclick={() => lastAction?.()}>Try again</button>
                </p>
            {/if}
        </div>
    {/if}

    {#if criteria && (result || search.criteria)}
        <section class="panel stack" aria-labelledby="understood">
            <h2 id="understood">What I understood</h2>
            <dl class="summary">
                {#each summaryRows(criteria) as row}
                    <dt>{row.label}</dt>
                    <dd>{row.value}</dd>
                {/each}
            </dl>

            {#if criteria.must_haves.length || criteria.preferences.length || criteria.deal_breakers.length}
                <div class="chips">
                    {#each criteria.must_haves as item}<span class="chip must">Must have: {item}</span>{/each}
                    {#each criteria.preferences as item}
                        <span class="chip {item.strength === 'must' ? 'must' : 'nice'}">
                            {item.strength === "must" ? "Must have" : "Would be nice"}: {item.text}
                        </span>
                    {/each}
                    {#each criteria.deal_breakers as item}<span class="chip avoid">Deal-breaker: {item}</span>{/each}
                </div>
            {/if}

            <form
                onsubmit={(event) => {
                    event.preventDefault();
                    if (!busy) sendReply();
                }}
            >
                <label for="reply">{question?.question || "Change anything in plain English"}</label>
                <div class="row">
                    <input
                        id="reply"
                        bind:value={reply}
                        placeholder={question ? "e.g. 3 km" : "e.g. make it 2 bedrooms, max £2,000"}
                    />
                    <button class="btn" disabled={busy || !reply.trim()}>
                        {busy ? "Updating…" : question ? "Answer" : "Update"}
                    </button>
                </div>
            </form>

            <div class="row">
                <button class="btn primary" onclick={() => onReady(result?.search ?? search)} disabled={!ready || busy}>
                    Find flats
                </button>
                {#if !ready}<span class="small muted">Answer the question above to continue.</span>{/if}
            </div>
        </section>
    {/if}
</div>
