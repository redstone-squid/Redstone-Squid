<script lang="ts">
  import ChevronLeft from "@lucide/svelte/icons/chevron-left";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import Button from "@/ui/actions/Button.svelte";
  import { cn } from "@/ui/cn";

  import { inputClass } from "@/ui/forms/styles";

  type Page = { label: string; href: string; current?: boolean; name?: string };

  /**
   * Links between pages of a listing. Previous and next keep their places at either end and
   * are shown disabled when there is no page in that direction; the control disappears when
   * there is only one page.
   *
   * `pages` adds numbered links for listings addressed by offset. `name` is each link's full
   * accessible name, such as "Page 3", and `null` marks skipped pages with an ellipsis. `jump`
   * is a GET form that opens the page typed over the current number, for when pages are
   * skipped. Below 32rem it replaces the numbered links and reads "Page 5 of 16", with
   * `before` and `after` around the field.
   *
   * `position` is the listing's size and the index this page starts at, for scripts that
   * number single items.
   */
  type Jump = {
    action: string;
    hidden: [string, string][];
    page: number;
    last: number;
    label: string;
    before: string;
    after: string;
  };

  type Props = {
    prevHref?: string | null;
    nextHref?: string | null;
    pages?: (Page | null)[];
    jump?: Jump;
    position?: { start: number; total: number };
    labels: { nav: string; previous: string; next: string };
    class?: string;
  };
  let {
    prevHref = null,
    nextHref = null,
    pages = [],
    jump,
    position,
    labels,
    class: className,
  }: Props = $props();
  const visible = $derived(prevHref !== null || nextHref !== null || pages.length > 1);
  const skips = $derived(pages.includes(null));
  // Keep the numbers on small screens unless the jump field can replace them.
  const jumpReplacesLinks = $derived(
    jump !== undefined && pages.some((page) => page?.current === true),
  );
  const wordClass = $derived(cn(pages.length > 1 && "@max-lg:sr-only"));
</script>

{#snippet jumpForm({ action, hidden, page, last, label, before, after }: Jump)}
  <form method="get" {action} class="flex items-center gap-2 text-sm text-fg-muted">
    {#each hidden as [name, value], index (index)}<input type="hidden" {name} {value} />{/each}
    <span class="@lg:hidden" aria-hidden="true">{before}</span>
    <!-- A number field checks the range without a script, and its iPhone keyboard has a Go key.
         Without autocomplete="off", Back would restore the number typed here. -->
    <input
      type="number"
      name="page"
      value={page}
      min="1"
      max={last}
      required
      autocomplete="off"
      enterkeyhint="go"
      aria-label={label}
      aria-current="page"
      class={cn(
        inputClass,
        "field-sizing-content min-h-control-sm w-16 px-2 text-center font-semibold tabular-nums",
        "supports-[field-sizing:content]:w-auto supports-[field-sizing:content]:min-w-10",
        "no-spinner",
      )}
    />
    <span class="@lg:hidden" aria-hidden="true">{after}</span>
  </form>
{/snippet}

{#if visible}
  <nav
    data-pagination
    data-start={position?.start}
    data-total={position?.total}
    aria-label={labels.nav}
    class={cn("@container min-w-0 print:hidden", className)}
  >
    <div class="flex flex-wrap items-center justify-between gap-3">
      <Button
        size="sm"
        href={prevHref ?? ""}
        disabled={prevHref === null}
        rel="prev"
        data-hotkey="["
        icon={ChevronLeft}><span class={wordClass}>{labels.previous}</span></Button
      >
      {#if pages.length > 1}
        <ol class="flex flex-wrap items-center gap-1">
          {#each pages as page, index (page?.href ?? index)}
            {#if page === null}
              <li
                class={cn("px-1 text-sm text-fg-muted", jumpReplacesLinks && "@max-lg:hidden")}
                aria-hidden="true"
              >
                …
              </li>
            {:else}
              {@const field = page.current === true ? jump : undefined}
              {#if field !== undefined}
                <li class={cn(!skips && "@lg:hidden")}>{@render jumpForm(field)}</li>
              {/if}
              {#if field === undefined || !skips}
                <li class={cn(jumpReplacesLinks && "@max-lg:hidden")}>
                  <Button
                    size="sm"
                    variant="quiet"
                    href={page.href}
                    class="current:forced-highlight current:bg-selected current:font-semibold"
                    aria-label={page.name}
                    aria-current={page.current === true ? "page" : undefined}>{page.label}</Button
                  >
                </li>
              {/if}
            {/if}
          {/each}
        </ol>
      {/if}
      <Button
        size="sm"
        href={nextHref ?? ""}
        disabled={nextHref === null}
        rel="next"
        data-hotkey="]"
        iconEnd={ChevronRight}><span class={wordClass}>{labels.next}</span></Button
      >
    </div>
  </nav>
{/if}
