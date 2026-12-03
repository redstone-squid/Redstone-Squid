<script lang="ts">
  import type { RecordEditionReleases } from "@/generated/types.gen";
  import { localizePath } from "@/locales/locale";
  import * as m from "@/locales/messages.gen";
  import { versionScopeLabel } from "@/locales/vocabulary.gen";
  import Picker from "@/ui/overlays/Picker.svelte";
  import type { PickerItem } from "@/ui/overlays/props";
  import { editionLabel, releaseNumber } from "./presentation";
  import { recordReleaseChoices, releasesPath, scopeHref, type Edition } from "./records-route";

  /**
   * The records page's edition and version in one picker. Each edition lists all time and its
   * aliases, then, once hydrated, every release; without JavaScript, the releases page lists
   * them. Picking keeps the filters.
   */
  type Props = { url: URL; edition: Edition; scope: string; editions: RecordEditionReleases[] };
  let { url, edition, scope, editions }: Props = $props();

  const sets = $derived(
    editions.map((entry) => {
      const { edition: each, aliases } = entry;
      const current = each === edition;
      const item = (key: string, label: string, description?: string): PickerItem => ({
        label,
        description,
        href: scopeHref(url, each, key),
        current: current && key === scope,
      });
      // The releases page marks this edition's scope, so only that edition keeps it.
      const kept = new URLSearchParams(
        [...url.searchParams].filter(([key]) => key !== "page" && (current || key !== "scope")),
      );
      return {
        label: editionLabel(each),
        href: scopeHref(url, each, "all_time"),
        current,
        items: [
          item("all_time", versionScopeLabel("all_time")),
          ...aliases.map(({ key, release }) =>
            item(key, key === "up_to_date" ? versionScopeLabel(key) : key, releaseNumber(release)),
          ),
        ],
        rest: recordReleaseChoices(url, entry).map(({ release, href }) => ({
          ...item(String(release.version_id), releaseNumber(release)),
          href,
        })),
        restHref: localizePath(
          kept.size > 0 ? `${releasesPath(each)}?${kept}` : releasesPath(each),
        ),
      };
    }),
  );
  const chosen = $derived(
    sets.flatMap((set) => [...set.items, ...set.rest]).find((item) => item.current)?.label ?? scope,
  );
</script>

<Picker
  label={m.recordsScope()}
  trigger={{
    label: m.recordsScopeCurrent({ edition: editionLabel(edition), version: chosen }),
    size: "sm",
  }}
  labels={{
    sets: m.recordsEdition(),
    search: m.recordsScopeSearch(),
    empty: m.recordsScopeEmpty(),
    more: m.recordsScopeMore(),
  }}
  {sets}
/>
