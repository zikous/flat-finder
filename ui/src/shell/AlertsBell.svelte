<script lang="ts">
    import { Popover } from "bits-ui";
    import { api } from "../connection/api";
    import type { Alert } from "../connection/types";

    let { unseen = $bindable(0) }: { unseen?: number } = $props();
    let alerts = $state<Alert[]>([]);

    async function opened(open: boolean) {
        if (!open) return;
        alerts = (await api.alerts()).items;
        if (unseen) {
            await api.alertsSeen();
            unseen = 0;
        }
    }

    const when = (iso: string) => new Date(iso).toLocaleString("en-GB", { dateStyle: "short", timeStyle: "short" });
</script>

<Popover.Root onOpenChange={opened}>
    <Popover.Trigger class="bell" aria-label={unseen ? `${unseen} new alerts` : "Alerts"}>
        Alerts{#if unseen}<span class="count">{unseen}</span>{/if}
    </Popover.Trigger>
    <Popover.Portal>
        <Popover.Content class="popover alerts" sideOffset={8} align="end">
            <h3>Alerts</h3>
            {#if alerts.length === 0}
                <p class="muted small">Nothing yet. Watch a search to be told about new matches and price drops.</p>
            {:else}
                <ul>
                    {#each alerts as alert (alert.id)}
                        <li class:unread={!alert.seen}>
                            <a class="btn compact" href={`#/search/${alert.search_id}`}>{alert.message}</a>
                            <span class="muted small">{when(alert.created_at)}</span>
                        </li>
                    {/each}
                </ul>
            {/if}
        </Popover.Content>
    </Popover.Portal>
</Popover.Root>
