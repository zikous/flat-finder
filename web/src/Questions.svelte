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

    let answers = $state<Record<string, string>>({});
    let note = $state("");
    let sending = $state(false);

    let needed = $derived(search.questions.filter((q) => q.blocking));
    let optional = $derived(search.questions.filter((q) => !q.blocking));

    async function send() {
        if (sending) return;
        const given = Object.fromEntries(Object.entries(answers).filter(([, value]) => value?.trim()));
        if (!Object.keys(given).length && !note.trim()) return;
        sending = true;
        try {
            onChange(await api.answer(search.id, given, note));
            answers = {};
            note = "";
        } catch (error) {
            toast(errorMessage(error), "bad");
        } finally {
            sending = false;
        }
    }

    function toggle(question: Question, option: string) {
        const chosen = new Set((answers[question.field] ?? "").split(",").filter(Boolean));
        if (chosen.has(option)) chosen.delete(option);
        else chosen.add(option);
        answers[question.field] = [...chosen].join(",");
    }
</script>

{#snippet field(question: Question)}
    <div class="question" class:blocking={question.blocking}>
        <label for={`q-${question.id}`}>{question.text}</label>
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
        {:else}
            <input
                id={`q-${question.id}`}
                type={question.kind === "number" ? "number" : "text"}
                value={answers[question.field] ?? ""}
                oninput={(event) => (answers[question.field] = event.currentTarget.value)}
                placeholder={question.suggested ?? ""}
            />
        {/if}
        {#if question.suggested && !answers[question.field]}
            <button type="button" class="btn compact" onclick={() => (answers[question.field] = question.suggested!)}>
                Use “{question.suggested}”
            </button>
        {/if}
    </div>
{/snippet}

{#if search.questions.length}
    <form
        class="panel question-form"
        onsubmit={(event) => {
            event.preventDefault();
            send();
        }}
    >
        <div class="question-fields stack">
            {#if needed.length}
                <div>
                    <h2>Needed before searching</h2>
                    <p class="muted small">Without these, there's nothing to search.</p>
                </div>
                {#each needed as question (question.id)}{@render field(question)}{/each}
            {/if}
            {#if optional.length}
                <div>
                    <h2>{needed.length ? "Also worth answering" : "A few questions to sharpen the results"}</h2>
                    <p class="muted small">All optional: skip anything you don't mind about.</p>
                </div>
                {#each optional as question (question.id)}{@render field(question)}{/each}
            {/if}
            <div>
                <label for="note">Anything else?</label>
                <input id="note" bind:value={note} placeholder="e.g. I have a cat; nothing above the 5th floor" />
            </div>
        </div>
        <div class="form-actions row">
            <button
                class="btn"
                type="submit"
                disabled={sending || (!note.trim() && !Object.values(answers).some((value) => value?.trim()))}
            >
                {sending ? "Updating…" : "Update my search"}
            </button>
        </div>
    </form>
{/if}
