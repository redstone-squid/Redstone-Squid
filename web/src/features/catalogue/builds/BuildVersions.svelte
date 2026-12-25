<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import X from "@lucide/svelte/icons/x";
  import type { Snippet } from "svelte";
  import { signInRoute } from "@/navigation/site";
  import { buildRoute } from "@/navigation/builds";
  import type { BuildDetail, CompatibilityEvidence, VersionResults } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { buildVersionLines } from "./presentation";
  import { editionLabel, releaseRangeText } from "@/features/catalogue/releases";

  /** The outcome of the build page's last version post. */
  export type VersionForm = {
    notice?: string | null;
    failure?: string | null;
  };

  /**
   * Where a build works, such as "Java 1.21.5+". Later releases count until someone reports a
   * failure, so only what limits that line is listed below it: releases it fails in, results
   * that hold on one server, and members' unconfirmed results. With `form`, maintainers and
   * moderators settle waiting results on the build page, and `report` (a signed-in member's
   * `VersionReport`) shows below; without `report`, a sign-in link takes its place.
   */
  type Props = {
    build: Pick<
      BuildDetail,
      "id" | "compatibility_evidence" | "version_ranges" | "version_spec" | "compatibility"
    >;
    results?: VersionResults;
    form?: VersionForm;
    report?: Snippet;
  };
  let { build, results, form, report }: Props = $props();
  const limits = $derived(
    (build.compatibility_evidence ?? [])
      .filter((run) => run.result === "fails" || run.only_on != null)
      .flatMap((run) => run.evidence.map((part) => ({ part, fails: run.result === "fails" }))),
  );
  const pending = $derived(results?.pending ?? []);
  const path = $derived(buildRoute({ id: build.id }).href({ fragment: "versions" }));

  /** Who reported a result, when, and on which server. */
  const source = (part: CompatibilityEvidence): string =>
    [
      ...(part.reported_by == null
        ? []
        : [m.buildCompatibilityTestedBy({ name: part.reported_by })]),
      ...(part.server_key == null
        ? []
        : [
            part.server_only
              ? m.buildCompatibilityServerOnly({ server: part.server_key })
              : m.buildCompatibilityServer({ server: part.server_key }),
          ]),
      ...(part.reported_at == null ? [] : [m.catalogueDate({ date: part.reported_at })]),
    ].join(" · ");
  const tally = (works: number, fails: number) =>
    [
      ...(works > 0 ? [m.buildVersionsTallyWorks({ count: works })] : []),
      ...(fails > 0 ? [m.buildVersionsTallyFails({ count: fails })] : []),
    ].join(" · ");
</script>

<Section id="versions" title={m.buildVersions()}>
  <Layout pattern="stack" gap="md">
    {#if form?.notice}<Notice tone="success" role="status">{form.notice}</Notice>{/if}
    {#if form?.failure}<Notice tone="danger" role="alert">{form.failure}</Notice>{/if}
    {#each buildVersionLines(build) as line (line)}<Text>{line}</Text>{/each}
    {#if limits.length > 0 || pending.length > 0}
      <List>
        {#each limits as { part, fails } (JSON.stringify(part))}
          <ListItem
            title={`${editionLabel(part.releases.first.edition)} ${releaseRangeText(part.releases, true)}`}
            description={source(part)}
            density="compact"
          >
            {#snippet trailing()}<Badge tone={fails ? "danger" : "success"}
                >{fails ? m.buildVersionsStatusFails() : m.buildVersionsStatusWorks()}</Badge
              >{/snippet}
          </ListItem>
        {/each}
        {#each pending as result (result.version)}
          <ListItem
            title={result.version}
            description={tally(result.works, result.fails)}
            density="compact"
          >
            {#snippet trailing()}<Badge tone="warning">{m.buildVersionsStatusPending()}</Badge
              >{/snippet}
            {#if results?.can_decide && form}
              <form method="post" action={path}>
                <input type="hidden" name="intent" value="decide" />
                <input type="hidden" name="version" value={result.version} />
                <Layout pattern="cluster" gap="xs">
                  <Button type="submit" name="outcome" value="works" size="xs" icon={Check}>
                    {m.buildVersionsConfirmWorks()}
                  </Button>
                  <Button type="submit" name="outcome" value="fails" size="xs" icon={X}>
                    {m.buildVersionsConfirmFails()}
                  </Button>
                  <Button type="submit" name="outcome" value="reject" size="xs" variant="quiet">
                    {m.buildVersionsReject()}
                  </Button>
                </Layout>
              </form>
            {/if}
          </ListItem>
        {/each}
      </List>
    {/if}
    {#if report}
      {@render report()}
    {:else if form}
      <Link href={signInRoute.href({ query: { redirect_to: path } })} variant="standalone">
        {m.buildVersionsSignIn()}
      </Link>
    {/if}
  </Layout>
</Section>
