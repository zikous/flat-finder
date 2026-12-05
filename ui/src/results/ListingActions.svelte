<script lang="ts">
    import { PORTALS } from "../presentation";

    let {
        saved,
        portal,
        url,
        onFeedback,
    }: {
        saved: boolean;
        portal: string;
        url: string;
        onFeedback: (state: "saved" | "dismissed" | "none") => void;
    } = $props();
</script>

<div class="listing-actions" role="group" aria-label="Listing actions">
    <button class="btn quiet" aria-pressed={saved} onclick={() => onFeedback(saved ? "none" : "saved")}>
        <svg viewBox="0 0 24 24" aria-hidden="true">
            <path fill={saved ? "currentColor" : "none"} d="M6 4h12v17l-6-4-6 4z" />
        </svg>
        {saved ? "Saved" : "Save"}
    </button>
    <button class="btn quiet" onclick={() => onFeedback("dismissed")}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8.5" /><path d="M8 12h8" /></svg>
        Hide
    </button>
    <a class="btn quiet portal-action" href={url} target="_blank" rel="noopener noreferrer">
        {PORTALS[portal] ?? portal}
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 4h6v6m0-6L10 14m0-9H5v14h14v-5" /></svg>
    </a>
</div>
