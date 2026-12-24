<script lang="ts">
  import { Tabs as Primitive } from "bits-ui";
  import type { Snippet } from "svelte";
  import { cn } from "@/ui/cn";

  type LinkTab = {
    label: string;
    href: string;
    current?: boolean;
    count?: string;
    disabled?: boolean;
  };
  type PanelTab = { id: string; label: string; count?: string; disabled?: boolean };

  /**
   * Switches between views. Scrolls sideways when tabs overflow, starting at a current link where
   * the browser supports `scroll-initial-target`.
   *
   * In `link` mode (the default) each tab is a link, for listings whose view lives in the URL,
   * such as search scopes; it works without JavaScript and Back returns to the previous view.
   * A disabled link tab renders without an href, for a view that does not exist. `end` sits at
   * the row's end, such as a picker that narrows every tab's view; the tabs scroll beside it.
   *
   * `panel` mode switches in-page content that needs no URL, rendering `panel(tab)` for the
   * selected tab. Arrow keys move between tabs and select them. Without JavaScript only the
   * first panel shows, so use it for alternatives, not for content found nowhere else.
   */
  type Props = { label: string; class?: string } & (
    | { mode?: "link"; items: LinkTab[]; end?: Snippet }
    | { mode: "panel"; items: PanelTab[]; value?: string; panel: Snippet<[PanelTab]> }
  );
  let {
    label,
    class: className,
    value = $bindable(),
    ...props
  }: Props & { value?: string } = $props();

  const tabClass = cn(
    "flex min-h-control shrink-0 cursor-pointer items-center gap-2 border-b-2 border-transparent px-3 text-sm font-medium whitespace-nowrap text-fg-muted no-underline hover:not-aria-disabled:text-fg",
    "current:border-accent current:forced-highlight current:text-fg",
    "aria-selected:border-accent aria-selected:forced-highlight aria-selected:text-fg",
    "disabled:cursor-not-allowed disabled:opacity-60 aria-disabled:cursor-not-allowed aria-disabled:opacity-60",
  );
</script>

{#snippet tabLabel(tab: { label: string; count?: string })}
  {tab.label}
  {#if tab.count !== undefined}<span
      class="rounded-xs bg-surface-muted px-1.5 text-xs text-fg-muted">{tab.count}</span
    >{/if}
{/snippet}

{#if props.mode === "panel"}
  {@const { items, panel } = props}
  <Primitive.Root
    bind:value={() => value ?? items[0]?.id ?? "", (next) => (value = next)}
    class={cn("grid min-w-0 gap-4", className)}
  >
    <div data-indicator class="min-w-0 border-b border-line">
      <Primitive.List aria-label={label} class="-mb-px flex gap-1 overflow-x-auto">
        {#each items as tab (tab.id)}
          <Primitive.Trigger value={tab.id} disabled={tab.disabled} class={tabClass}
            >{@render tabLabel(tab)}</Primitive.Trigger
          >
        {/each}
      </Primitive.List>
    </div>
    {#each items as tab (tab.id)}
      <Primitive.Content value={tab.id} class="min-w-0">{@render panel(tab)}</Primitive.Content>
    {/each}
  </Primitive.Root>
{:else}
  <div class={cn("flex min-w-0 items-end gap-3 border-b border-line", className)}>
    <nav aria-label={label} class="min-w-0 flex-1">
      <ul class="-mb-px flex gap-1 overflow-x-auto">
        {#each props.items as tab (tab.href)}
          <li class="shrink-0">
            <a
              href={tab.disabled === true ? undefined : tab.href}
              role={tab.disabled === true ? "link" : undefined}
              aria-disabled={tab.disabled === true ? "true" : undefined}
              aria-current={tab.current === true ? "page" : undefined}
              class={tabClass}>{@render tabLabel(tab)}</a
            >
          </li>
        {/each}
      </ul>
    </nav>
    {#if props.end}<div class="shrink-0 self-center">{@render props.end()}</div>{/if}
  </div>
{/if}

<style>
  a[aria-current] {
    scroll-initial-target: nearest;
  }

  /*
   * In panel mode the accent line under the selected tab slides to the next one. The list
   * draws it, anchored to the selected tab; `anchor-scope` keeps each list's anchor its own.
   * Without anchor positioning, the tab's own border marks it and the change is instant.
   */
  @supports (anchor-scope: all) {
    [data-indicator] > :global([role="tablist"]) {
      position: relative;
      anchor-scope: --selected-tab;
    }
    [data-indicator] :global([role="tab"][aria-selected="true"]) {
      anchor-name: --selected-tab;
      border-bottom-color: transparent;
    }
    /* A border, not a background, so forced colors keep it. */
    [data-indicator] > :global([role="tablist"]::after) {
      content: "";
      position: absolute;
      position-anchor: --selected-tab;
      top: calc(anchor(bottom) - 2px);
      left: anchor(left);
      right: anchor(right);
      border-bottom: 2px solid var(--color-accent);
    }
    @media (prefers-reduced-motion: no-preference) {
      [data-indicator] > :global([role="tablist"]::after) {
        transition-property: left, right;
        transition-duration: var(--duration-normal);
        transition-timing-function: var(--ease-standard);
      }
    }
  }
</style>
