<script lang="ts">
  import CalendarIcon from "@lucide/svelte/icons/calendar";
  import ChevronLeft from "@lucide/svelte/icons/chevron-left";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import X from "@lucide/svelte/icons/x";
  import type { DateValue } from "@internationalized/date";
  import { DateRangePicker, Portal } from "bits-ui";
  import { onMount, tick } from "svelte";
  import { cn } from "@/ui/cn";
  import type { FieldMessages } from "@/ui/forms/field";
  import { floatingPanelClass } from "@/ui/overlays/styles";
  import {
    focusCalendarDay,
    focusFirstSegment,
    formatDateText,
    pageLocale,
    parseDateText,
    pastedText,
    segmentAttributes,
    type DateLabels,
  } from "./dates";
  import FieldFrame from "./FieldFrame.svelte";
  import {
    boxButtonClass,
    boxClass,
    boxInputClass,
    calendarDayClass,
    calendarPageClass,
    calendarSelectClass,
    segmentClass,
  } from "./styles";

  type Bound = { name: string; value: string; label: string };
  type End = "start" | "end";
  const ends: End[] = ["start", "end"];

  /**
   * A span of dates, such as "submitted between", typed as two dates in one box or picked as
   * a range from one calendar. Each bound submits its own `name` as `YYYY-MM-DD`, and its
   * `label` ("From") names its half for screen readers. `separator` ("to") sits between the
   * dates. Either bound may be left empty for an open span; the calendar always picks the
   * start first, so an open start is typed. Validate in the feature.
   */
  type Props = FieldMessages & {
    start: Bound;
    end: Bound;
    separator: string;
    min?: string;
    max?: string;
    disabled?: boolean;
    labels: DateLabels;
    class?: string;
  };
  let {
    start = $bindable(),
    end = $bindable(),
    separator,
    min,
    max,
    disabled,
    labels,
    ...frame
  }: Props = $props();

  let hydrated = $state(false);
  let locale = $state("en");
  onMount(() => {
    locale = pageLocale();
    hydrated = true;
  });
  const bounds = $derived({ start, end });
  const value = $derived({
    start: parseDateText(start.value, false),
    end: parseDateText(end.value, false),
  });
  let panel = $state<HTMLElement | null>(null);
  const groups = $state<Record<End, HTMLElement | null>>({ start: null, end: null });
  // bits-ui only syncs a new value into its segments when the start is set, so a pasted end
  // with no start would not show. Remounting the picker reads both bounds afresh.
  let revision = $state(0);

  const dayClass = cn(
    calendarDayClass,
    "data-selection-start:forced-highlight data-selection-start:bg-accent data-selection-start:text-on-accent",
    "data-selection-end:forced-highlight data-selection-end:bg-accent data-selection-end:text-on-accent",
    "data-highlighted:bg-accent-soft data-range-middle:rounded-none data-range-middle:bg-accent-soft",
  );

  // bits-ui reports every sync as a change, so only a different date is written back.
  function set(which: End, next: DateValue | undefined): void {
    const text = formatDateText(next);
    if (text === bounds[which].value) return;
    if (which === "start") start = { ...start, value: text };
    else end = { ...end, value: text };
  }

  function clear(): void {
    start = { ...start, value: "" };
    end = { ...end, value: "" };
    focusFirstSegment(groups.start);
  }

  // bits-ui ignores paste, which would leave the text inside a segment.
  async function paste(which: End, event: ClipboardEvent): Promise<void> {
    event.preventDefault();
    const pasted = parseDateText(pastedText(event), false);
    if (pasted === undefined) return;
    set(which, pasted);
    revision += 1;
    await tick();
    focusFirstSegment(groups[which]);
  }
</script>

