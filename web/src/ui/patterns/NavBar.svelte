<script lang="ts">
  import MenuIcon from "@lucide/svelte/icons/menu";
  import type { Snippet } from "svelte";
  import Button from "@/ui/actions/Button.svelte";
  import { cn } from "@/ui/cn";
  import { floatingPanelClass } from "@/ui/overlays/styles";

  /**
   * The body of a site header: the `home` link with the site's logo, the primary `links`, and `actions` such as
   * the language menu and the user menu. `current` marks the page's section. `pinned` sits at
   * the end of the bar at every width, for status the visitor should see at a glance, such as
   * a notification bell.
   *
   * When the bar is too narrow for the links (measured on the bar, not the window), they
   * collapse behind a button named `menuLabel`. The list is a native popover in that layout
   * and plain inline links otherwise, so it is one navigation landmark that works without
   * JavaScript; links stay in the Tab order, with no menu roles or arrow keys. On the
   * narrowest bars the button shows only its icon. In the menu, the actions wrap below the
   * links and the last one, usually the account, sits at the end of its row.
   */
  type Props = {
    home: { label: string; href: string; logo?: string };
    links: { label: string; href: string; current?: boolean }[];
    children?: Snippet;
    actions?: Snippet;
    pinned?: Snippet;
    /** Names the navigation landmark. */
    label: string;
    menuLabel: string;
    class?: string;
  };
  let {
    home,
    links,
    children,
    actions,
    pinned,
    label,
    menuLabel,
    class: className,
  }: Props = $props();
  const id = $props.id();
</script>

<div class={cn("@container min-w-0", className)}>
  <!-- The pinned slot sits as close to the actions as they sit to each other; only the home
       link keeps its distance from the rest. -->
  <div class="flex items-center justify-between gap-x-1 py-2">
    <a
      href={home.href}
      class="me-2 inline-flex shrink-0 items-center gap-2 rounded-sm font-bold whitespace-nowrap no-underline @4xl:me-3 pointer-coarse:min-h-control"
    >
      {#if children}{@render children()}{:else if home.logo !== undefined}<img
          class="size-8"
          src={home.logo}
          width="32"
          height="32"
          alt=""
        />{/if}{home.label}
    </a>
    <nav aria-label={label} class="ms-auto min-w-0 @4xl:flex-1 print:hidden">
      <Button
        variant="quiet"
        class="@4xl:hidden"
        icon={MenuIcon}
        popovertarget={`${id}-links`}
        aria-controls={`${id}-links`}><span class="@max-sm:sr-only">{menuLabel}</span></Button
      >
      <!-- Follows its button directly, so browsers add no implicit aria-details. -->
      <div
        id={`${id}-links`}
        popover="auto"
        data-align="end"
        class={cn(
          floatingPanelClass,
          "dropdown-end max-h-[80dvh] w-72 overflow-auto p-1.5 @max-4xl:not-open:opacity-0",
          "@4xl:popover-inline @4xl:flex @4xl:min-w-0 @4xl:items-center @4xl:justify-between @4xl:gap-1 @4xl:motion-safe:transition-none",
        )}
      >
        <ul class="grid gap-0.5 @4xl:flex @4xl:shrink-0 @4xl:items-center @4xl:gap-1">
          {#each links as link (link.href)}
            <li>
              <a
                href={link.href}
                aria-current={link.current === true ? "page" : undefined}
                class={cn(
                  "flex min-h-control-sm items-center rounded-xs px-3 py-2 text-base no-underline hover:bg-surface-muted hover:text-fg active:shadow-pressed @4xl:px-2 @4xl:text-fg-muted pointer-coarse:min-h-control",
                  // The open menu marks the current page with a filled row; the bar underlines it.
                  "current:forced-highlight current:font-semibold current:text-fg @max-4xl:current:bg-accent-soft @4xl:current:underline",
                )}>{link.label}</a
              >
            </li>
          {/each}
        </ul>
        {#if actions}
          <div
            class="flex flex-wrap items-center gap-2 @max-4xl:mt-1.5 @max-4xl:border-t @max-4xl:border-line @max-4xl:pt-2 @max-4xl:*:last:ms-auto @4xl:min-w-0 @4xl:flex-nowrap @4xl:gap-1"
          >
            {@render actions()}
          </div>
        {/if}
      </div>
    </nav>
    {#if pinned}<div class="flex shrink-0 items-center gap-1.5 print:hidden">
        {@render pinned()}
      </div>{/if}
  </div>
</div>
