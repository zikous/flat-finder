<script lang="ts">
    import { untrack } from "svelte";
    import { Dialog } from "bits-ui";
    import { api, errorMessage, type Criteria, type Search } from "./api";

    let {
        search,
        onClose,
        onSaved,
        onRewrite,
        onDelete,
    }: {
        search: Search;
        onClose: () => void;
        onSaved: (search: Search, searchNow: boolean) => void;
        onRewrite: () => void;
        onDelete: () => void;
    } = $props();

    const initial = untrack(() => search);
    const base: Criteria = initial.criteria ?? initial.draft;
    let name = $state(initial.name);
    let maxRent = $state(base.max_rent);
    let location = $state(base.all_london ? "" : (base.location ?? ""));
    let anywhere = $state(base.all_london);
    let distance = $state(base.max_distance_km);
    let beds = $state(base.min_bedrooms);
    let furnishing = $state(base.furnishing);
    let mustHaves = $state(base.must_haves.join(", "));
    let niceToHaves = $state(base.preferences.map((p) => p.text).join(", "));

    let busy = $state(false);
    let error = $state("");

    const split = (text: string) =>
        text
            .split(",")
            .map((part) => part.trim())
            .filter(Boolean);

    async function save(searchNow: boolean) {
        busy = true;
        error = "";
        try {
            // Keep the weight and strength of preferences that were already there.
            const existing = new Map(base.preferences.map((preference) => [preference.text.toLowerCase(), preference]));
            const criteria: Criteria = {
                ...base,
                max_rent: maxRent,
                all_london: anywhere,
                location: anywhere ? null : location.trim() || null,
                max_distance_km: anywhere ? null : distance,
                min_bedrooms: beds,
                furnishing,
                must_haves: split(mustHaves),
                preferences: split(niceToHaves).map(
                    (text) => existing.get(text.toLowerCase()) ?? { text, strength: "nice" as const, weight: 3 },
                ),
            };
            const result = await api.setCriteria(search.id, criteria);
            if (!result.ready) {
                error = result.blocking?.question ?? "Something is missing.";
                return;
            }
            let saved = result.search;
            if (name.trim() && name.trim() !== search.name && name.trim() !== saved.name) {
                saved = await api.rename(search.id, name.trim());
            }
            onSaved(saved, searchNow);
        } catch (caught) {
            error = errorMessage(caught);
        } finally {
            busy = false;
        }
    }
</script>

<Dialog.Root open={true} onOpenChange={(open) => !open && onClose()}>
    <Dialog.Portal>
        <Dialog.Overlay class="overlay" />
        <Dialog.Content class="modal">
            <Dialog.Title class="sheet-title">Edit search</Dialog.Title>
            <Dialog.Description class="muted small">
                Change what matters. Rescoring happens the next time you search.
            </Dialog.Description>

            <div class="stack">
                <div>
                    <label for="e-name">Name</label>
                    <input id="e-name" bind:value={name} style="width: 100%" />
                </div>

                <div class="filters">
                    <div>
                        <label for="e-rent">Max rent per month (£)</label>
                        <input id="e-rent" type="number" min="0" step="50" bind:value={maxRent} style="width: 100%" />
                    </div>
                    <div>
                        <label for="e-beds">Bedrooms (at least)</label>
                        <input id="e-beds" type="number" min="0" max="10" bind:value={beds} style="width: 100%" />
                    </div>
                </div>

                <div>
                    <label for="e-area">Area, postcode or address</label>
                    <input
                        id="e-area"
                        bind:value={location}
                        disabled={anywhere}
                        placeholder="e.g. Brixton"
                        style="width: 100%"
                    />
                    <label class="check" style="margin-top: var(--space-2)">
                        <input type="checkbox" bind:checked={anywhere} /> Anywhere in London
                    </label>
                </div>

                <div class="filters">
                    <div>
                        <label for="e-dist">How far (km)</label>
                        <input
                            id="e-dist"
                            type="number"
                            min="0"
                            step="0.5"
                            bind:value={distance}
                            disabled={anywhere}
                            style="width: 100%"
                        />
                    </div>
                    <div>
                        <label for="e-furn">Furnishing</label>
                        <select id="e-furn" bind:value={furnishing} style="width: 100%">
                            <option value="either">Either</option>
                            <option value="furnished">Furnished</option>
                            <option value="unfurnished">Unfurnished</option>
                        </select>
                    </div>
                </div>

                <div>
                    <label for="e-must">Must have <span class="muted small">(separate with commas)</span></label>
                    <input id="e-must" bind:value={mustHaves} placeholder="e.g. lift, dishwasher" style="width: 100%" />
                </div>
                <div>
                    <label for="e-nice">Would be nice <span class="muted small">(separate with commas)</span></label>
                    <input
                        id="e-nice"
                        bind:value={niceToHaves}
                        placeholder="e.g. balcony, quiet street"
                        style="width: 100%"
                    />
                </div>

                {#if error}<div class="notice error" role="alert">{error}</div>{/if}

                <div class="row between">
                    <span class="row">
                        <button class="btn primary" onclick={() => save(true)} disabled={busy}>
                            Save &amp; search
                        </button>
                        <button class="btn" onclick={() => save(false)} disabled={busy}>Save</button>
                    </span>
                    <Dialog.Close class="btn quiet">Cancel</Dialog.Close>
                </div>

                <div class="row between small edit-foot">
                    <button class="btn quiet" onclick={onRewrite}>Rewrite it in plain English</button>
                    <button class="btn quiet danger" onclick={onDelete}>Delete search</button>
                </div>
            </div>
        </Dialog.Content>
    </Dialog.Portal>
</Dialog.Root>
