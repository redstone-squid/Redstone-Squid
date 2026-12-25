<script lang="ts">
  import Search from "@lucide/svelte/icons/search";
  import ArrowRight from "@lucide/svelte/icons/arrow-right";
  import Check from "@lucide/svelte/icons/check";
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import { onMount } from "svelte";
  import Button from "@/ui/actions/Button.svelte";
  import { cn } from "@/ui/cn";
  import { boxClass, boxInputClass } from "@/ui/forms/styles";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import {
    triggerButtonProps,
    type OverlayTrigger,
    type PickerItem,
    type PickerSet,
  } from "./props";
  import { floatingPanelClass } from "./styles";

  /**
   * A button that opens a list of links to pick one from, such as a version. The panel is a
   * native popover, so the links work without JavaScript.
   *
   * Hydrated, a list longer than eight gains a search box that narrows it by label and
   * description; arrow keys move between the box and the links, and Enter in the box follows
   * the first match. With several `sets`, a switch picks the list: a link to the set's page
   * without JavaScript, and in place once hydrated, so picking from another set is one load.
   *
   * `onopen` lets a caller load the items on demand, with `status` standing in for the list
   * until they arrive. `footer` is a link below the list, always there to follow.
   */
  type Props = {
    trigger: OverlayTrigger;
    /** The panel's accessible name. */
    label: string;
    align?: "start" | "end";
    /** `sets` names the switch; `more` is the link to a set's `restHref`. */
    labels: { search: string; empty: string; sets?: string; more?: string };
    onopen?: () => void;
    status?: string;
    footer?: { label: string; href: string };
  } & ({ items: PickerItem[]; sets?: never } | { sets: PickerSet[]; items?: never });
  let { trigger, label, align = "end", labels, onopen, status, footer, ...list }: Props = $props();
  const id = $props.id();

  let hydrated = $state(false);
  onMount(() => {
    hydrated = true;
  });

  const sets = $derived<PickerSet[]>(
    list.sets ?? [{ label, href: "", current: true, items: list.items }],
  );
  // svelte-ignore state_referenced_locally
  let chosen = $state(
    String(
      Math.max(
        0,
        sets.findIndex((set) => set.current === true),
      ),
    ),
  );
  const set = $derived(sets[Number(chosen)] ?? sets[0] ?? { label, href: "", items: [] });
  const all = $derived(hydrated ? [...set.items, ...(set.rest ?? [])] : set.items);

  let query = $state("");
  const searching = $derived(
    hydrated && sets.some((each) => each.items.length + (each.rest?.length ?? 0) > 8),
  );
  const matches = (item: PickerItem) => {
    const text = query.trim().toLocaleLowerCase();
    return [item.label, item.description ?? ""].some((part) =>
      part.toLocaleLowerCase().includes(text),
    );
  };
  const shown = $derived(searching ? all.filter(matches) : all);

  let panel = $state<HTMLElement>();
  let search = $state<HTMLInputElement>();
  const links = () => [...(panel?.querySelectorAll<HTMLAnchorElement>("[data-pick]") ?? [])];

  function opened(event: ToggleEvent): void {
    if (event.newState !== "open") return;
    onopen?.();
    search?.focus();
  }

  // The links form one list: arrows step through it, and up from the first returns to the box.
  function step(event: KeyboardEvent): void {
    const items = links();
    if (event.target === search) {
      if (event.key === "ArrowDown") items[0]?.focus();
      else if (event.key === "Enter") items[0]?.click();
      else return;
    } else {
      const at = items.indexOf(event.target as HTMLAnchorElement);
      if (at === -1) return;
      const next = {
        ArrowDown: Math.min(at + 1, items.length - 1),
        ArrowUp: at - 1,
        Home: 0,
        End: items.length - 1,
      }[event.key];
      if (next === undefined) return;
      if (next < 0) search?.focus();
      else items[next]?.focus();
    }
    event.preventDefault();
  }

  const itemClass = cn(
    "flex min-h-control-sm w-full items-center gap-3 rounded-xs px-3 py-2 text-start text-fg no-underline pointer-coarse:min-h-control",
    "hover:bg-surface-muted focus-visible:bg-surface-muted focus-visible:outline-none",
    "current:forced-highlight current:bg-surface-muted",
  );
