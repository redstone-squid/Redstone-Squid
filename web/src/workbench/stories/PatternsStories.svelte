<script lang="ts">
  import * as m from "@/locales/messages-patterns.gen";
  import Bell from "@lucide/svelte/icons/bell";
  import Blocks from "@lucide/svelte/icons/blocks";
  import Ellipsis from "@lucide/svelte/icons/ellipsis";
  import Pencil from "@lucide/svelte/icons/pencil";
  import Trophy from "@lucide/svelte/icons/trophy";
  import Button from "@/ui/actions/Button.svelte";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Avatar from "@/ui/data/Avatar.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import StickyBar from "@/ui/patterns/StickyBar.svelte";
  import RelatedLinks from "@/ui/patterns/RelatedLinks.svelte";
  import NavBar from "@/ui/patterns/NavBar.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import SplitLayout from "@/ui/patterns/SplitLayout.svelte";
  import NavList from "@/ui/navigation/NavList.svelte";
  import Variant from "./Variant.svelte";
  import Story from "./Story.svelte";

  // A frame readers can drag narrower, to watch a layout collapse at its own width. It clips
  // rather than scrolls, so the wheel keeps scrolling the page.
  const resizableFrame =
    "max-w-full min-w-0 resize-x overflow-hidden rounded-md border border-dashed border-line-strong p-4";
</script>

