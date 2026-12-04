<script lang="ts">
  import type { BuildDetail, CompatibilityRun, VersionResults } from "@/generated/types.gen";
  import { localizePath } from "@/locales/locale";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import FormActions from "@/ui/forms/FormActions.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { buildVersions, editionLabel, releaseRangeText } from "./presentation";

  /** What the build page's version forms need: who is reading and the last post's outcome. */
  export type VersionForm = {
    signedIn: boolean;
    notice?: string | null;
    failure?: string | null;
    version?: string;
    works?: string;
  };

  /**
   * The releases a build works or fails in, one row per run of releases with the same evidence,
   * then members' unconfirmed results. With `form`, signed-in members add results and
   * maintainers and moderators settle waiting ones; both post to the build page itself.
   */
  type Props = {
    build: Pick<BuildDetail, "id" | "compatibility_evidence" | "version_ranges" | "version_spec">;
    results?: VersionResults;
    form?: VersionForm;
  };
  let { build, results, form }: Props = $props();
  const runs = $derived(build.compatibility_evidence ?? []);
  const pending = $derived(results?.pending ?? []);
  const path = $derived(localizePath(`/builds/${build.id}`));

  type Status = "works" | "assumed" | "fails";
  const statuses = {
    works: { tone: "success", label: m.buildVersionsStatusWorks },
    assumed: { tone: "neutral", label: m.buildVersionsStatusAssumed },
    fails: { tone: "danger", label: m.buildVersionsStatusFails },
  } as const satisfies Record<Status, { tone: string; label: () => string }>;
  const status = (run: CompatibilityRun): Status =>
    run.origin === "incompatible" ? "fails" : run.origin === "assumed" ? "assumed" : "works";

  function source(run: CompatibilityRun): string {
    const origins: Record<string, () => string> = {
      assumed: () =>
        m.buildCompatibilityAssumed({
          version: run.basis_version ?? releaseRangeText(run.releases, true),
        }),
      attested: m.buildCompatibilityTested,
      incompatible: m.buildCompatibilityTested,
      submission_date: m.buildCompatibilitySubmissionDate,
    };
    return [
      (origins[run.origin] ?? m.buildCompatibilityPreviouslyListed)(),
      ...(run.server_key == null
        ? []
        : [
            run.server_only
              ? m.buildCompatibilityServerOnly({ server: run.server_key })
              : m.buildCompatibilityServer({ server: run.server_key }),
          ]),
      ...(run.reported_by == null ? [] : [m.buildCompatibilityBy({ name: run.reported_by })]),
      // The submission date is already in the page's footer.
      ...(run.reported_at == null || run.origin === "submission_date"
        ? []
        : [m.catalogueDate({ date: run.reported_at })]),
    ].join(" · ");
  }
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
    {#if runs.length > 0 || pending.length > 0}
      <List>
        {#each runs as run (JSON.stringify(run))}
          {@const shown = statuses[status(run)]}
          <ListItem
            title={`${editionLabel(run.releases.first.edition)} ${releaseRangeText(run.releases, true)}`}
            description={source(run)}
            density="compact"
          >
            {#snippet trailing()}<Badge tone={shown.tone}>{shown.label()}</Badge>{/snippet}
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
              <form method="post" action={`${path}#versions`}>
                <input type="hidden" name="intent" value="decide" />
                <input type="hidden" name="version" value={result.version} />
                <Layout pattern="cluster" gap="xs">
                  <Button type="submit" name="outcome" value="works" size="sm">
                    {m.buildVersionsConfirmWorks()}
                  </Button>
                  <Button type="submit" name="outcome" value="fails" size="sm">
                    {m.buildVersionsConfirmFails()}
                  </Button>
                  <Button type="submit" name="outcome" value="reject" size="sm" variant="quiet">
                    {m.buildVersionsReject()}
                  </Button>
                </Layout>
              </form>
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
      <Disclosure summary={m.buildVersionsAdd()} open={Boolean(form.failure)}>
        <form method="post" action={`${path}#versions`}>
          <input type="hidden" name="intent" value="add" />
          <Layout pattern="stack" gap="md">
            <TextField
              name="version"
              label={m.buildVersionsRelease()}
              hint={m.buildVersionsReleaseHint()}
              width="sm"
              maxlength={80}
              required
              value={form.version ?? ""}
            />
            <ChoiceGroup
              name="works"
              label={m.buildVersionsResult()}
              variant="inline"
              required
              value={form.works ?? ""}
              options={[
                { value: "works", label: m.buildVersionsResultWorks() },
                { value: "fails", label: m.buildVersionsResultFails() },
              ]}
            />
            <FormActions>
              {#snippet primary()}
                <Button type="submit" variant="primary">{m.buildVersionsAdd()}</Button>
              {/snippet}
            </FormActions>
          </Layout>
        </form>
      </Disclosure>
    {:else if form}
      <Link
        href={`${localizePath("/sign-in")}?redirect_to=${encodeURIComponent(`${path}#versions`)}`}
        variant="standalone"
      >
        {m.buildVersionsSignIn()}
      </Link>
    {/if}
  </Layout>
</Section>
