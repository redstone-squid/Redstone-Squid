<script lang="ts">
  import { buildHref } from "@/features/catalogue/builds/presentation";
  import OpeningHint from "@/features/catalogue/builds/OpeningHint.svelte";
  import { creatorHref, linkPreview } from "@/features/catalogue/links";
  import type { CreatorSuggestionDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import HandleList from "./HandleList.svelte";
  import { handleName, platformLabel } from "@/locales/people";

  /**
   * What a suggestion asks for, or once settled, what was approved. `choosable` leaves out the
   * handles and credits, for a form that lists them with controls.
   */
  type Props = { suggestion: CreatorSuggestionDetail; choosable?: boolean };
  let { suggestion, choosable = false }: Props = $props();
  const approved = $derived(suggestion.status === "approved");
  const handles = $derived(
    suggestion.handles.filter(({ decision }) => !approved || decision !== "rejected"),
  );
  const credits = $derived(
    suggestion.credits.filter(
      ({ credit_id }) => !approved || suggestion.approved_credit_ids.includes(credit_id),
    ),
  );
</script>

<Layout pattern="stack" gap="xs">
  {#if suggestion.display_name !== null}
    <Text size="sm">{m.personAsksName({ name: suggestion.display_name })}</Text>
  {/if}
  {#if suggestion.merge !== null}
    {@const other = {
      name: suggestion.merge.name ?? m.creatorUnnamed(),
      creator_id: suggestion.merge.id,
    }}
    <Text size="sm">
      <Link href={creatorHref(other)} hoverCard={linkPreview.creator(other)}
        >{m.personAsksMerge({ name: other.name })}</Link
      >
    </Text>
  {/if}
  {#each suggestion.removed_handles as handle (`${handle.platform}:${handle.value}`)}
    <Text size="sm"
      >{m.personAsksRemove({
        handle: `${platformLabel(handle.platform)} ${handleName(handle)}`,
      })}</Text
    >
  {/each}
  {#if !choosable}
    {#if handles.length > 0}<HandleList handles={handles.map(({ handle }) => handle)} />{/if}
    {#if credits.length > 0}
      <Layout as="ul" pattern="stack" gap="2xs">
        {#each credits as credit (credit.credit_id)}
          <li>
            <Link href={buildHref(credit.build_id)} hoverCard={linkPreview.build(credit.build_id)}
              >{#if credit.catalogue_name}<OpeningHint
                  title={credit.catalogue_name.inline}
                  opening={credit.catalogue_name.opening}
                />{:else}{m.submissionBuildNumber({ id: credit.build_id })}{/if}</Link
            >
          </li>
        {/each}
      </Layout>
    {/if}
  {/if}
  {#if suggestion.source !== ""}
    <Text size="sm" class="wrap-break-word whitespace-pre-line"
      ><span class="text-fg-muted">{m.personAsksSource()}:</span> {suggestion.source}</Text
    >
  {/if}
</Layout>
