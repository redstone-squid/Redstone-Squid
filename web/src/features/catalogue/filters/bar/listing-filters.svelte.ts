import type {
  AttachmentKind,
  OpeningChoice,
  RecordCategoryChoices,
  RecordFilterOption,
  SetMatchMode,
} from "@/generated/types.gen";
import { formatAlternatives, formatList } from "@/locales/format";
import * as m from "@/locales/messages.gen";
import { integer, type QueryPatch, type QueryState } from "@/navigation/query";
import { defineRoute } from "@/navigation/route";
import { patternGroupLabel, restrictionTypeLabel } from "@/locales/vocabulary.gen";
import type { ChoiceOption } from "@/ui/forms/field";
import {
  filterFields,
  filtersFor,
  NO_FILTERS,
  SIZE,
  type CatalogueFilters,
  type Measurement,
} from "@/features/catalogue/filters/catalogue-filters";
import {
  assumedRestrictions,
  popularRestrictions,
} from "@/features/catalogue/filters/restriction-names";

/** `builds` counts the builds that have the option, on the builds page. */
export type Option = RecordFilterOption & { builds?: number | null };

export type ListingFiltersProps = {
  url: URL;
  filters: CatalogueFilters;
  choices: Partial<
    Pick<
      RecordCategoryChoices,
      "door_orientations" | "extender_directions" | "extender_lengths" | "flights"
    >
  > & {
    attachments: AttachmentKind[];
    openings: (OpeningChoice | string)[];
  } & Record<"patterns" | "creators" | "tags" | "restrictions", Option[]>;
  /** Whether the choices are still loading, or failed to. */
  pending?: boolean;
  failed?: boolean;
  /** Why the API rejected the opening expression. */
  openingError?: string;
  /** Whether any filter is set, which offers to clear them. */
  filtered: boolean;
  /** Whether builds are listed rather than records. */
  builds?: boolean;
  creatorFilter?: boolean;
  /**
   * Set when the creators load once their panel opens, by calling `load`. Until then
   * `choices.creators` has only the chosen ones, and `any` tells whether there are more.
   */
  creatorList?: { any: boolean; pending: boolean; failed: boolean; load: () => void };
  /** The listing with these restrictions, on a page that assumes some when none are picked. */
  restrictionHref?: (restrictions: string[]) => string;
};

/** Whether an option would match nothing. */
export const unavailable = ({ available, builds }: Pick<Option, "available" | "builds">) =>
  available === false || builds === 0;

/**
 * What the filters of one listing share: its address, its choices, and how both are named.
 * `CatalogueFilterFields` makes one and passes it to the layout of the listed kind of build.
 */
export class ListingFilters {
  readonly #props: () => ListingFiltersProps;

  constructor(props: () => ListingFiltersProps) {
    this.#props = props;
  }

