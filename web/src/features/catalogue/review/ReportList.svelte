<script lang="ts">
  import { buildKindLabel } from "@/locales/vocabulary.gen";
  import { buildEditRoute, buildRoute } from "@/navigation/builds";
  import { buildName } from "@/features/catalogue/builds/presentation";
  import { recordDestination } from "@/features/catalogue/records/presentation";
  import type { GroupedReport, ReportGroupView, ReportKind } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import List from "@/ui/data/List.svelte";
  import TextareaField from "@/ui/forms/TextareaField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";

  /**
   * Members' reports, one card per build or record and kind, with what each member said. A
   * decision closes every report in the card. A record's card lists its holders, to compare
   * with the build members name. Taking a build down sends an optional reason to its
   * maintainers; the forms post to the page.
   */
  let { groups }: { groups: ReportGroupView[] } = $props();

  const kinds: Record<ReportKind, () => string> = {
    incorrect_data: m.reportsIncorrectData,
    wrong_category: m.reportsWrongCategory,
    invalid: m.reportsInvalid,
    better_build: m.reportsBetterBuild,
  };
  /** What a group's card names and links to, and the field its decision form posts. */
  function subject({ build, record }: ReportGroupView) {
    if (record)
      return {
        title: record.catalogue_name.inline,
        href: recordDestination(record).href(),
        field: "record_id",
        id: record.record_id,
      };
    if (!build) throw new Error("A report group names a build or a record.");
    return {
      title: buildName(build),
      href: buildRoute({ id: build.id }).href(),
      field: "build_id",
      id: build.id,
    };
  }
  const detail = (report: GroupedReport) =>
    [
      report.category != null && m.reportsBelongsIn({ category: buildKindLabel(report.category) }),
      m.reportsFiledBy({
        reporter: report.reporter ?? m.reportsAnonymous(),
        date: new Date(report.created_at),
      }),
    ]
      .filter(Boolean)
      .join(" · ");
</script>

{#snippet dismiss()}
  <Button type="submit" name="action" value="report-dismissed">{m.reportsDismiss()}</Button>
{/snippet}

<Layout pattern="stack" gap="lg">
  {#each groups.map( (group) => ({ group, ...subject(group) }) ) as { group, title, href, field, id } (`${field}:${String(id)}:${group.kind}`)}
    <Card {title} headingLevel={2} {href} eyebrow={kinds[group.kind]()}>
      <Layout pattern="stack" gap="md">
        {#if group.record && group.record.holder_builds.length > 0}
          <Layout pattern="stack" gap="xs">
            {#each group.record.holder_builds as build (build.id)}
              <Text>{m.reportsHeldBy({ build: buildName(build) })}</Text>
            {/each}
          </Layout>
        {/if}
        <List>
          {#each group.reports as report (report.id)}
            <ListItem title={report.note ?? m.reportsNoDetails()} description={detail(report)} />
          {/each}
        </List>
        <form method="post">
          <input type="hidden" name={field} value={id} />
          <input type="hidden" name="kind" value={group.kind} />
          {#if group.kind === "invalid"}
            <Layout pattern="stack" gap="sm">
              <Layout pattern="cluster" gap="xs">{@render dismiss()}</Layout>
              <Disclosure summary={m.reportsTakeDownOpen()}>
                <Layout pattern="stack" gap="sm">
                  <TextareaField
                    name="reason"
                    label={m.reportsTakeDownReason()}
                    hint={m.reportsTakeDownHint()}
                    maxlength={2000}
                  />
                  <Layout pattern="cluster" gap="xs">
                    <Button type="submit" name="action" value="report-take-down" variant="danger">
                      {m.reportsTakeDown()}
                    </Button>
                  </Layout>
                </Layout>
              </Disclosure>
            </Layout>
          {:else}
            <Layout pattern="cluster" gap="xs">
              {#if group.build}
                <Button href={buildEditRoute({ id: group.build.id }).href()}>
                  {m.submissionEditBuild()}
                </Button>
              {/if}
              <Button type="submit" name="action" value="report-fixed" variant="primary">
                {m.reportsFixed()}
              </Button>
              {@render dismiss()}
            </Layout>
          {/if}
        </form>
      </Layout>
    </Card>
  {/each}
</Layout>
