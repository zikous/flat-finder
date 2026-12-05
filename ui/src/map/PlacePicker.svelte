<script lang="ts">
    import { api } from "../connection/api";
    import type { City, Suggestion } from "../connection/types";

    let {
        value = $bindable(),
        placeholder = "A place, station, street or postcode",
        city = "london",
        onPick,
        onType,
        id,
    }: {
        value?: string; // may start out unset (an unanswered question)
        placeholder?: string;
        city?: City; // suggestions stay inside it
        onPick?: (place: Suggestion) => void;
        onType?: () => void; // the text changed by hand: any earlier pick no longer applies
        id?: string;
    } = $props();

    let suggestions = $state<Suggestion[]>([]);
    let open = $state(false);
    let input: HTMLInputElement;
    // The list is placed on the page itself, under the box, so a scrolling card around it can't cut it off.
    let place = $state("");

    function placeList() {
        const box = input.getBoundingClientRect();
        place = `top: ${box.bottom + 4}px; left: ${box.left}px; width: ${Math.max(box.width, 260)}px;`;
    }
    // Popovers are moved with a transform, which would make "fixed" mean "inside the popover": the list goes to the body.
    function toBody(node: HTMLElement) {
        document.body.appendChild(node);
        return { destroy: () => node.remove() };
    }
    let timer: ReturnType<typeof setTimeout>;

    function typed() {
        onType?.();
        clearTimeout(timer);
        const text = value ?? "";
        if (text.trim().length < 2) {
            suggestions = [];
            return;
        }
        timer = setTimeout(async () => {
            suggestions = await api.suggestPlaces(text, city).catch(() => []);
            placeList();
            open = suggestions.length > 0;
        }, 250);
    }

    function pick(found: Suggestion) {
        value = found.detail ? `${found.label}, ${found.detail}` : found.label;
        open = false;
        onPick?.(found);
    }
</script>

<div class="place-picker">
    <input
        {id}
        bind:this={input}
        bind:value
        {placeholder}
        oninput={typed}
        onfocus={() => {
            placeList();
            open = suggestions.length > 0;
        }}
        onblur={() => setTimeout(() => (open = false), 150)}
        autocomplete="off"
    />
    {#if open}
        <ul class="suggestions" role="listbox" style={place} use:toBody>
            {#each suggestions as found}
                <li>
                    <button type="button" onmousedown={() => pick(found)}>
                        <strong>{found.label}</strong>
                        {#if found.detail}<span class="muted small">{found.detail}</span>{/if}
                    </button>
                </li>
            {/each}
        </ul>
    {/if}
</div>
