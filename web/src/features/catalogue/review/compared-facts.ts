import {
  buildSize,
  buildVersionLines,
  catalogueVolume,
} from "@/features/catalogue/builds/presentation";
import { measurement, timing, valueText } from "@/features/catalogue/measurements";
import type { BuildDetail } from "@/generated/types.gen";
import { formatList } from "@/locales/format";
import * as m from "@/locales/messages-workspace.gen";

const known = (sides: { width: number | null; height: number | null; depth: number | null }) =>
  Object.values(sides).some((side) => side !== null);
const listed = (values: string[]) => (values.length > 0 ? formatList(values) : null);

/**
 * What tells builds from one post apart, a row per fact that any of them has. A value is null when
 * the fact is unknown. Builds can lack tags or a description, so those read as none instead.
 */
export function comparedFacts(builds: BuildDetail[]) {
  const row = (
    label: string,
    value: (build: BuildDetail) => string | null,
    missing: string | null = null,
  ) => ({ label, values: builds.map(value), missing });
  const none = m.workspaceNone();
  return [
    row(m.buildDoorSize(), ({ details }) =>
      "door_dimensions" in details && known(details.door_dimensions)
        ? buildSize(details.door_dimensions)
        : null,
    ),
    row(m.catalogueVolume(), catalogueVolume),
    row(m.buildDimensions(), (build) =>
      known(build.dimensions)
        ? measurement(buildSize(build.dimensions), build.dimensions_approximate)
        : null,
    ),
    row(m.buildOpening(), (build) =>
      build.opening_time === null
        ? null
        : valueText(timing(build.opening_time, undefined, build.opening_time_approximate)),
    ),
    row(m.buildClosing(), (build) =>
      build.closing_time === null
        ? null
        : valueText(timing(build.closing_time, undefined, build.closing_time_approximate)),
    ),
    row(m.filesVersions(), (build) => listed(buildVersionLines(build))),
    row(
      m.buildPatterns(),
      ({ details }) => ("patterns" in details ? listed(details.patterns) : null),
      none,
    ),
    row(m.filesRestrictions(), (build) => listed(Object.values(build.restrictions).flat()), none),
    row(m.filesUnofficial(), (build) => listed(build.unofficial_tags ?? []), none),
    row(m.filesCredits(), (build) => listed(build.creators.map(({ name }) => name))),
    row(m.filesDescription(), (build) => build.description, none),
  ]
    .filter(({ values }) => values.some((value) => value !== null))
    .map(({ label, values, missing }) => ({
      label,
      values: values.map((value) => value ?? missing),
    }));
}