<FieldFrame {...frame}>
  {#snippet children(attributes)}
    <span id={`${attributes.id}-start`} hidden>{start.label}</span>
    <span id={`${attributes.id}-end`} hidden>{end.label}</span>
    <div class={boxClass} data-disabled={disabled === true ? "" : undefined}>
      {#if !hydrated}
        <div class="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 px-3 py-2">
          {#each ends as which (which)}
            {#if which === "end"}<span class="text-fg-muted" aria-hidden="true">{separator}</span
              >{/if}
            <input
              {...attributes}
              id={which === "start" ? attributes.id : undefined}
              aria-labelledby={`${attributes.id}-label ${attributes.id}-${which}`}
              type="date"
              name={bounds[which].name}
              value={bounds[which].value}
              min={which === "end" && start.value !== "" ? start.value : min}
              max={which === "start" && end.value !== "" ? end.value : max}
              {disabled}
              class={cn(boxInputClass, "flex-none")}
            />
          {/each}
        </div>
      {:else}
        {#key revision}
          <DateRangePicker.Root
            class="flex min-w-0 flex-1"
            aria-labelledby={`${attributes.id}-label`}
            {value}
            onStartValueChange={(next) => set("start", next)}
            onEndValueChange={(next) => set("end", next)}
            granularity="day"
            minValue={parseDateText(min, false)}
            maxValue={parseDateText(max, false)}
            {locale}
            {disabled}
            calendarLabel={labels.calendar}
            fixedWeeks
          >
            <div class="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 px-3 py-2 tabular-nums">
              {#each ends as which (which)}
                {#if which === "end"}<span class="text-fg-muted" aria-hidden="true"
                    >{separator}</span
                  >{/if}
                <DateRangePicker.Input type={which}>
                  {#snippet child({ props, segments })}
                    <div
                      {...props}
                      bind:this={groups[which]}
                      role="group"
                      id={which === "start" ? attributes.id : undefined}
                      aria-labelledby={`${attributes.id}-${which}`}
                      class="flex items-center"
                      onpaste={(event) => paste(which, event)}
                    >
                      {#each segments as { part, value: text }, index (index)}
                        <DateRangePicker.Segment {part}>
                          {#snippet child({ props: segment })}<span
                              {...segmentAttributes(part, segment, labels.segments, attributes)}
                              class={segmentClass}>{text}</span
                            >{/snippet}
                        </DateRangePicker.Segment>
                      {/each}
                    </div>
                  {/snippet}
                </DateRangePicker.Input>
              {/each}
            </div>
            {#if (start.value !== "" || end.value !== "") && disabled !== true}<button
                type="button"
                class={cn(boxButtonClass, "w-control")}
                aria-label={labels.clear}
                onclick={clear}><X class="size-4" aria-hidden="true" /></button
              >{/if}
            <DateRangePicker.Trigger
              aria-label={labels.calendar}
              class={cn(boxButtonClass, "w-control")}
              ><CalendarIcon class="size-4" aria-hidden="true" /></DateRangePicker.Trigger
            >
            <Portal>
              <DateRangePicker.Content
                bind:ref={panel}
                sideOffset={4}
                align="end"
                collisionPadding={16}
                role="dialog"
                aria-label={labels.calendar}
                onOpenAutoFocus={(event) => focusCalendarDay(event, panel)}
                class={cn(floatingPanelClass, "p-3")}
              >
                <DateRangePicker.Calendar>
                  {#snippet children({ months, weekdays })}
                    <DateRangePicker.Header class="flex items-center justify-between gap-2">
                      <!-- bits-ui names these buttons in English, so ours replace its aria-label. -->
                      <DateRangePicker.PrevButton>
                        {#snippet child({ props })}<button
                            {...props}
                            aria-label={labels.previousMonth}
                            class={calendarPageClass}
                            ><ChevronLeft class="size-4" aria-hidden="true" /></button
                          >{/snippet}
                      </DateRangePicker.PrevButton>
                      <div class="flex min-w-0 gap-1">
                        <DateRangePicker.MonthSelect
                          aria-label={labels.segments.month}
                          monthFormat="short"
                          class={calendarSelectClass}
                        />
                        <DateRangePicker.YearSelect
                          aria-label={labels.segments.year}
                          class={calendarSelectClass}
                        />
                      </div>
                      <DateRangePicker.NextButton>
                        {#snippet child({ props })}<button
                            {...props}
                            aria-label={labels.nextMonth}
                            class={calendarPageClass}
                            ><ChevronRight class="size-4" aria-hidden="true" /></button
                          >{/snippet}
                      </DateRangePicker.NextButton>
                    </DateRangePicker.Header>
                    {#each months as month (month.value.toString())}
                      <DateRangePicker.Grid class="mt-2 border-collapse select-none">
                        <DateRangePicker.GridHead>
                          <DateRangePicker.GridRow class="flex">
                            {#each weekdays as weekday, index (index)}
                              <DateRangePicker.HeadCell
                                class="w-control-sm text-xs font-normal text-fg-muted"
                                >{weekday}</DateRangePicker.HeadCell
                              >
                            {/each}
                          </DateRangePicker.GridRow>
                        </DateRangePicker.GridHead>
                        <DateRangePicker.GridBody>
                          {#each month.weeks as week, index (index)}
                            <DateRangePicker.GridRow class="flex">
                              {#each week as date (date.toString())}
                                <DateRangePicker.Cell {date} month={month.value} class="p-0">
                                  <DateRangePicker.Day class={dayClass} />
                                </DateRangePicker.Cell>
                              {/each}
                            </DateRangePicker.GridRow>
                          {/each}
                        </DateRangePicker.GridBody>
                      </DateRangePicker.Grid>
                    {/each}
                  {/snippet}
                </DateRangePicker.Calendar>
              </DateRangePicker.Content>
            </Portal>
          </DateRangePicker.Root>
        {/key}
        <input type="hidden" name={start.name} value={start.value} />
        <input type="hidden" name={end.name} value={end.value} />
      {/if}
    </div>
  {/snippet}
</FieldFrame>
