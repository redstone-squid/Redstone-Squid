<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import CircleHelp from "@lucide/svelte/icons/circle-help";
  import X from "@lucide/svelte/icons/x";
  import { signInRoute } from "@/navigation/site";
  import { buildRoute } from "@/navigation/builds";
  import type {
    BuildDetail,
    CompatibilityEvidence,
    CompatibilityResult,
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
  import Popover from "@/ui/overlays/Popover.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { buildVersionLines, editionLabel, releaseNumber, releaseRangeText } from "./presentation";

  /** What the build page's version form needs: who is reading and the last post's outcome. */
  export type VersionForm = {
    signedIn: boolean;
    notice?: string | null;
    failure?: string | null;
    version?: string;
  };

  /**
   * The releases a build works or fails in. A build nobody has tested since its submission
   * gets one sentence; otherwise each run of releases with the same result is a row, followed
   * by members' unconfirmed results. With `form`, signed-in members say whether it works in a
   * release, and maintainers and moderators settle waiting results; both post to the build page.
   */
  type Props = {
    build: Pick<
      BuildDetail,
      "id" | "compatibility_evidence" | "version_ranges" | "version_spec" | "compatibility"
    >;
    results?: VersionResults;
    form?: VersionForm;
  };
  let { build, results, form }: Props = $props();
  const runs = $derived(build.compatibility_evidence ?? []);
  const pending = $derived(results?.pending ?? []);
  const path = $derived(buildRoute({ id: build.id }).href({ fragment: "versions" }));

  // The common case: the build works in the release it was submitted in, and later releases
  // are only assumed to.
  const builtIn = $derived.by(() => {
    if (pending.length > 0) return undefined;
    const tested = runs.filter((run) => run.result !== "assumed");
    const [run] = tested;
    const [part] = run?.evidence ?? [];
    return tested.length === 1 && run?.evidence.length === 1 && part?.origin === "submission_date"
      ? run
      : undefined;
  });
  const newest = $derived(runs.findLast((run) => run.only_on == null)?.releases.last);

  const badges = {
    works: { tone: "success", label: m.buildVersionsStatusWorks },
    fails: { tone: "danger", label: m.buildVersionsStatusFails },
  } as const satisfies Partial<Record<CompatibilityResult, { tone: string; label: () => string }>>;

  function source(part: CompatibilityEvidence): string {
    const tested = () =>
      part.reported_by == null
        ? m.buildCompatibilityTested()
        : m.buildCompatibilityTestedBy({ name: part.reported_by });
    const origins: Record<string, () => string> = {
      assumed: m.buildCompatibilityAssumed,
      attested: tested,
      incompatible: tested,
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
      // Only a test has a date of its own; the others repeat the submission date.
      ...(part.reported_at == null || !["attested", "incompatible"].includes(part.origin)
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

{#snippet help()}
  {#if runs.length > 0 || pending.length > 0}
    <Popover
      trigger={{ label: m.buildVersionsHelp(), icon: CircleHelp, variant: "quiet", size: "sm" }}
      align="end">{m.buildVersionsHelpText()}</Popover
    >
  {/if}
{/snippet}

<Section id="versions" title={m.buildVersions()} actions={help}>
  <Layout pattern="stack" gap="md">
    {#if form?.notice}<Notice tone="success" role="status">{form.notice}</Notice>{/if}
    {#if form?.failure}<Notice tone="danger" role="alert">{form.failure}</Notice>{/if}
    {#if builtIn}
      {@const release = `${editionLabel(builtIn.releases.first.edition)} ${releaseRangeText(builtIn.releases, true)}`}
      <Text>
        {runs.some((run) => run.result === "assumed")
          ? m.buildVersionsBuiltInUntested({ release })
          : m.buildVersionsBuiltIn({ release })}
      </Text>
    {:else if runs.length > 0 || pending.length > 0}
      <List>
        {#each runs as run (JSON.stringify([run.releases, run.only_on]))}
          {@const badge = run.result === "assumed" ? undefined : badges[run.result]}
          {@const [only] = run.evidence.length === 1 ? run.evidence : []}
          <ListItem
            title={`${editionLabel(run.releases.first.edition)} ${releaseRangeText(run.releases, true)}`}
            description={only && source(only)}
            density="compact"
          >
            {#snippet trailing()}{#if badge}<Badge tone={badge.tone}>{badge.label()}</Badge
                >{/if}{/snippet}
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
    {:else}
      {#each buildVersionLines(build) as summary (summary)}
        <Text>{summary}</Text>
      {/each}
    {/if}
    {#if form?.signedIn}
      <!-- One quiet line: reporting is a side task next to reading the results. -->
      <form method="post" action={path}>
        <input type="hidden" name="intent" value="add" />
        <Layout pattern="cluster" gap="xs" align="center">
          <TextField
            name="version"
            label={m.buildVersionsTriedIn()}
            labelVisibility="beside"
            size="sm"
            width="sm"
            maxlength={80}
            required
            value={form.version ?? (newest ? `${newest.edition} ${releaseNumber(newest)}` : "")}
          />
          <Button type="submit" name="works" value="works" size="sm" variant="quiet" icon={Check}>
            {m.buildVersionsResultWorks()}
          </Button>
          <Button type="submit" name="works" value="fails" size="sm" variant="quiet" icon={X}>
            {m.buildVersionsResultFails()}
          </Button>
        </Layout>
      </form>
    {:else if form}
      <Link href={signInRoute.href({ query: { redirect_to: path } })} variant="standalone">
        {m.buildVersionsSignIn()}
      </Link>
    {/if}
  </Layout>
</Section>
