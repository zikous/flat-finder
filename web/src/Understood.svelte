<script lang="ts">
    // What Flat Finder understood, in plain sentences, so the renter can check it at a glance.
    import { money, type Wishlist } from "./api";

    let { wishlist }: { wishlist: Wishlist } = $props();

    const MODE = { transit: "by public transport", cycle: "by bike", walk: "on foot" };

    let lines = $derived.by(() => {
        const found: { label: string; value: string }[] = [];
        const budget = wishlist.budget;
        if (budget.max)
            found.push({
                label: "Budget",
                value: `${budget.min ? `${money(budget.min)} to ` : "Up to "}${money(budget.max)} a month`,
            });
        const beds = wishlist.bedrooms;
        const kinds = wishlist.rooms
            ? "A room in a shared home"
            : wishlist.kinds.length
              ? wishlist.kinds.join(" or ")
              : "Any home";
        const bedText =
            beds.min != null
                ? `, ${beds.min}${beds.max != null && beds.max !== beds.min ? ` to ${beds.max}` : "+"} bedroom${beds.min === 1 ? "" : "s"}`
                : "";
        found.push({
            label: "Home",
            value: kinds + bedText + (wishlist.furnishing !== "any" ? `, ${wishlist.furnishing}` : ""),
        });
        for (const place of wishlist.destinations) {
            const limit = place.max_minutes
                ? `Within ${place.max_minutes} min ${MODE[place.mode]} of`
                : place.max_km
                  ? `Within ${place.max_km} km of`
                  : "Near";
            found.push({
                label: place.label || "Place",
                value: `${limit} ${place.query}${place.point ? "" : " (not found on the map yet)"}`,
            });
        }
        for (const zone of wishlist.zones) {
            found.push({
                label: zone.avoid ? "Avoid" : "Area",
                value: zone.label + (zone.geometry ? "" : " (outline not found)"),
            });
        }
        if (wishlist.move_in_by) found.push({ label: "Move in", value: `By ${wishlist.move_in_by}` });
        return found;
    });
</script>

<dl class="understood">
    {#each lines as line}
        <dt>{line.label}</dt>
        <dd>{line.value}</dd>
    {/each}
    {#if wishlist.wishes.length}
        <dt>Looking for</dt>
        <dd class="chips">
            {#each wishlist.wishes as wish}
                <span
                    class="wish-chip {wish.kind}"
                    title={wish.kind === "must" ? "Must have" : wish.kind === "avoid" ? "Deal-breaker" : "Nice to have"}
                >
                    {wish.kind === "avoid" ? "No " : ""}{wish.text}{wish.kind === "must" ? " (must)" : ""}
                </span>
            {/each}
        </dd>
    {/if}
</dl>
