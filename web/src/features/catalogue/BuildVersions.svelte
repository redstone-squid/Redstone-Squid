<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import X from "@lucide/svelte/icons/x";
  import { signInRoute } from "@/navigation/site";
  import { buildRoute } from "@/navigation/builds";
  import type {
    BuildDetail,
    CompatibilityEvidence,
    CompatibilityRun,
    VersionResults,
  } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { buildVersions, editionLabel, releaseNumber, releaseRangeText } from "./presentation";

  /** What the build page's version forms need: who is reading and the last post's outcome. */
  export type VersionForm = {
    signedIn: boolean;
    notice?: string | null;
    failure?: string | null;
    version?: string;
  };

  /**
   * The releases a build works or fails in, one row per run of releases with the same result,
   * then members' unconfirmed results. With `form`, signed-in members say whether it works in
   * a row's newest release or in another one, and maintainers and moderators settle waiting
   * results; both post to the build page itself.
   */
  type Props = {
    build: Pick<BuildDetail, "id" | "compatibility_evidence" | "version_ranges" | "version_spec">;
    results?: VersionResults;
    form?: VersionForm;
  };
  let { build, results, form }: Props = $props();
  const runs = $derived(build.compatibility_evidence ?? []);
  const pending = $derived(results?.pending ?? []);
  const path = $derived(buildRoute({ id: build.id }).href({ fragment: "versions" }));
  const id = $props.id();

  type Status = "works" | "assumed" | "fails";
  const statuses = {
    works: { tone: "success", label: m.buildVersionsStatusWorks },
    assumed: { tone: "neutral", label: m.buildVersionsStatusAssumed },
    fails: { tone: "danger", label: m.buildVersionsStatusFails },
  } as const satisfies Record<Status, { tone: string; label: () => string }>;
  const status = (run: CompatibilityRun): Status =>
    !run.compatible
      ? "fails"
      : run.evidence.every((part) => part.origin === "assumed")
        ? "assumed"
        : "works";

  function source(part: CompatibilityEvidence): string {
    const origins: Record<string, () => string> = {
      assumed: () =>
        m.buildCompatibilityAssumed({
          version: part.basis_version ?? releaseRangeText(part.releases, true),
        }),
      attested: m.buildCompatibilityTested,
      incompatible: m.buildCompatibilityTested,
      submission_date: m.buildCompatibilitySubmissionDate,
    };
    return [
      (origins[part.origin] ?? m.buildCompatibilityPreviouslyListed)(),
      ...(part.server_key == null
        ? []
        : [
            part.server_only
              ? m.buildCompatibilityServerOnly({ server: part.server_key })
              : m.buildCompatibilityServer({ server: part.server_key }),
          ]),
      ...(part.reported_by == null ? [] : [m.buildCompatibilityBy({ name: part.reported_by })]),
      // The submission date is already in the page's footer.
      ...(part.reported_at == null || part.origin === "submission_date"
        ? []
        : [m.catalogueDate({ date: part.reported_at })]),
    ].join(" · ");
  }
  const tally = (works: number, fails: number) =>
    [
      ...(works > 0 ? [m.buildVersionsTallyWorks({ count: works })] : []),
      ...(fails > 0 ? [m.buildVersionsTallyFails({ count: fails })] : []),
    ].join(" · ");
</script>

<!-- Every row's buttons share their names, so each is described by its row's question. -->
{#snippet report(version: string, shown: string, key: string)}
  <form method="post" action={path}>
    <input type="hidden" name="intent" value="add" />
    <input type="hidden" name="version" value={version} />
    <Layout pattern="cluster" gap="xs" align="center">
      <Text as="span" size="sm" tone="muted" id={`${id}-${key}`}>
        {m.buildVersionsTried({ version: shown })}
      </Text>
      <Button
        type="submit"
        name="works"
        value="works"
        size="xs"
        variant="quiet"
        icon={Check}
        aria-describedby={`${id}-${key}`}
      >
        {m.buildVersionsResultWorks()}
      </Button>
      <Button
        type="submit"
        name="works"
        value="fails"
        size="xs"
        variant="quiet"
        icon={X}
        aria-describedby={`${id}-${key}`}
      >
        {m.buildVersionsResultFails()}
      </Button>
    </Layout>
  </form>
{/snippet}

<Section id="versions" title={m.buildVersions()}>
  <Layout pattern="stack" gap="md">
    {#if form?.notice}<Notice tone="success" role="status">{form.notice}</Notice>{/if}
    {#if form?.failure}<Notice tone="danger" role="alert">{form.failure}</Notice>{/if}
    {#if runs.length > 0 || pending.length > 0}
      <List>
        {#each runs as run, index (JSON.stringify([run.releases, run.only_on]))}
          {@const shown = statuses[status(run)]}
          {@const [only] = run.evidence.length === 1 ? run.evidence : []}
          {@const newest = run.releases.last}
          <ListItem
            title={`${editionLabel(run.releases.first.edition)} ${releaseRangeText(run.releases, true)}`}
            description={only && source(only)}
            density="compact"
          >
            {#snippet trailing()}<Badge tone={shown.tone}>{shown.label()}</Badge>{/snippet}
            {#if !only}
              <!-- Several kinds of evidence cover the run, so each names the releases it covers. -->
              <Layout pattern="stack" gap="xs">
                {#each run.evidence as part (JSON.stringify(part))}
                  <Text size="sm" tone="muted">
                    {m.buildVersionsEvidence({
                      releases: releaseRangeText(part.releases, true),
                      source: source(part),
                    })}
                  </Text>
                {/each}
              </Layout>
            {/if}
            {#if form?.signedIn}
              {@render report(
                `${newest.edition} ${releaseNumber(newest)}`,
                releaseNumber(newest),
                `run-${index}`,
              )}
            {/if}
          </ListItem>
        {/each}
        {#each pending as result, index (result.version)}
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
            {:else if form?.signedIn}
              {@render report(result.version, result.version, `pending-${index}`)}
            {/if}
          </ListItem>
        {/each}
      </List>
    {:else}
      <!-- Without evidence, the submitter's own words, which is all there is when they never resolved. -->
      <Text>{buildVersions(build) ?? m.buildVersionsNone()}</Text>
    {/if}
    {#if pending.length > 0}
      <Text size="sm" tone="muted">{m.buildVersionsWaitingDescription()}</Text>
    {/if}
    {#if form?.signedIn}
      <form method="post" action={path}>
        <input type="hidden" name="intent" value="add" />
        <Layout pattern="stack" gap="sm">
          <TextField
            name="version"
            label={runs.length > 0 || pending.length > 0
              ? m.buildVersionsOtherRelease()
              : m.buildVersionsRelease()}
            hint={m.buildVersionsReleaseHint()}
            width="sm"
            maxlength={80}
            required
            value={form.version ?? ""}
          />
          <Layout pattern="cluster" gap="xs">
            <Button type="submit" name="works" value="works" icon={Check}>
              {m.buildVersionsResultWorks()}
            </Button>
            <Button type="submit" name="works" value="fails" icon={X}>
              {m.buildVersionsResultFails()}
            </Button>
          </Layout>
        </Layout>
      </form>
    {:else if form}
      <Link href={signInRoute.href({ query: { redirect_to: path } })} variant="standalone">
        {m.buildVersionsSignIn()}
      </Link>
    {/if}
  </Layout>
</Section>
