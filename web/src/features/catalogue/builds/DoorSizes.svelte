<script lang="ts">
  import { createQuery, keepPreviousData } from "@tanstack/svelte-query";
  import { Debounced } from "runed";
  import { onMount } from "svelte";
  import { unwrap } from "@/api-client/api-error";
  import { BrowserApi } from "@/api-client/mutation";
  import { buildsOpening } from "@/generated/sdk.gen";
  import type {
    ExpandableSummary,
    OpeningAxisRange,
    OpeningCheck,
    PublicBuildSummary,
  } from "@/generated/types.gen";
  import { timeUnit } from "@/locales/durations";
  import * as m from "@/locales/messages.gen";
  import { metricLabel, timing } from "@/features/catalogue/measurements";
  import { doorOpeningName } from "@/features/catalogue/filters/door-opening";
  import { buildRoute } from "@/navigation/builds";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import StatGroup from "@/ui/data/StatGroup.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { isPlainClick } from "@/ui/lib/navigation";
  import { pageQueryClient } from "@/ui/lib/query-client";
  import SupportedSizes from "./SupportedSizes.svelte";
  import { buildHref } from "./presentation";

  /**
   * The sizes an expandable door supports, and its volume and timings at one of them, starting from
   * `check`.
   *
   * Hydrated with `apiBaseUrl`, it measures each size as it is typed and keeps the address in step.
   * Before that, and when a request fails, a GET form does the same with a button.
   */
  type Props = {
    build: Pick<PublicBuildSummary, "id" | "catalogue_name">;
    scaling: ExpandableSummary;
    check: OpeningCheck;
    apiBaseUrl?: string;
  };
  let { build, scaling, check: initial, apiBaseUrl }: Props = $props();

  type Side = "width" | "height" | "depth";
  const typedAs = ([width, height, depth]: [number, number, number]): Record<Side, string> => ({
    width: String(width),
    height: String(height),
    depth: String(depth),
  });
  // svelte-ignore state_referenced_locally
  let typed = $state(typedAs(initial.opening ?? [1, 1, 1]));
  let form = $state<HTMLFormElement>();
  let live = $state(false);
  onMount(() => {
    live = apiBaseUrl !== undefined;
  });

  /** The typed opening, or nothing while a side is empty or isn't a size. */
  const wanted = $derived.by(() => {
    const sides = [typed.width, typed.height, typed.depth].map((side) => side.trim());
    return sides.every((side) => /^[1-9]\d{0,5}$/.test(side)) ? sides.join("x") : undefined;
  });
  const opening = new Debounced(() => wanted, 250);
  const start = $derived(initial.opening?.join("x"));
  const api = $derived(new BrowserApi(apiBaseUrl ?? ""));
  const measuring = createQuery(
    () => ({
      queryKey: ["door-opening", build.id, opening.current],
      queryFn: async ({ signal }) =>
        unwrap(
          await buildsOpening({
            client: api.client,
            path: { build_id: build.id },
            query: { opening: opening.current },
            signal,
          }),
        ),
      enabled: live && opening.current !== undefined,
      initialData: opening.current === start ? initial : undefined,
      staleTime: 5 * 60_000,
      placeholderData: keepPreviousData,
    }),
    () => pageQueryClient(),
  );
  // An unfinished size keeps the last answer, which names its own.
  // svelte-ignore state_referenced_locally
  let check = $state.raw(initial);
  $effect(() => {
    if (measuring.data === undefined || measuring.isPlaceholderData) return;
    check = measuring.data;
    const { opening: at } = measuring.data;
    if (at == null || (at.join("x") === start && location.search === "")) return;
    const [width, height, depth] = at;
    const address = buildRoute({ id: build.id }).from(new URL(location.href), {
      query: { width, height, depth: depth === 1 ? null : depth },
      fragment: location.hash.slice(1),
    });
    history.replaceState(history.state, "", address);
  });

  function pick(event: MouseEvent, nearest: [number, number, number]): void {
    if (!live || !isPlainClick(event)) return;
    event.preventDefault();
    typed = typedAs(nearest);
    // The link goes away once its size is measured.
    form?.querySelector<HTMLInputElement>("input:not([type=hidden])")?.focus();
  }
  const target = $derived(buildRoute({ id: build.id }).form(["width", "height", "depth"], {}));
  const at = $derived(check.at);
  const name = (opening: [number, number, number]) => doorOpeningName(...opening);

  const fixed = (side: OpeningAxisRange | null) =>
    side?.minimum != null && side.minimum === side.maximum;
  const fields = $derived.by(() => {
    // Which sides to ask for doesn't change while one is being typed.
    if (initial.opening == null) return [];
    const [width, height, depth] = initial.opening;
    const sides: { name: Side; label: string; side: OpeningAxisRange | null; value: number }[] = [
      { name: "width", label: m.draftExpansionWidth(), side: scaling.width, value: width },
      { name: "height", label: m.draftExpansionHeight(), side: scaling.height, value: height },
      // Nearly every door is one block deep, so depth is asked for only when it can differ.
      ...(depth !== 1 || (scaling.depth !== null && !fixed(scaling.depth))
        ? [
            {
              name: "depth" as const,
              label: m.draftExpansionDepth(),
              side: scaling.depth,
              value: depth,
            },
          ]
        : []),
    ];
    return sides;
  });
  const measured = $derived.by(() => {
    if (at?.supported !== true) return [];
    const timings = [
      { key: "opening_time", ticks: at.opening_time },
      { key: "closing_time", ticks: at.closing_time },
      { key: "visible_opening_time", ticks: at.visible_opening_time },
      { key: "visible_closing_time", ticks: at.visible_closing_time },
      { key: "opening_reset_time", ticks: at.opening_reset_time },
      { key: "closing_reset_time", ticks: at.closing_reset_time },
    ].flatMap(({ key, ticks }) => (ticks == null ? [] : [{ key, ticks }]));
    const unit = timeUnit(timings.map(({ ticks }) => ticks));
    return [
      ...(at.volume == null
        ? []
        : [{ label: m.catalogueVolume(), value: m.buildBlocks({ count: at.volume }) }]),
      ...timings.map(({ key, ticks }) => ({ label: metricLabel(key), value: timing(ticks, unit) })),
    ];
  });
