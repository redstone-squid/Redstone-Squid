import { partition } from "es-toolkit";
import * as m from "@/locales/messages.gen";
import { timingTable, type DraftField, type DraftForm } from "./draft-form";

const OPENING = ["opening_width", "opening_height", "opening_depth"];
const DOOR_TIMING = [
  "opening_time",
  "closing_time",
  "visible_opening_time",
  "visible_closing_time",
  "opening_reset_time",
  "closing_reset_time",
  "timing_convention",
];
/** What the build does, in the order its maker would describe it, for each category with a shape. */
const SPECS: Record<string, string[]> = {
  door: ["door_orientation", ...OPENING, "door_expansion", ...DOOR_TIMING],
  entrance: [...OPENING, ...DOOR_TIMING],
  extender: [
    "movement_orientation",
    "extension_length",
    "extension_time",
    "retraction_time",
    "extension_reset_time",
    "retraction_reset_time",
  ],
};

/**
 * The form's cards for a category, placing the `shown` fields by ID. A field no card names keeps
 * the manifest's section as a card of its own, so a new field always appears. A card's durations
 * come as table rows, and the fields most submitters skip as `more`.
 */
export function formCards(form: DraftForm, category: string, shown: DraftField[]) {
  const cards = [
    { id: "spec", title: m.draftCardSpec(), ids: SPECS[category] ?? [] },
    {
      id: "build",
      title: m.draftCardBuild(),
      ids: [
        "capture_width",
        "capture_height",
        "capture_depth",
        "reported_volume",
        "compatibility",
        "tested_server",
      ],
    },
    {
      id: "tags",
      title: m.draftTagsTitle(),
      ids: ["patterns", "restrictions", "community_tags"],
    },
    {
      id: "about",
      title: m.draftCardAbout(),
      ids: [
        "display_name",
        "credits",
        "description",
        "completion_date",
        "completion_evidence",
        "links",
      ],
    },
  ];
  const placed = new Set(cards.flatMap((card) => card.ids));
  return [
    ...cards.map(({ id, title, ids }) => ({
      id,
      title,
      fields: ids.flatMap((field) => shown.find((item) => item.id === field) ?? []),
    })),
    ...form.sections.map((section) => ({
      id: `section-${section.id}`,
      title: section.title,
      fields: section.fields.filter((field) => shown.includes(field) && !placed.has(field.id)),
    })),
  ]
    .filter((card) => card.fields.length > 0)
    .map(({ id, title, fields: all }) => {
      const { rows, rest } = timingTable(all);
      const [more, fields] = partition(rest, (field) => field.detail);
      return { id, title, timings: rows, fields, more };
    });
}
