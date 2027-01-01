<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import { unwrap } from "@/api-client/api-error";
  import { BrowserApi } from "@/api-client/mutation";
  import { recordsVariants } from "@/generated/sdk.gen";
  import type { RecordVariant, RecordVariants, RecordView } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import { doorOrientationLabel, extenderDirectionLabel } from "@/locales/vocabulary.gen";
  import { pageQueryClient } from "@/ui/lib/query-client";
  import Picker from "@/ui/overlays/Picker.svelte";
  import type { PickerItem } from "@/ui/overlays/props";
  import {
    DOOR_TYPES,
    EXTENDER_DIRECTIONS,
    kindTab,
  } from "@/features/catalogue/filters/catalogue-filters";
  import { categoryRecordsHref } from "@/features/catalogue/filters/category-links";
  import { recordHref } from "./presentation";
  import { recordsRoute } from "./records-route";

  /**
   * Menus that change one part of a record's category, such as its size or restrictions, and
   * open the record there. The version stays, and so does the criterion where the other
   * category has it. Restrictions that no build here meets stay listed but can't be picked.
   *
   * The choices load when a menu first opens. Each menu also links to the records listing
   * filtered to this category, for changing several parts at once or without JavaScript.
   */
  type Props = {
    record: Pick<RecordView, "record_id" | "edition" | "build_kind" | "contenders">;
    /** The scope the page was asked for: `all_time`, a release ID or an alias. */
    scope: string;
    apiBaseUrl: string;
  };
  let { record, scope, apiBaseUrl }: Props = $props();

  const api = $derived(new BrowserApi(apiBaseUrl));
  let opened = $state(false);
  const loaded = createQuery(
    () => ({
      queryKey: ["record-variants", record.record_id, scope],
      queryFn: async ({ signal }) =>
        unwrap(
          await recordsVariants({
            client: api.client,
            path: { record_id: record.record_id },
            query: { version: scope },
            signal,
          }),
        ),
      enabled: opened,
      staleTime: 5 * 60_000,
    }),
    () => pageQueryClient(),
  );
  const status = $derived(
    loaded.isError
      ? m.recordsFilterFailed()
      : loaded.data === undefined && opened
        ? m.recordsFilterLoading()
        : undefined,
  );
  const listing = $derived(
    record.contenders
      ? categoryRecordsHref(record.contenders)
      : recordsRoute(record.edition).href({ query: { kind: kindTab(record.build_kind) } }),
  );

  const orientationLabel = ({ value, name }: RecordVariant): string => {
    const door = DOOR_TYPES.find((type) => type === value);
    const direction = EXTENDER_DIRECTIONS.find((each) => each === value);
    if (door !== undefined) return doorOrientationLabel(door) ?? name;
    return direction === undefined ? name : (extenderDirectionLabel(direction) ?? name);
  };
  const restrictionNote = ({ record: target, selected, replaces }: RecordVariant) => {
    if (selected === true) return m.recordVariantRemove();
    if (!target) return m.recordVariantNone();
    return replaces && replaces.length > 0
      ? m.recordVariantReplaces({ names: formatList(replaces) })
      : undefined;
  };

  type Part = {
    key: keyof RecordVariants;
    label: string;
    itemLabel?: (variant: RecordVariant) => string;
    note?: (variant: RecordVariant) => string | undefined;
  };
  const parts = $derived.by((): Part[] => {
    const kind = record.build_kind;
    return [
      ...(kind === "utility" || kind === "flying_machine"
        ? []
        : [
            {
              key: "sizes" as const,
              label: kind === "extender" ? m.recordVariantLength() : m.doorOpeningLabel(),
            },
          ]),
      ...(kind === "door" || kind === "extender" || kind === "flying_machine"
        ? [
            {
              key: "orientations" as const,
              label: kind === "door" ? m.recordsFilterDoorType() : m.recordsFilterDirection(),
              itemLabel: orientationLabel,
            },
          ]
        : []),
      ...(kind === "flying_machine"
        ? []
        : [{ key: "patterns" as const, label: m.recordsFilterPattern() }]),
      { key: "restrictions", label: m.recordsFilterRestrictions(), note: restrictionNote },
    ];
  });

  // Chosen restrictions lead, since removing one is the other reason to open their menu.
  const items = ({ key, itemLabel, note }: Part): PickerItem[] =>
    (loaded.data?.[key] ?? [])
      .toSorted((a, b) =>
        key === "restrictions" ? Number(b.selected === true) - Number(a.selected === true) : 0,
      )
      .map((variant) => ({
        label: itemLabel?.(variant) ?? variant.name,
        description: note?.(variant),
        current: variant.selected,
        href: variant.record
          ? recordHref(
              { ...variant.record, edition: record.edition },
              { edition: record.edition, scope },
            )
          : undefined,
      }));
</script>

{#each parts as part (part.key)}
  <Picker
    align="start"
    label={part.label}
    trigger={{ label: part.label, size: "sm" }}
    labels={{ search: m.recordsFilterSearch(), empty: m.recordsFilterNoChoices() }}
    items={items(part)}
    {status}
    onopen={() => {
      opened = true;
    }}
    footer={{ label: m.recordVariantListing(), href: listing }}
  />
{/each}
