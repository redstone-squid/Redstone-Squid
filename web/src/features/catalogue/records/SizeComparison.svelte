<script lang="ts">
  import { sortBy } from "es-toolkit";
  import type { CategorySearch, SizeRecord } from "@/generated/types.gen";
  import { formatList, formatNumber } from "@/locales/format";
  import { getLocale } from "@/locales/locale";
  import * as m from "@/locales/messages.gen";
  import { cn } from "@/ui/cn";
  import Heading from "@/ui/content/Heading.svelte";
  import Link from "@/ui/content/Link.svelte";
  import VisuallyHidden from "@/ui/content/VisuallyHidden.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import GridTable from "@/ui/table/GridTable.svelte";
  import Text from "@/ui/content/Text.svelte";
  import { doorOpeningName, openingSides } from "@/features/catalogue/filters/door-opening";
  import { linkPreview } from "@/features/catalogue/links";
  import { openingHref, recordHref } from "./presentation";
  import type { RecordScope } from "./records-route";

  /**
   * The smallest doors of `category` at other sizes. The nearest ones always show. Behind a
   * summary line are a grid of every size up to 8×8 as deep as the category's own, then the
   * larger sizes and the other depths. An empty cell links to its page, which says why nobody
   * holds that size.
   */
  type Props = { category: CategorySearch; recordScope: RecordScope; sizes: SizeRecord[] };
  let { category, recordScope, sizes }: Props = $props();

  type Opening = SizeRecord["opening"];
  const SIDE = 8;

  const own = $derived<Opening>(openingSides(category.opening ?? "") ?? [1, 1, 1]);
  const bySize = $derived(new Map(sizes.map((size) => [size.opening.join("x"), size])));
  const sorted = $derived(
    sortBy(sizes, [(s) => s.opening[0], (s) => s.opening[1], (s) => s.opening[2]]),
  );
  const isOwn = (opening: Opening) => opening.join("x") === own.join("x");
  const beside = $derived(
    sorted.filter(
      ({ opening: [width, height, depth] }) =>
        depth === own[2] && Math.abs(width - own[0]) + Math.abs(height - own[1]) === 1,
    ),
  );
  const nearest = $derived(
    beside.length > 0
      ? beside
      : sorted.filter(
          ({ opening }) => !isOwn(opening) && opening[0] === own[0] && opening[1] === own[1],
        ),
  );
  const larger = $derived(
    sorted.filter(
      ({ opening: [width, height, depth], record_id }) =>
        depth === own[2] && Math.max(width, height) > SIDE && record_id !== null,
    ),
  );
  const otherDepths = $derived(sorted.filter(({ opening }) => opening[2] !== own[2]));

  const hrefOf = (opening: Opening, size: SizeRecord | undefined) =>
    size?.record_id == null
      ? openingHref({ ...category, opening: opening.join("x") }, "smallest", recordScope)
      : recordHref({ ...size, record_id: size.record_id, edition: category.edition }, recordScope);
  const creators = (size: SizeRecord) => [
    ...new Set(size.holders.flatMap((build) => build.creators.map(({ name }) => name))),
  ];
  const nameOf = ([width, height, depth]: Opening) => doorOpeningName(width, height, depth);
  const preview = (size: SizeRecord | undefined) => {
    if (size === undefined) return {};
    // Only a published record has a card.
    return size.record_id === null
      ? { title: formatList(creators(size)) }
      : {
          hoverCard: linkPreview.record(
            { ...size, record_id: size.record_id, edition: category.edition },
            recordScope,
          ),
        };
  };
  const at = (width: number, height: number) => {
    const opening: Opening = [width, height, own[2]];
    return { opening, size: bySize.get(opening.join("x")) };
  };
  const describe = (width: number, height: number) => {
    const { opening, size } = at(width, height);
    return {
      href: hrefOf(opening, size),
      current: isOwn(opening),
      empty: size === undefined,
      ...preview(size),
    };
  };
</script>

{#snippet blocks(size: SizeRecord)}
  {#if size.volume !== null}{m.buildBlocks({ count: size.volume })}{/if}
{/snippet}

{#snippet link(size: SizeRecord)}
  <Link href={hrefOf(size.opening, size)} {...preview(size)}>{nameOf(size.opening)}</Link>
  <Text as="span" size="sm" tone="muted">{@render blocks(size)}</Text>
{/snippet}

{#snippet list(items: SizeRecord[])}
  <Layout as="ul" pattern="grid" min="tile-pair" gap="xs">
    {#each items as size (size.opening.join("x"))}
      <li class="text-sm">
        {#if isOwn(size.opening)}
          <span class="rounded-xs bg-fg text-canvas ring-4 ring-fg" aria-current="true">
            <span aria-hidden="true">📍</span>
            <VisuallyHidden>{m.recordsRegionThisRecord()}</VisuallyHidden>
            {nameOf(size.opening)}
            {@render blocks(size)}
          </span>
        {:else}
          {@render link(size)}
        {/if}
      </li>
    {/each}
  </Layout>
{/snippet}

{#snippet cell(width: number, height: number)}
  {@const { opening, size } = at(width, height)}
  {@const current = isOwn(opening)}
  {@const [first, ...others] = size ? creators(size) : []}
  <span
    class={cn(
      "text-center text-xs leading-tight @4xl:text-start @4xl:leading-normal",
      !current && "text-fg-muted",
    )}
  >
    {#if current}
      <span class="hidden @4xl:inline" aria-hidden="true">📍</span>
      <VisuallyHidden>{m.recordsRegionThisRecord()}</VisuallyHidden>
    {/if}
    <!-- Three sides don't fit a phone's cell on one line. -->
    {doorOpeningName(width, height)}{#if own[2] > 1}<wbr />×{own[2]}{/if}
  </span>
  {#if size && size.volume !== null}
    <span class="text-xs font-semibold whitespace-nowrap @4xl:text-sm @5xl:text-base">
      <span class="@4xl:hidden">{formatNumber(getLocale(), size.volume)}</span>
      <span class="hidden @4xl:inline">{@render blocks(size)}</span>
    </span>
  {/if}
  {#if first !== undefined}
    <span class={cn("hidden truncate text-xs @4xl:block", !current && "text-fg-muted")}>
      {others.length > 0 ? `${first}, …` : first}
    </span>
  {/if}
{/snippet}

<Layout pattern="stack" gap="xs">
  {#if nearest.length > 0}
    <Layout as="ul" pattern="cluster" gap="lg" rowGap="xs">
      {#each nearest as size (size.opening.join("x"))}
        <li class="text-sm">{@render link(size)}</li>
      {/each}
    </Layout>
  {/if}
  <Disclosure summary={m.recordAllSizes()}>
    <Layout pattern="stack" gap="md">
      <GridTable
        caption={m.recordAllSizes()}
        side={SIDE}
        across={m.recordSizesWidth()}
        down={m.recordSizesHeight()}
        {describe}
        {cell}
      />
      {#if larger.length > 0}
        <Heading level={3} size="sm">{m.recordSizesLarger({ side: SIDE })}</Heading>
        {@render list(larger)}
      {/if}
      {#if otherDepths.length > 0}
        <Heading level={3} size="sm">{m.recordSizesDepths()}</Heading>
        {@render list(otherDepths)}
      {/if}
    </Layout>
  </Disclosure>
</Layout>
