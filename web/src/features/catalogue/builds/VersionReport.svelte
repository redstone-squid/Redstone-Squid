<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import X from "@lucide/svelte/icons/x";
  import { unwrap } from "@/api-client/api-error";
  import { BrowserApi } from "@/api-client/mutation";
  import type { BuildDetail } from "@/generated/types.gen";
  import { suggestionsGet } from "@/generated/sdk.gen";
  import * as m from "@/locales/messages.gen";
  import { buildRoute } from "@/navigation/builds";
  import Button from "@/ui/actions/Button.svelte";
  import Autocomplete from "@/ui/forms/Autocomplete.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { releaseNumber } from "@/features/catalogue/releases";

  /**
   * A signed-in member's one-line report of whether a build works in a release, posted to the
   * build page. The release field starts at the newest release the build is known to work in
   * (or `version`, after a failed post) and suggests the releases the bot offers.
   */
  type Props = {
    build: Pick<BuildDetail, "id" | "compatibility_evidence">;
    version?: string;
    apiBaseUrl: string;
  };
  let { build, version, apiBaseUrl }: Props = $props();
  const api = $derived(new BrowserApi(apiBaseUrl));
  const path = $derived(buildRoute({ id: build.id }).href({ fragment: "versions" }));
  const newest = $derived(
    (build.compatibility_evidence ?? []).findLast((run) => run.only_on == null)?.releases.last,
  );
</script>

<!-- One quiet line: reporting is a side task next to reading the results. -->
<form method="post" action={path}>
  <input type="hidden" name="intent" value="add" />
  <Layout pattern="cluster" gap="xs" align="center">
    <Autocomplete
      name="version"
      label={m.buildVersionsTriedIn()}
      labelVisibility="beside"
      size="sm"
      width="sm"
      maxlength={80}
      required
      minQueryLength={0}
      value={version ?? (newest ? `${newest.edition} ${releaseNumber(newest)}` : "")}
      labels={{
        suggestions: m.searchSuggestions(),
        loading: m.draftLoadingOptions(),
        error: m.searchSuggestionError(),
        noResults: m.draftNoOptions(),
        count: (count) => m.buildVersionsSuggestionCount({ count }),
      }}
      load={async (q, _cursor, signal) => ({
        items: unwrap(
          await suggestionsGet({
            client: api.client,
            path: { source: "approved_source_versions" },
            query: { q },
            signal,
          }),
        ).items,
      })}
    />
    <Button type="submit" name="works" value="works" size="sm" variant="quiet" icon={Check}>
      {m.buildVersionsResultWorks()}
    </Button>
    <Button type="submit" name="works" value="fails" size="sm" variant="quiet" icon={X}>
      {m.buildVersionsResultFails()}
    </Button>
  </Layout>
</form>