</script>

<div class="w-fit">
  <Button {...triggerButtonProps(trigger)} iconEnd={ChevronDown} popovertarget={id}
    >{trigger.label}</Button
  >
  <!-- The popover follows its button directly, so browsers add no implicit aria-details. -->
  <div
    bind:this={panel}
    {id}
    popover="auto"
    role="dialog"
    tabindex="-1"
    aria-label={label}
    data-align={align}
    ontoggle={opened}
    onkeydown={step}
    class={cn(
      floatingPanelClass,
      "w-[min(20rem,calc(100vw-2rem))] p-2 not-open:opacity-0",
      align === "start" ? "dropdown-start" : "dropdown-end",
    )}
  >
    <!-- A display utility on the popover itself would show it while closed. -->
    <div class="grid gap-2">
      {#if sets.length > 1}
        {#if hydrated}
          <SegmentedControl
            mode="radio"
            name={`${id}-set`}
            label={labels.sets ?? label}
            items={sets.map((each, index) => ({ label: each.label, value: String(index) }))}
            bind:value={chosen}
            class="w-full"
          />
        {:else}
          <SegmentedControl
            label={labels.sets ?? label}
            items={sets.map((each) => ({
              label: each.label,
              href: each.href,
              current: each === set,
            }))}
          />
        {/if}
      {/if}
      {#if searching}
        <div class={cn(boxClass, "min-h-control-sm items-center gap-2 ps-3")}>
          <Search class="size-4 shrink-0 text-fg-muted" aria-hidden="true" />
          <input
            bind:this={search}
            bind:value={query}
            type="search"
            aria-label={labels.search}
            aria-controls={`${id}-list`}
            class={cn(boxInputClass, "py-1.5 pe-3")}
          />
        </div>
      {/if}
      <ul id={`${id}-list`} aria-label={set.label} class="max-h-[min(24rem,60vh)] overflow-y-auto">
        {#each shown as item (item.href ?? item.label)}
          <li>
            <!-- Without href an anchor is a placeholder link, which can't be focused or followed. -->
            <a
              href={item.href}
              data-pick={item.href === undefined ? undefined : ""}
              aria-disabled={item.href === undefined ? "true" : undefined}
              role={item.href === undefined ? "link" : undefined}
              aria-current={item.current === true ? "true" : undefined}
              class={cn(itemClass, item.href === undefined && "text-fg-muted hover:bg-transparent")}
            >
              <span class="flex-1">{item.label}</span>
              {#if item.description !== undefined}
                <span class="text-fg-muted">{item.description}</span>
              {/if}
              <Check
                class={cn("size-4 shrink-0", item.current !== true && "invisible")}
                aria-hidden="true"
              />
            </a>
          </li>
        {/each}
      </ul>
      {#if status !== undefined || (hydrated && shown.length === 0)}
        <p role="status" class="px-3 py-2 text-fg-muted">{status ?? labels.empty}</p>
      {/if}
      {#if footer}
        <a href={footer.href} class={cn(itemClass, "border-t border-line text-accent")}>
          <span class="flex-1">{footer.label}</span>
          <ArrowRight class="size-4 shrink-0" aria-hidden="true" />
        </a>
      {/if}
      {#if !hydrated && set.restHref !== undefined && (set.rest?.length ?? 0) > 0}
        <a href={set.restHref} class={cn(itemClass, "border-t border-line text-accent")}>
          <span class="flex-1">{labels.more}</span>
          <ArrowRight class="size-4 shrink-0" aria-hidden="true" />
        </a>
      {/if}
    </div>
  </div>
</div>
