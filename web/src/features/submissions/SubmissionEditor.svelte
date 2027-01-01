<script lang="ts">
  import Images from "@lucide/svelte/icons/images";
  import { onMount, tick, untrack, type Snippet } from "svelte";
  import { BrowserApi } from "@/api-client/mutation";
  import type {
    BuildDetail,
    FormManifestResponse,
    StoredDraftResponse,
    SubmissionView,
    VoteSessionDetail,
  } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import SplitLayout from "@/ui/patterns/SplitLayout.svelte";
  import ChangeList from "./ChangeList.svelte";
  import DecisionBar from "./DecisionBar.svelte";
  import DraftAttachments from "./DraftAttachments.svelte";
  import DraftCategory from "./DraftCategory.svelte";
  import DraftChecklist from "./DraftChecklist.svelte";
  import { draftFacts, type Fact } from "./draft-facts";
  import DraftFacts from "./DraftFacts.svelte";
  import type { OptionSets } from "./draft-form";
  import { formCards } from "./draft-layout";
  import { DraftSession, type DraftFiles } from "./draft-session.svelte";
  import EditSchematics from "./EditSchematics.svelte";
  import type { EditTarget } from "./edit-target";
  import { changesField, comparedVersion, reviewChanges, sameFact } from "./review-versions";
  import type { SubmissionFailure } from "./status";
  import SubmissionConversation from "./SubmissionConversation.svelte";
  import VersionSelect from "./VersionSelect.svelte";

  /**
   * A new build under review, for staff who can edit it: its files, every fact in the form, the
   * records it would take, its timeline and the decision on it. Facts open in place with the draft editor's own
   * controls. Nothing changes until it is saved, and saving sends all the edits together; until
   * then this tab keeps them. An upload has to be stored first, so it makes them a saved draft.
   *
   * The snippets are the parts that say what is saved.
   */
  type Props = {
    baseUrl: string;
    detail: SubmissionView;
    build: BuildDetail;
    vote: VoteSessionDetail | null;
    failure?: SubmissionFailure;
    draft: StoredDraftResponse;
    unsaved: boolean;
    manifest: FormManifestResponse;
    options: OptionSets;
    categoryLabel: string;
    edit: EditTarget;
    files: DraftFiles;
    /** Where saving the edits alone leads: this page, saying so. */
    savedHref: string;
    title: Snippet;
    /** What the title leaves out of the build's catalogue name. */
    description?: string;
    byline?: Snippet;
    predecessor?: Snippet;
    media?: Snippet;
    records?: Snippet;
  };
  let {
    baseUrl,
    detail,
    build,
    vote,
    failure,
    draft,
    unsaved,
    manifest,
    options,
    categoryLabel,
    edit,
    files,
    savedHref,
    title,
    description,
    byline,
    predecessor,
    media,
    records,
  }: Props = $props();

  const api = untrack(() => new BrowserApi(baseUrl));
  let approve = $state<HTMLFormElement>();
  let approving = $state(false);
  /** The build's revision once its edits are saved, which the approval is then for. */
  let revision = $state(untrack(() => detail.review_revision));
  const session = untrack(
    () =>
      new DraftSession({
        api,
        baseUrl,
        draft,
        unsaved,
        manifest,
        options,
        edit,
        files,
        hold: `review-${build.id}`,
        onFinished: (outcome) => {
          if (!approving || !("revision" in outcome)) location.assign(savedHref);
          else {
            revision = outcome.revision;
            void tick().then(() =>
              approve?.requestSubmit(approve.querySelector<HTMLElement>("[value=approve]")),
            );
          }
        },
        onDiscarded: () => location.reload(),
      }),
  );
  const { form, sync, actions, changes, suggestions } = session;
  onMount(() => session.connect());
  $effect(() => session.keep());

  const hasFiles = untrack(
    () => files.schematics.some((item) => !item.discarded) || files.media.media.length > 0,
  );
  /** Opened once, the file list stays mounted, since it holds uploads under way. */
  let filesOpened = $state(hasFiles);
  let filesShown = $state(hasFiles);

  const cards = $derived(formCards(form, categoryLabel, session.shownFields));
  const facts = $derived(draftFacts(cards, draft.category));
  const beside = $derived(facts.filter((fact) => fact.id !== "description"));
  const prose = $derived(facts.filter((fact) => fact.id === "description"));

  const diff = $derived(session.diff);
  const dirty = $derived(diff.length > 0 || session.answers.unsaved.size > 0);

  const versions = $derived(detail.conversation?.versions ?? []);
  let compared = $state(untrack(() => comparedVersion(detail) ?? 0));
  const since = $derived(versions[compared - 1]?.since ?? []);
  /** Changes no fact above shows, such as to files. */
  const elsewhere = $derived(
    since.filter(
      (change) =>
        !facts.some((fact) => fact.fields.some((field) => changesField(change, field.id))),
    ),
  );
  let timeline = $state<SubmissionConversation>();
  const comment = {
    count: (fact: Fact) =>
      detail.conversation?.entries.filter(({ field }) =>
        fact.fields.some(({ id }) => field != null && sameFact(id, field)),
      ).length ?? 0,
    write: (fact: Fact) => {
      const [field] = fact.fields;
      if (field) timeline?.write(field.id);
    },
  };
  async function save(thenApprove: boolean) {
    approving = thenApprove;
    await actions.submit();
  }

  async function discard() {
    if (session.saved) {
      // A failure is shown in the bar.
      await actions.discard().catch(() => undefined);
      return;
    }
    sync.clear();
    changes?.forget(sync.key);
    location.reload();
  }
