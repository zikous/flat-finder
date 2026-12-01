<script lang="ts">
    import { api, type Suggestion } from "./api";

    let {
        value = $bindable(),
        placeholder = "A place, station, street or postcode",
        onPick,
        onType,
        id,
    }: {
        value?: string; // may start out unset (an unanswered question)
        placeholder?: string;
        onPick?: (place: Suggestion) => void;
        onType?: () => void; // the text changed by hand: any earlier pick no longer applies
        id?: string;
    } = $props();

    let suggestions = $state<Suggestion[]>([]);
    let open = $state(false);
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
            suggestions = await api.suggestPlaces(text).catch(() => []);
            open = suggestions.length > 0;
        }, 250);
    }

    function pick(place: Suggestion) {
        value = place.detail ? `${place.label}, ${place.detail}` : place.label;
        open = false;
        onPick?.(place);
    }
</script>

<div class="place-picker">
    <input
        {id}
        bind:value
        {placeholder}
        oninput={typed}
        onfocus={() => (open = suggestions.length > 0)}
        onblur={() => setTimeout(() => (open = false), 150)}
        autocomplete="off"
    />
    {#if open}
        <ul class="suggestions" role="listbox">
            {#each suggestions as place}
                <li>
                    <button type="button" onmousedown={() => pick(place)}>
                        <strong>{place.label}</strong>
                        {#if place.detail}<span class="muted small">{place.detail}</span>{/if}
                    </button>
                </li>
            {/each}
        </ul>
    {/if}
</div>
