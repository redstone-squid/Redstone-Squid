<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import { unwrap } from "@/api-client/api-error";
  import { BrowserApi } from "@/api-client/mutation";
  import { minecraftVersionsList } from "@/generated/sdk.gen";
  import type {
    MinecraftVersionsListResponse,
    PageAnchor,
    VersionDetail,
  } from "@/generated/types.gen";
  import { lowercase } from "@/navigation/query";
  import * as m from "@/locales/messages.gen";
  import { pageQueryClient } from "@/ui/lib/query-client";
  import Picker from "@/ui/overlays/Picker.svelte";
  import { buildsRoute } from "./builds-route";
  import { editionLabel, releaseNumber } from "@/features/catalogue/releases";

  /**
   * The builds page's edition and version in one picker, like the records page's. Each edition
   * offers any version, then every release once hydrated. The releases load when the picker is
   * first approached, since most visits never open it. Picking keeps the filters.
   */
  type Props = {
    url: URL;
    edition?: "Java" | "Bedrock";
    version?: string;
    apiBaseUrl: string;
  };
  let { url, edition, version, apiBaseUrl }: Props = $props();

  let wanted = $state(false);
  const releases = createQuery(
    () => ({
      queryKey: ["build-scope-releases", apiBaseUrl],
      enabled: wanted || version !== undefined,
      staleTime: 30 * 60_000,
      queryFn: async ({ signal }) => {
        const client = new BrowserApi(apiBaseUrl).client;
        const versions: VersionDetail[] = [];
        let next: PageAnchor | null = {};
        do {
          const page: MinecraftVersionsListResponse = unwrap(
            await minecraftVersionsList({ client, query: { ...next, page_size: 50 }, signal }),
          );
          versions.push(...page.items);
          next = page.next;
        } while (next);
        return versions;
      },
    }),
    () => pageQueryClient(),
  );

  const nav = $derived(buildsRoute.at(url));
  const href = (scope: { edition: "Java" | "Bedrock" | null; version: string | null }) =>
    nav.update({
      edition: scope.edition === null ? null : lowercase(scope.edition),
      version: scope.version,
      page: null,
    });
  const release = $derived(
    releases.data?.find(
      (each) => releaseNumber(each) === version && each.edition === (edition ?? each.edition),
    ),
  );
  // A version without an edition in the address still belongs to one.
  const shown = $derived(edition ?? release?.edition);
  const sets = $derived([
    {
      label: m.buildsScopeAny(),
      href: href({ edition: null, version: null }),
      current: shown === undefined,
      items: [
        {
          label: m.buildsScopeAnyVersion(),
          href: href({ edition: null, version: null }),
          current: shown === undefined,
        },
      ],
    },
    ...(["Java", "Bedrock"] as const).map((each) => ({
      label: editionLabel(each),
      href: href({ edition: each, version: null }),
      current: shown === each,
      items: [
        {
          label: m.buildsScopeAnyVersion(),
          href: href({ edition: each, version: null }),
          current: shown === each && version === undefined,
        },
      ],
      rest: (releases.data ?? [])
        .filter((v) => v.edition === each)
        .map((v) => ({
          label: v.display_name,
          href: href({ edition: each, version: releaseNumber(v) }),
          current: v.id === release?.id,
        })),
    })),
  ]);
  const current = $derived(
    shown === undefined
      ? m.buildsScopeAny()
      : m.recordsScopeCurrent({
          edition: editionLabel(shown),
          version:
            version === undefined ? m.buildsScopeAnyVersion() : (release?.display_name ?? version),
        }),
  );
</script>

<!-- svelte-ignore a11y_no_static_element_interactions -->
<div class="contents" onpointerover={() => (wanted = true)} onfocusin={() => (wanted = true)}>
  <Picker
    label={m.recordsScope()}
    trigger={{ label: current, size: "sm" }}
    labels={{
      sets: m.recordsEdition(),
      search: m.recordsScopeSearch(),
      empty: releases.isError ? m.recordsFilterFailed() : m.recordsScopeEmpty(),
    }}
    {sets}
  />
</div>