</script>

{#snippet unsavedActions()}
  <Button variant="quiet" disabled={actions.submitting} onclick={() => void discard()}
    >{m.reviewDiscard()}</Button
  >
  <Button
    pending={actions.submitting && !approving}
    disabled={actions.submitting}
    onclick={() => void save(false)}>{m.draftSaveBuild()}</Button
  >
  <Button
    variant="success"
    pending={actions.submitting && approving}
    disabled={actions.submitting}
    onclick={() => void save(true)}>{m.reviewSaveApprove()}</Button
  >
{/snippet}

<Layout pattern="stack" gap="lg">
  <PageHeader {title} {description} {byline}>
    {#snippet meta()}
      <Layout pattern="cluster">
        <Text as="span" size="sm" tone="muted">{m.submissionBuildNumber({ id: build.id })}</Text>
        {#if build.original_message_url != null}
          <Text as="span" size="sm"
            ><Link href={build.original_message_url} externalLabel={m.catalogueExternal()}
              >{m.buildOriginalMessage()}</Link
            ></Text
          >
        {/if}
        {#if edit.fixedCategory !== true}
          <DraftCategory
            {api}
            {draft}
            {manifest}
            {options}
            {form}
            values={session.values}
            {sync}
            disabled={session.readonly}
            onchanging={() => actions.finishFileChanges()}
          />
        {/if}
      </Layout>
    {/snippet}
  </PageHeader>
  {@render predecessor?.()}
  <SplitLayout sidebarLabel={m.conversationTitle()} side="end" wide collapse="follow">
    {#snippet sidebar()}
      <SubmissionConversation bind:this={timeline} {detail} failure={failure?.conversation} />
    {/snippet}
    <SplitLayout sidebarLabel={m.submissionReviewFacts()} side="end" even="early" collapse="follow">
      {#snippet sidebar()}
        <Layout pattern="stack" gap="lg">
          {#if versions.length > 1}
            <VersionSelect latest={versions.length} bind:value={compared} />
          {/if}
          {#if elsewhere.length > 0}<ChangeList rows={reviewChanges(elsewhere, detail)} />{/if}
          <DraftFacts {session} {baseUrl} facts={beside} {since} {comment} />
          {@render records?.()}
        </Layout>
      {/snippet}
      <Layout pattern="stack" gap="lg">
        {@render media?.()}
        <Layout pattern="cluster">
          <Button
            size="sm"
            icon={Images}
            aria-expanded={filesShown}
            onclick={() => {
              filesOpened = true;
              filesShown = !filesShown;
            }}>{filesShown ? m.reviewFilesDone() : m.reviewFilesEdit()}</Button
          >
        </Layout>
        {#if filesOpened && changes}
          <div hidden={!filesShown}>
            <Section title={m.draftFilesTitle()} panel>
              <EditSchematics
                {changes}
                adding={(session.additions?.schematics.length ?? 0) > 0}
                owner
                flies={draft.category === "flying_machine"}
                disabled={session.readonly}
              />
              <DraftAttachments
                bind:this={session.attachments}
                published={changes.media.map((item) => ({ ...item, removable: true }))}
                onpublished={(id) => changes.toggleMedia(id)}
                {baseUrl}
                draftId={session.draftId}
                flies={draft.category === "flying_machine"}
                save={() => sync.save()}
                editable={!session.readonly}
                schematics={files.schematics}
                media={files.media}
                describe={(suggestion, review) => suggestions.describe(suggestion, review)}
                onapply={(items) => suggestions.apply(items)}
                onoldestrelease={(oldest) => (session.oldestRelease = oldest)}
                onmeasured={(items) => suggestions.fill(items)}
                onfiles={() => void sync.refresh().catch(() => undefined)}
              />
            </Section>
          </div>
        {/if}
        <DraftFacts {session} {baseUrl} facts={prose} {since} {comment} />
      </Layout>
    </SplitLayout>
  </SplitLayout>
  <DraftChecklist
    viewer={draft.viewer}
    mode={edit.mode}
    blockers={session.validation.blockers}
    attempted={actions.attempted}
    summaryKey={actions.stops}
    failure={actions.failure ?? actions.discardFailure ?? null}
    stale={actions.stale}
    rebase={() => actions.rebase()}
  />
  <DecisionBar
    {detail}
    {vote}
    {failure}
    {revision}
    bind:approve
    unsaved={dirty ? unsavedActions : undefined}
    edits={dirty ? formatList([...new Set(diff.map((row) => row.label))]) : undefined}
  />
</Layout>
