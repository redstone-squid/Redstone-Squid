<script lang="ts">
  import { buildName, categoryLabel, recordDestination } from "@/features/catalogue/presentation";
  import type { GroupedReport, ReportGroupView, ReportKind } from "@/generated/types.gen";
  import { localizePath } from "@/locales/locale";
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
   * with the build members name. Taking a build down sits behind a disclosure with a reason
   * for its maintainers; the forms post to the page.
   */
  let { groups }: { groups: ReportGroupView[] } = $props();

  const kinds: Record<ReportKind, (count: number) => string> = {
    incorrect_data: (count) => m.reportsIncorrectData({ count }),
    wrong_category: (count) => m.reportsWrongCategory({ count }),
    invalid: (count) => m.reportsInvalid({ count }),
    better_build: (count) => m.reportsBetterBuild({ count }),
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
      href: localizePath(`/builds/${String(build.id)}`),
      field: "build_id",
      id: build.id,
    };
  }
  const detail = (report: GroupedReport) =>
    [
      report.category != null && m.reportsBelongsIn({ category: categoryLabel(report.category) }),
      m.reportsFiledBy({
        reporter: report.reporter ?? m.reportsAnonymous(),
        date: new Date(report.created_at),
      }),
    ]
      .filter(Boolean)
      .join(" · ");
</script>

<Layout pattern="stack" gap="lg">
  {#each groups.map( (group) => ({ group, ...subject(group) }) ) as { group, title, href, field, id } (`${field}:${String(id)}:${group.kind}`)}
    <Card {title} headingLevel={2} {href} eyebrow={kinds[group.kind](group.reports.length)}>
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
        {#if group.kind === "wrong_category"}<Text>{m.reportsCategoryHint()}</Text>{/if}
        <form method="post">
          <input type="hidden" name={field} value={id} />
          <input type="hidden" name="kind" value={group.kind} />
          {#if group.kind === "invalid"}
            <Layout pattern="stack" gap="sm">
              <Disclosure summary={m.reportsTakeDown()}>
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
              <Layout pattern="cluster" gap="xs">
                <Button type="submit" name="action" value="report-dismissed">
                  {m.reportsDismiss()}
                </Button>
              </Layout>
            </Layout>
          {:else}
            <Layout pattern="cluster" gap="xs">
              <Button type="submit" name="action" value="report-fixed" variant="primary">
                {m.reportsFixed()}
              </Button>
              <Button type="submit" name="action" value="report-dismissed">
                {m.reportsDismiss()}
              </Button>
            </Layout>
          {/if}
        </form>
      </Layout>
    </Card>
  {/each}
</Layout>
