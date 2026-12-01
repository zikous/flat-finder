<script lang="ts">
    import { api, errorMessage, type Question, type Search } from "./api";
    import PlacePicker from "./PlacePicker.svelte";

    let {
        search,
        onChange,
        toast,
    }: {
        search: Search;
        onChange: (search: Search) => void;
        toast: (text: string, kind?: "info" | "good" | "bad") => void;
    } = $props();

    /* svelte-ignore state_referenced_locally */
    let brief = $state(search.brief);
    let answers = $state<Record<string, string>>({});
    let note = $state("");
    let busy = $state<"" | "reading" | "answering">("");
    let changes = $state<string[]>([]);

    async function read() {
        busy = "reading";
        try {
            const updated = await api.readBrief(search.id, brief);
            changes = updated.changes ?? [];
            answers = {};
            onChange(updated);
        } catch (error) {
            toast(errorMessage(error), "bad");
        } finally {
            busy = "";
        }
    }

    async function send() {
        const given = Object.fromEntries(Object.entries(answers).filter(([, value]) => value.trim()));
        if (!Object.keys(given).length && !note.trim()) return;
        busy = "answering";
        try {
            const updated = await api.answer(search.id, given, note);
            changes = updated.changes ?? [];
            answers = {};
            note = "";
            onChange(updated);
        } catch (error) {
            toast(errorMessage(error), "bad");
        } finally {
            busy = "";
        }
    }

    function toggle(question: Question, option: string) {
        const chosen = new Set((answers[question.field] ?? "").split(",").filter(Boolean));
        chosen.has(option) ? chosen.delete(option) : chosen.add(option);
        answers[question.field] = [...chosen].join(",");
    }
</script>

<section class="panel stack">
    <div>
        <label for="brief"><h2>What are you looking for?</h2></label>
        <p class="muted small">Your own words: budget, where, how far from work, and what would make it great.</p>
    </div>
    <textarea
        id="brief"
        rows="4"
        bind:value={brief}
        placeholder="Up to £2,200 a month, 2 bedrooms, under 35 minutes to Manchester Piccadilly. A balcony and lots of light would be great; no ground floor."
    ></textarea>
    <div class="row">
        <button class="btn primary" onclick={read} disabled={busy !== "" || brief.trim().length < 3}>
            {busy === "reading" ? "Reading…" : search.brief ? "Read again" : "Read my brief"}
        </button>
        {#if changes.length}<span class="small muted">Changed: {changes.join(", ")}</span>{/if}
    </div>

    {#if search.summary}
        <p class="summary">{search.summary}</p>
    {/if}

    {#if search.questions.length}
        <form
            class="questions stack"
            onsubmit={(event) => {
                event.preventDefault();
                send();
            }}
        >
            <h3>A few questions</h3>
            {#each search.questions as question (question.id)}
                <div class="question" class:blocking={question.blocking}>
                    <label for={`q-${question.id}`}>
                        {question.text}
                        {#if question.blocking}<span class="pill alert">Needed to search</span>{/if}
                    </label>
                    {#if question.why}<p class="muted small">{question.why}</p>{/if}

                    {#if question.kind === "choice" || question.kind === "yesno"}
                        <div class="chips">
                            {#each question.kind === "yesno" ? ["yes", "no"] : question.options as option}
                                <button
                                    type="button"
                                    class="chip"
                                    aria-pressed={answers[question.field] === option}
                                    onclick={() => (answers[question.field] = option)}
                                >
                                    {option}
                                </button>
                            {/each}
                        </div>
                    {:else if question.kind === "multi"}
                        <div class="chips">
                            {#each question.options as option}
                                <button
                                    type="button"
                                    class="chip"
                                    aria-pressed={(answers[question.field] ?? "").split(",").includes(option)}
                                    onclick={() => toggle(question, option)}
                                >
                                    {option}
                                </button>
                            {/each}
                        </div>
                    {:else if question.kind === "place"}
                        <PlacePicker id={`q-${question.id}`} bind:value={answers[question.field]} />
                    {:else if question.kind === "date"}
                        <input id={`q-${question.id}`} type="date" bind:value={answers[question.field]} />
                    {:else if question.kind === "number"}
                        <input
                            id={`q-${question.id}`}
                            type="number"
                            inputmode="numeric"
                            bind:value={answers[question.field]}
                            placeholder={question.suggested ?? ""}
                        />
                    {:else}
                        <input
                            id={`q-${question.id}`}
                            bind:value={answers[question.field]}
                            placeholder={question.suggested ?? ""}
                        />
                    {/if}

                    {#if question.suggested && !answers[question.field]}
                        <button
                            type="button"
                            class="link small"
                            onclick={() => (answers[question.field] = question.suggested!)}
                        >
                            Use suggested: {question.suggested}
                        </button>
                    {/if}
                </div>
            {/each}
            <div>
                <label for="note">Anything else?</label>
                <input id="note" bind:value={note} placeholder="e.g. I have a cat; nothing above the 5th floor" />
            </div>
            <div class="row">
                <button class="btn primary" type="submit" disabled={busy !== ""}>
                    {busy === "answering" ? "Updating…" : "Update my search"}
                </button>
                <span class="small muted">Skip any question you don't care about.</span>
            </div>
        </form>
    {/if}
</section>
