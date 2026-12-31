import * as m from "@/locales/messages.gen";
import type { DraftField, DraftForm, FieldValue } from "./draft-form";
import { readStrings } from "./draft-form";
import type { formCards } from "./draft-layout";

type Answers = Record<string, NonNullable<FieldValue> | null>;
type Card = ReturnType<typeof formCards>[number];

/** One fact about a build: a field, or fields that read and are changed together. */
export type Fact = {
  id: string;
  label: string;
  layout: "field" | "size" | "timings";
  fields: DraftField[];
  /** The card's timings, for a `timings` fact. */
  timings: Card["timings"];
  /** It is only worth a line once answered. */
  optional: boolean;
};

const SIZE_LABELS: Record<string, () => string> = {
  capture_width: m.draftBuildSize,
  tile_opening_width: m.draftTileOpening,
  tile_width: m.draftTileSize,
};

/** The facts of the form's cards, in the order the editor asks for them. */
export function draftFacts(cards: Card[], category: string): Fact[] {
  const single = (field: DraftField): Fact => ({
    id: field.id,
    label: field.label,
    layout: "field",
    fields: [field],
    timings: [],
    optional: field.detail,
  });
  return cards.flatMap((card) => [
    ...card.first.map(single),
    ...card.sizes.map((fields): Fact => ({
      id: fields[0]?.id ?? card.id,
      label:
        SIZE_LABELS[fields[0]?.id ?? ""]?.() ??
        (category === "entrance" ? m.draftEntranceDimensions() : m.draftDoorDimensions()),
      layout: "size",
      fields,
      timings: [],
      optional: false,
    })),
    ...(card.timings.length > 0
      ? [
          {
            id: `${card.id}-timings`,
            label: m.draftTimingsLabel(),
            layout: "timings" as const,
            fields: card.timings.flatMap((row) => row.cells.map(({ field }) => field)),
            timings: card.timings,
            optional: false,
          },
        ]
      : []),
    ...card.after.map(single),
    ...card.more.map(single),
  ]);
}

/** A fact's answers: the names someone picked from a list, or lines of text. */
export type FactValue = { kind: "names" | "lines"; items: string[] };

/** What `answers` say about a fact, without items when they say nothing. */
export function factValue(form: DraftForm, fact: Fact, answers: Answers): FactValue {
  const shown = (field: DraftField): string | null => {
    const value = form.display(field, form.value(field, answers));
    const flag = field.approximate_field;
    return value !== null && flag !== null && answers[flag] === true
      ? m.buildApproximateMeasurement({ value })
      : value;
  };
  const given = (items: (string | null)[]) => items.filter((item) => item !== null);
  if (fact.layout === "timings")
    return {
      kind: "lines",
      items: given(
        fact.fields.map((field) => {
          const value = shown(field);
          return value === null ? null : m.draftFact({ label: field.label, value });
        }),
      ),
    };
  if (fact.layout === "size") {
    const volume = fact.fields.find((field) => field.id.endsWith("volume"));
    const axes = fact.fields.filter((field) => field.value_kind === "integer" && field !== volume);
    const sides = axes.map((field) => form.display(field, answers[field.id]));
    const size = sides.some((side) => side !== null)
      ? sides.map((side) => side ?? m.buildDimensionUnknown()).join(" × ")
      : null;
    const blocks = volume && answers[volume.id];
    return {
      kind: "lines",
      items: given([
        size !== null && answers.dimensions_approximate === true && volume !== undefined
          ? m.buildApproximateMeasurement({ value: size })
          : size,
        typeof blocks === "number" ? m.buildBlocks({ count: blocks }) : null,
      ]),
    };
  }
  const [field] = fact.fields;
  if (field === undefined) return { kind: "lines", items: [] };
  const beside = form.companions(field).filter((item) => item.id !== field.approximate_field);
  if (field.control === "multi_choice") {
    // A tag being proposed has a description too, so it isn't a plain name.
    const names = (item: DraftField) => {
      const chosen = readStrings(answers[item.id]);
      return chosen.length > 0 ? chosen.map((name) => form.display(item, [name])) : [shown(item)];
    };
    return { kind: "names", items: given([field, ...beside].flatMap(names)) };
  }
  return { kind: "lines", items: given([shown(field), ...beside.map(shown)]) };
}