</script>

<Layout pattern="stack" gap="sm" id="door-sizes">
  <SupportedSizes {build} {scaling} />
  {#if check.opening != null}
    <form
      bind:this={form}
      method="get"
      action="{target.action}#door-sizes"
      aria-label={m.doorSizesPick()}
      onsubmit={(event) => {
        if (live && !measuring.isError) event.preventDefault();
      }}
    >
      <Layout pattern="cluster" gap="sm" align="end">
        {#each target.hidden as [key, value] (key)}<input type="hidden" name={key} {value} />{/each}
        {#each fields as field (field.name)}
          {#if fixed(field.side) && field.value === field.side?.minimum}
            <input type="hidden" name={field.name} value={typed[field.name]} />
          {:else}
            <TextField
              name={field.name}
              label={field.label}
              bind:value={typed[field.name]}
              inputmode="numeric"
              pattern="[1-9][0-9]*"
              required
              autocomplete="off"
              size="sm"
              width="xs"
            />
          {/if}
        {/each}
        {#if !live || measuring.isError}
          <Button type="submit" size="sm">{m.doorSizesCalculate()}</Button>
        {/if}
      </Layout>
    </form>
    <Layout pattern="stack" gap="sm" aria-live="polite" aria-busy={measuring.isFetching}>
      {#if at == null}
        {@const nearest = check.nearest ?? []}
        <Layout pattern="cluster" gap="xs" align="baseline">
          <Text as="span" size="sm">{m.doorSizesCannot({ opening: name(check.opening) })}</Text>
          {#if nearest.length > 0}<Text as="span" size="sm">{m.doorSizesNearest()}</Text>{/if}
          {#each nearest as opening, index (index)}
            <Text as="span" size="sm"
              ><Link
                href={buildHref(build.id, opening, "door-sizes")}
                onclick={(event: MouseEvent) => {
                  pick(event, opening);
                }}>{name(opening)}</Link
              ></Text
            >
          {/each}
        </Layout>
      {:else if !at.supported}
        <Text size="sm">{m.doorSizesMightReachDetail({ opening: name(at.opening) })}</Text>
      {:else}
        <Text size="sm" tone="muted"
          >{at.variant == null
            ? m.doorSizesCalculatedAt({ opening: name(at.opening) })
            : m.doorSizesCalculatedVariant({
                opening: name(at.opening),
                variant: at.variant,
              })}</Text
        >
        {#if measured.length > 0}
          <StatGroup layout="inline" items={measured} />
        {:else}
          <Text size="sm">{m.doorSizesNothingKnown()}</Text>
        {/if}
      {/if}
    </Layout>
  {/if}
</Layout>
