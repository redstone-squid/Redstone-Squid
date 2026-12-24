import { partition } from "es-toolkit";
import * as m from "@/locales/messages.gen";
import { timingTable, type DraftField, type DraftForm } from "./draft-form";

const OPENING = ["opening_width", "opening_height", "opening_depth"];
const CAPTURE = ["capture_width", "capture_height", "capture_depth"];
const SIZES = [...OPENING, ...CAPTURE, "dimensions_approximate", "reported_volume"];
const TIMINGS = [
  "opening_time",
  "closing_time",
  "visible_opening_time",
  "visible_closing_time",
  "opening_reset_time",
  "closing_reset_time",
  "timing_convention",
  "extension_time",
  "retraction_time",
  "extension_reset_time",
  "retraction_reset_time",
];

/** Place fields by ID. A new field keeps its manifest section until the editor places it. */
export function formCards(form: DraftForm, categoryLabel: string, shown: DraftField[]) {
  const cards = [
    { id: "versions", title: m.draftVersions(), ids: ["compatibility", "tested_server"] },
    {
      id: "spec",
      title: categoryLabel,
      ids: [
        "door_orientation",
        "movement_orientation",
        "extension_length",
        ...OPENING,
        "door_expansion",
        "patterns",
        "restrictions",
      ],
    },
    {
      id: "build",
      title: shown.some((field) => TIMINGS.includes(field.id))
        ? m.draftCardSpec()
        : m.draftBuildSize(),
      ids: [...CAPTURE, "dimensions_approximate", "reported_volume", ...TIMINGS],
    },
    {
      id: "about",
      title: m.draftCardAbout(),
      ids: ["display_name", "description", "community_tags", "links"],
    },
    {
      id: "credits",
      title: m.draftCardCredits(),
      ids: ["credits", "completion_date", "completion_evidence"],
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
      const [size, normal] = partition(rest, (field) => SIZES.includes(field.id));
      const [more, fields] = partition(normal, (field) => field.detail && id !== "versions");
      const [first, after] = partition(fields, (field) =>
        ["door_orientation", "movement_orientation"].includes(field.id),
      );
      return { id, title, first, after, size, timings: rows, more };
    });
}