  readonly props = $derived.by(() => this.#props());
  readonly chosen = $derived.by(() => this.props.filters);
  readonly choices = $derived.by(() => this.props.choices);
  readonly kind = $derived.by(() => this.chosen.kind);
  readonly builds = $derived.by(() => this.props.builds ?? false);
  readonly pending = $derived.by(() => this.props.pending ?? false);
  readonly measures = $derived.by(() => filtersFor(this.kind));

  readonly #nav = $derived.by(() => {
    const { url } = this.props;
    return defineRoute(url.pathname, { ...filterFields, page: integer }).at(url);
  });

  /** The restrictions the page assumes until some are picked. */
  readonly assumed = $derived.by(() => (this.builds ? [] : assumedRestrictions(this.kind)));

  /**
   * Chosen tags by name; a tag no listed build carries keeps its slug. All builds together keep
   * the official names, since "Slimeless" is a different restriction on a flying machine.
   */
  readonly names: ReadonlyMap<string, string> = $derived.by(
    () =>
      // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Derived anew, never changed.
      new Map([
        ...[...this.choices.patterns, ...this.choices.restrictions, ...this.choices.tags].map(
          (option) => [option.value, option.name] as const,
        ),
        ...(this.builds && this.kind === null ? [] : popularRestrictions()),
      ]),
  );

  readonly restricted = $derived.by(() => {
    const { restrictions, restriction_match } = this.chosen;
    const { searchParams } = this.props.url;
    return this.builds
      ? restrictions.length > 0 || restriction_match === "exact"
      : searchParams.has("restriction") || searchParams.has("restriction_match");
  });

  /** How many filters are set. */
  readonly activeCount = $derived.by(() => {
    const { main, timings } = this.measures;
    // Each of a movement's measurements is a filter of its own.
    const groups = [...main.map((each) => [each]), SIZE, timings];
    return [
      this.chosen.opening !== "",
      this.chosen.door_orientation !== null,
      this.chosen.extender_direction !== null,
      this.chosen.flight !== null,
      this.chosen.patterns.length > 0,
      this.restricted,
      this.chosen.creators.length > 0,
      this.chosen.tags.length > 0,
      this.chosen.attachments.length > 0,
      ...groups.map((fields) => this.bounded(fields)),
    ].filter(Boolean).length;
  });

  /** The first page of the listing with `changes`. */
  go(changes: QueryPatch<QueryState<typeof filterFields>>): string {
    return this.#nav.update({ ...changes, page: null });
  }

  /** A form that sets `fields` and keeps the rest of the address. */
  form(fields: readonly (keyof typeof filterFields)[]) {
    return this.#nav.form(fields, { page: null });
  }

  /** The first page of the listing with these restrictions, compared as they are now. */
  withRestrictions(restrictions: string[]): string {
    const compared = restrictions.length > 0 || this.chosen.restriction_match === "exact";
    return (
      this.props.restrictionHref?.(restrictions) ??
      this.go({ restriction: restrictions, ...(!compared && { restriction_match: null }) })
    );
  }

  cleared(): string {
    return this.go(this.builds ? { ...NO_FILTERS, q: null } : NO_FILTERS);
  }

  bounded(fields: readonly Measurement[]): boolean {
    return fields.some((field) => this.range(field) !== undefined);
  }

  range(field: Measurement) {
    return this.chosen.measurements.find(({ measurement }) => measurement === field);
  }

  /** One measurement's bounds, such as "4–8" or "≥ 4"; undefined without any. */
  rangeText(field: Measurement): string | undefined {
    const { min = null, max = null } = this.range(field) ?? {};
    if (min === null) return max === null ? undefined : m.recordsFilterAtMost({ value: max });
    if (max === null) return m.recordsFilterAtLeast({ value: min });
    return min === max
      ? m.recordsFilterExactly({ value: min })
      : m.recordsFilterBetween({ min, max });
  }

  /** The chosen values by name, or a count of more than two. */
  named(
    values: string[],
    many: (count: number) => string,
    {
      match = "all",
      name = (value) => this.names.get(value) ?? value,
    }: { match?: SetMatchMode; name?: (value: string) => string } = {},
  ): string {
    if (values.length === 0) return m.recordsFilterAny();
    if (values.length > 2) return many(values.length);
    return (match === "any" ? formatAlternatives : formatList)(values.map(name));
  }

  /**
   * Checkboxes for `list`. A chosen value missing from it still gets one, so applying the panel
   * keeps it, and a chosen option stays enabled, so it can be unchecked.
   *
   * Counts suit "any" and "all". "Exact" also rules out builds with any other tag of the kind,
   * so its counts would promise too much.
   */
  options(
    list: Option[],
    chosen: string[],
    { unknown, counted = false }: { unknown?: string; counted?: boolean } = {},
  ): ChoiceOption[] {
    return [
      ...chosen
        .filter((value) => !list.some((option) => option.value === value))
        .map((value) => ({ value, label: unknown ?? this.names.get(value) ?? value })),
      ...list.map((option) => ({
        value: option.value,
        label: option.name,
        disabled: unavailable(option) && !chosen.includes(option.value),
        count:
          counted && option.builds != null
            ? m.recordsFilterOptionCount({ count: option.builds })
            : undefined,
        group:
          option.pattern_group != null
            ? patternGroupLabel(option.pattern_group)
            : option.restriction_type == null
              ? undefined
              : restrictionTypeLabel(option.restriction_type),
      })),
    ];
  }

  /** Whether the other filters leave nothing to choose; never while the choices load. */
  exhausted(list: Option[]): boolean {
    return !this.pending && list.every(unavailable);
  }
}

/** The unit a measurement is typed in. */
export function unitOf(field: Measurement): string {
  if (field === "speed") return m.recordsFilterBlocksPerSecond();
  if (field === "piston_count") return m.recordsFilterPistons();
  return field.endsWith("_time") ? m.recordsFilterTicks() : m.recordsFilterBlocks();
}