<Story name="PageHeader" source="patterns/PageHeader" description={m.storyPageHeaderDescription()}>
  <PageHeader title={m.navRecords()} />
  <PageHeader
    title={m.storyCopperBolt55()}
    eyebrow={m.trialDoor()}
    description={m.storyAFastFlush55Door()}
    breadcrumbs={{
      label: m.storyBreadcrumb(),
      items: [{ label: m.navBuilds(), href: "#pageheader" }, { label: m.storyCopperBolt55() }],
    }}
  >
    {#snippet media()}<Avatar name="CircuitSage" size="lg" />{/snippet}
    {#snippet byline()}<Text size="sm" tone="muted">CircuitSage</Text>{/snippet}
    {#snippet meta()}<Badge tone="success" dot>{m.storyApproved()}</Badge>{/snippet}
    {#snippet actions()}<Button icon={Pencil}>{m.storyEdit()}</Button>{/snippet}
    {#snippet notice()}<Notice tone="warning">{m.storyPendingReviewByStaff()}</Notice>{/snippet}
  </PageHeader>
  <PageHeader title={m.storyCopperBolt55()} description={m.storyAFastFlush55Door()} pinActions>
    {#snippet actions()}<IconButton
        variant="quiet"
        icon={Ellipsis}
        label={m.storyMoreActions()}
      />{/snippet}
  </PageHeader>
</Story>

<Story
  name="RelatedLinks"
  source="patterns/RelatedLinks"
  description={m.storyRelatedlinksDescription()}
>
  {@const count = (value: number) => m.storyRelatedCount({ count: value })}
  {@const creator = "CircuitSage"}
  <Variant label={m.storyRelatedUnderHeader()}>
    <PageHeader
      title={creator}
      related={{
        label: m.storyRelatedToCreator(),
        items: [
          {
            label: m.storyRelatedBuilds({ count: 14 }),
            count: count(14),
            href: "#relatedlinks-builds",
            icon: Blocks,
          },
          {
            label: m.storyRelatedRecordBuilds({ count: 6 }),
            count: count(6),
            href: "#relatedlinks-held",
            icon: Trophy,
          },
        ],
      }}
    >
      {#snippet media()}<Avatar name={creator} size="lg" />{/snippet}
      {#snippet actions()}<Button variant="primary">{m.storyFollow()}</Button>{/snippet}
    </PageHeader>
  </Variant>
  <Variant label={m.storyRelatedZeroCounts()}>
    <RelatedLinks
      label={m.storyRelatedToTag()}
      items={[
        {
          label: m.storyRelatedBuilds({ count: 0 }),
          count: count(0),
          href: "#relatedlinks-tag-builds",
        },
        {
          label: m.storyRelatedRecords(),
          href: "#relatedlinks-tag-records",
        },
      ]}
    />
  </Variant>
  <Variant label={m.storyRelatedWithoutSection()}>
    <RelatedLinks
      label={m.buildRelated()}
      items={[
        {
          label: m.storyRelatedBuilds({ count: 0 }),
          count: count(0),
          icon: Blocks,
        },
        {
          label: m.storyRelatedRecords(),
          icon: Trophy,
        },
      ]}
    />
  </Variant>
</Story>

<Story name="Section" source="patterns/Section">
  <Layout pattern="grid" min="card-wide">
    <Section title={m.recordHolders()} panel level={3}>
      {#snippet actions()}<Button size="sm" variant="quiet">{m.storyViewAll()}</Button>{/snippet}
      <p class="text-sm">{m.storyCopperBolt55()}</p>
    </Section>
    <Section
      title={m.storyDoorEvidence()}
      description={m.storyAModeratorChecksTheEvidenceBeforeTheRecord()}
      panel
      level={3}
    >
      <p class="text-sm">{m.storyMeasuredWithATickCounterOnJava1()}</p>
    </Section>
  </Layout>
</Story>

{#snippet navActions()}<Button size="sm" variant="primary">{m.navSubmit()}</Button>{/snippet}
{#snippet navPinned()}<IconButton
    variant="quiet"
    size="sm"
    icon={Bell}
    label={m.notificationsBell({ count: 2 })}
    badge={m.notificationsBadge({ count: 2 })}
  />{/snippet}

<Story name="NavBar" source="patterns/NavBar" description={m.storyNavbarDescription()}>
  {@const links = [
    { label: m.navBuilds(), href: "#navbar-builds", current: true },
    { label: m.navRecords(), href: "#navbar-records" },
    { label: m.navSearch(), href: "#navbar-search" },
    { label: m.navAbout(), href: "#navbar-about" },
  ]}
  <Variant label={m.storyFullWidth()}>
    <NavBar
      label={m.storyStoryNavigation()}
      menuLabel={m.navMenu()}
      home={{ label: m.siteName(), href: "#navbar", logo: "/favicon.svg" }}
      {links}
      actions={navActions}
      pinned={navPinned}
    />
  </Variant>
  <Variant label={m.storyNarrow()}>
    <div class="max-w-dialog-sm">
      <NavBar
        label={m.storyNarrowStoryNavigation()}
        menuLabel={m.navMenu()}
        home={{ label: m.siteName(), href: "#navbar", logo: "/favicon.svg" }}
        {links}
        actions={navActions}
        pinned={navPinned}
      />
    </div>
  </Variant>
</Story>

<Story name="StickyBar" source="patterns/StickyBar" description={m.storyStickyBarDescription()}>
  <Variant label={m.storySticky()}>
    <div class="grid max-h-48 overflow-y-auto rounded-sm border border-line px-4 pb-4">
      <StickyBar>
        {#snippet start()}<Text size="sm" weight="semibold">{m.storyStickyBarEditing()}</Text
          >{/snippet}
        {#snippet end()}<Button size="sm" variant="primary">{m.storyStickyBarPublish()}</Button
          >{/snippet}
      </StickyBar>
      {#each [1, 2, 3, 4] as paragraph (paragraph)}
        <p class="pt-4 text-sm">{m.storyStickyBarContent()}</p>
      {/each}
    </div>
  </Variant>
</Story>

{#snippet submitPanel()}
  <Button variant="primary">{m.storySubmitForReview()}</Button>
{/snippet}

{#snippet sideNav()}
  <NavList
    label={m.storyBuildSections()}
    groups={[
      {
        items: [
          { label: m.storyGeneral(), href: "#splitlayout-general", current: true },
          { label: m.storyMedia(), href: "#splitlayout-media" },
          { label: m.storyCredits(), href: "#splitlayout-credits" },
        ],
      },
    ]}
  />
{/snippet}

<Story
  name="SplitLayout"
  source="patterns/SplitLayout"
  description={m.storySplitlayoutDescription()}
>
  <Variant label={m.storyStackSidebarAtStart()}>
    <div class={resizableFrame}>
      <SplitLayout sidebarLabel={m.storySections()} sidebar={sideNav}>
        <Section title={m.storyGeneral()} level={3}>
          <p class="text-sm">{m.storyAFastFlush55Door()}</p>
        </Section>
      </SplitLayout>
    </div>
  </Variant>
  <Variant label={m.storySwapEven()}>
    <div class={resizableFrame}>
      <SplitLayout
        sidebarLabel={m.storySubmitForReview()}
        side="end"
        even
        collapse="swap"
        sidebar={submitPanel}
      >
        <Section title={m.storyMedia()} level={3}>
          <p class="text-sm">{m.storyAFastFlush55Door()}</p>
        </Section>
      </SplitLayout>
    </div>
  </Variant>
  <Variant label={m.storyFollowWide()}>
    <div class={resizableFrame}>
      <SplitLayout
        sidebarLabel={m.submissionReviewTitle()}
        side="end"
        wide
        collapse="follow"
        sidebar={submitPanel}
      >
        <p class="text-sm">{m.storyAFastFlush55Door()}</p>
      </SplitLayout>
    </div>
  </Variant>
  <Variant label={m.storySheetEndSticky()}>
    <div class={resizableFrame}>
      <SplitLayout
        sidebarLabel={m.storySections()}
        closeLabel={m.storyClose()}
        collapse="sheet"
        side="end"
        sticky
        sidebar={sideNav}
      >
        <p class="text-sm">{m.storyAFastFlush55Door()}</p>
      </SplitLayout>
    </div>
  </Variant>
</Story>
