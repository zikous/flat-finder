<script lang="ts">
    // Refused homes that missed on one limit only: raise that limit a little and they come through.
    import type { NearMiss } from "../connection/types";

    let { misses, onRaise }: { misses: NearMiss[]; onRaise: (miss: NearMiss, by: number) => void } = $props();

    const amount = (by: number, unit: NearMiss["unit"]) =>
        unit === "min" || unit === "km" ? `${by} ${unit}` : `${unit}${by}`; // else a currency symbol
</script>

<div class="near-misses">
    {#each misses as miss (miss.criterion)}
        <div class="near-miss">
            <span class="small">
                <span class="muted">Refused only for</span>
                {miss.label}
            </span>
            <span class="steps">
                {#each miss.steps as step (step.raise_by)}
                    <button class="btn ghost compact" onclick={() => onRaise(miss, step.raise_by)}>
                        +{amount(step.raise_by, miss.unit)}
                        <span class="muted num">{step.homes} home{step.homes === 1 ? "" : "s"}</span>
                    </button>
                {/each}
            </span>
        </div>
    {/each}
</div>
