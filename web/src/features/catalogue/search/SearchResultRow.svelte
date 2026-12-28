<script lang="ts">
  import type { FieldMatch, SearchResultPage } from "@/generated/types.gen";
  import { searchFieldLabel } from "@/locales/vocabulary.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import BuildRow from "@/features/catalogue/builds/BuildRow.svelte";
  import RecordRow from "@/features/catalogue/records/RecordRow.svelte";
  import SpanRow from "@/features/catalogue/records/SpanRow.svelte";
  import { buildLabelParts, buildTitle } from "@/features/catalogue/builds/presentation";
  import { HOLDER_LIMIT } from "@/features/catalogue/records/presentation";
  import ResultVariants from "./ResultVariants.svelte";
  import { metadataHref } from "@/features/catalogue/links";

  type Props = {
    hit: SearchResultPage["items"][number];
    compact?: boolean;
    /** The search, for a record's link to all its variants. Without it variants aren't listed. */
    query?: string;
  };
  let { hit, compact = false, query }: Props = $props();
  const matches = $derived(
    ("record" in hit ? hit.record.evidence : "span" in hit ? hit.span.evidence : hit.evidence) ??
      [],
  );

  // A translation or a stale title must be shown as its own excerpt. Offsets refer
  // to the indexed string and can only be used on an identical displayed value.
  function visible(match: FieldMatch) {
    if ("build" in hit) {
      const label = buildLabelParts(hit.build);
      if (match.field === "creator") return hit.build.creators.some((c) => c.name === match.text);
      if (match.field === "name") return hit.build.given_name != null && label.title === match.text;
      return match.field === "title" && (label.subtitle ?? label.title) === match.text;
    }
    if ("record" in hit) {
      if (match.field === "holder_title") {
        return (hit.record.holders ?? [])
          .slice(0, HOLDER_LIMIT)
          .some(
            (holder) =>
              holder.build_id === match.holder_build_id && buildTitle(holder) === match.text,
          );
      }
      return match.field === "title" && hit.record.catalogue_name.inline === match.text;
    }
    if ("span" in hit)
      return match.field === "title" && hit.span.catalogue_name.inline === match.text;
    return match.field === "title" && hit.metadata.title === match.text;
  }

  const notes = $derived.by(() => {
    // A word often appears in multiple translations, labels and aliases.
    const clues = Object.groupBy(
      matches.filter((match) => (match.spans?.length ?? 0) > 0),
      (match) => match.query_term ?? match.text,
    );
    function preferred(a: FieldMatch, b: FieldMatch) {
      const quality = (a.quality ?? 1) - (b.quality ?? 1);
      if (quality !== 0) return quality > 0 ? a : b;
      if (visible(a) !== visible(b)) return visible(a) ? a : b;
      return a.holder_build_id == null && b.holder_build_id != null ? b : a;
    }
    const selected: FieldMatch[] = [];
    for (const group of Object.values(clues)) {
      if (!group) continue;
      const best = group.reduce(preferred);
      if (!visible(best) || correction(best) != null) selected.push(best);
      if (selected.length === (compact ? 1 : 3)) break;
    }
    return selected;
  });

  function correction(match: FieldMatch) {
    return match.method === "fuzzy" || match.method === "alias" ? match.query_term : null;
  }

  function fieldLabel(match: FieldMatch) {
    if (match.holder_build_id != null) return m.recordHistoryBuild({ id: match.holder_build_id });
    return searchFieldLabel(match.field === "base_title" ? "criterion" : match.field);
  }

  /** Merge overlapping Python code-point offsets before slicing the original text. */
  function segments(text: string, evidence: FieldMatch[], excerpt = false) {
    const spans = evidence.flatMap((match) => match.spans ?? []).toSorted(([a], [b]) => a - b);
    const first = spans[0];
    if (!first) return [{ text, marked: false }];
    const chars = Array.from(text);
    const start = excerpt && chars.length > 80 ? Math.max(0, first[0] - 30) : 0;
    const end = excerpt ? Math.min(start + 80, chars.length) : chars.length;
    const parts: { text: string; marked: boolean }[] = [];
    let cursor = start;
    if (start > 0) parts.push({ text: "…", marked: false });
    for (const [left, right] of spans) {
      if (left >= end) break;
      if (right <= cursor) continue;
      if (cursor < left) parts.push({ text: chars.slice(cursor, left).join(""), marked: false });
      const value = chars.slice(Math.max(left, cursor), Math.min(right, end)).join("");
      const previous = parts.at(-1);
      if (previous?.marked) previous.text += value;
      else parts.push({ text: value, marked: true });
      cursor = right;
    }
    if (cursor < end) parts.push({ text: chars.slice(cursor, end).join(""), marked: false });
    if (end < chars.length) parts.push({ text: "…", marked: false });
    return parts;
  }
</script>

{#snippet marked(text: string, evidence: FieldMatch[], excerpt = false)}
  {#each segments(text, evidence, excerpt) as part, index (index)}{#if part.marked}<mark
        class="forced-highlight font-semibold text-fg">{part.text}</mark
      >{:else}{part.text}{/if}{/each}
{/snippet}

{#snippet highlight(text: string, field: string, holder?: number)}
  {@render marked(
    text,
    matches.filter(
      (m) =>
        m.text === text &&
        m.field === field &&
        (holder === undefined || holder === m.holder_build_id),
    ),
  )}
{/snippet}

{#snippet excerpts()}
  {#each notes as match, index (index)}
    {@const label = fieldLabel(match)}
    {@const typed = correction(match)}
    <Text size="xs" tone="muted">
      {#if label}{label} ·&nbsp;{/if}{#if typed}<bdi>{typed}</bdi> →&nbsp;{/if}<bdi
        lang={match.locale ?? undefined}>{@render marked(match.text, [match], true)}</bdi
      >
    </Text>
  {/each}
{/snippet}

{#if "build" in hit}
  <BuildRow build={hit.build} density={compact ? "compact" : "comfortable"} {highlight}>
    {@render excerpts()}
  </BuildRow>
{:else if "record" in hit}
  <RecordRow record={hit.record} {highlight}>
    {#if query !== undefined}<ResultVariants record={hit.record} {query} />{/if}
    {@render excerpts()}
  </RecordRow>
{:else if "span" in hit}
  <SpanRow record={hit.span} {highlight}>
    {#if query !== undefined}<ResultVariants record={hit.span} {query} />{/if}
    {@render excerpts()}
  </SpanRow>
{:else}
  {@const kind = hit.metadata.metadata_kind}
  {@const label = searchFieldLabel(kind === "showcase" ? "tag" : kind)}
  <ListItem
    href={metadataHref(hit.metadata)}
    description={compact ? undefined : (hit.metadata.description ?? undefined)}
  >
    {#snippet title()}{@render highlight(hit.metadata.title, "title")}{/snippet}
    {#if !compact && label}<Text size="xs" tone="muted">{label}</Text>{/if}
    {@render excerpts()}
  </ListItem>
{/if}
