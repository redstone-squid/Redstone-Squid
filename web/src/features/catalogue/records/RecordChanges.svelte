<script lang="ts">
  import ArrowLeft from "@lucide/svelte/icons/arrow-left";
  import Trophy from "@lucide/svelte/icons/trophy";
  import type { RecordHolderChange } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { buildKindLabel } from "@/locales/vocabulary.gen";
  import Button from "@/ui/actions/Button.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Tabs from "@/ui/navigation/Tabs.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import { editionLabel } from "@/features/catalogue/releases";
  import RecentHolderChanges from "./RecentHolderChanges.svelte";
  import {
    changesRoute,
    RECORD_KINDS,
    recordsRoute,
    type Edition,
    type RecordsState,
  } from "./records-route";

  /** The latest records an edition's builds took, newest first, for one kind of build or all. */
  type Props = {
    url: URL;
    edition: Edition;
    kind: RecordsState["kind"];
    scope: string;
    changes: RecordHolderChange[];
  };
  let { url, edition, kind, scope, changes }: Props = $props();
  const nav = $derived(changesRoute(edition).at(url));
  const kinds = $derived(
    RECORD_KINDS.map((each) => ({
      label: each === "all" ? m.recordsKindAll() : buildKindLabel(each),
      href: nav.update({ kind: each === "all" ? null : each }),
      current: each === kind,
    })),
  );
  const back = $derived(
    recordsRoute(edition).href(
      { query: { kind: kind === "all" || kind === "door" ? null : kind } },
      { recordScope: { edition, scope } },
    ),
  );
</script>

<Layout pattern="stack" gap="lg">
  <PageHeader title={m.recordsRecentChanges()} eyebrow={editionLabel(edition)}>
    {#snippet actions()}
      <Button href={back} icon={ArrowLeft} size="sm">{m.recordsReleasesBack()}</Button>
    {/snippet}
  </PageHeader>
  <Tabs label={m.recordBuildKind()} items={kinds} />
  {#if changes.length > 0}
    <RecentHolderChanges {changes} />
  {:else}
    <EmptyState icon={Trophy} title={m.recordsChangesEmpty()} />
  {/if}
</Layout>
