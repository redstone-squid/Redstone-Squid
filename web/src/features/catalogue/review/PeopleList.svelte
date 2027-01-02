<script lang="ts">
  import HandleList from "@/features/catalogue/creators/HandleList.svelte";
  import { handleName, platformLabel, visibilityOptions } from "@/locales/people";
  import SuggestionContent from "@/features/catalogue/creators/SuggestionContent.svelte";
  import { creatorHref } from "@/features/catalogue/links";
  import type { CreatorSuggestionDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { catalogueReference } from "@/locales/openings";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { waitingSince } from "./waiting";

  /**
   * Suggestions about people. Each row shows what one asks for and how its author knows. Staff
   * choose who sees each account and which credits to give, so approving takes the parts they
   * agree with. Credits someone else owns move only with "Replace current owners".
   */
  type Props = {
    suggestions: CreatorSuggestionDetail[];
    label: string;
    canApprove: boolean;
    canReject: boolean;
    /** Where decisions post, when that is not this page. */
    action?: string;
  };
  let { suggestions, label, canApprove, canReject, action }: Props = $props();

  const visibilities = [...visibilityOptions(), { value: "", label: m.personHandleLeaveOut() }];
</script>

<List {label}>
  {#each suggestions as suggestion (suggestion.id)}
    {@const { creator, credits, handles } = suggestion}
    {@const waitsForOwner =
      suggestion.decide_after !== null && Date.parse(suggestion.decide_after) > Date.now()}
    <ListItem
      title={suggestion.subject ?? m.creatorUnnamed()}
      href={creator === null || creator.provisional
        ? undefined
        : creatorHref({ name: suggestion.subject ?? "", account_id: creator.id })}
    >
      {#snippet meta()}
        {#if creator?.provisional}<Badge>{m.personAsksNew()}</Badge>{/if}
        <span>{m.personBy({ name: suggestion.suggested_by?.name ?? m.reportsFormerMember() })}</span
        >
        <span>{waitingSince(suggestion.created_at)}</span>
      {/snippet}
      <form method="post" {action}>
        <input type="hidden" name="suggestion_id" value={suggestion.id} />
        <Layout pattern="stack" gap="sm">
          <SuggestionContent {suggestion} choosable={canApprove} />
          {#if suggestion.evidence.length > 0}
            <Layout pattern="stack" gap="2xs">
              <Text size="sm" weight="semibold">{m.personEvidence()}</Text>
              <HandleList handles={suggestion.evidence} />
            </Layout>
          {/if}
          {#if canApprove}
            {#if handles.length > 0}
              <FieldGroup label={m.personHandles()}>
                {#each handles as { handle, matches }, index (index)}
                  <SelectField
                    name={`handle-${index}`}
                    label={`${platformLabel(handle.platform)} ${handleName(handle)}`}
                    hint={matches[0] === undefined
                      ? undefined
                      : m.personMatch({ name: matches[0].name ?? m.creatorUnnamed() })}
                    width="sm"
                    options={visibilities}
                    value="public"
                  />
                {/each}
              </FieldGroup>
            {/if}
            {#if credits.length > 0}
              <FieldGroup label={m.personWhoBuilds()}>
                {#each credits as credit (credit.credit_id)}
                  <CheckField
                    name="credit_id"
                    value={credit.credit_id}
                    checked
                    label={credit.catalogue_name
                      ? catalogueReference(credit.catalogue_name)
                      : m.submissionBuildNumber({ id: credit.build_id })}
                    hint={credit.owner
                      ? m.reviewClaimOwner({ owner: credit.owner.name ?? m.creatorUnnamed() })
                      : m.reviewClaimUnowned()}
                  />
                {/each}
              </FieldGroup>
              {#if credits.some((credit) => credit.owner)}
                <CheckField
                  name="reassign"
                  label={m.reviewClaimReassign()}
                  hint={m.reviewClaimReassignHint()}
                />
              {/if}
            {/if}
          {/if}
          {#if waitsForOwner && suggestion.decide_after !== null}
            <Text size="sm" tone="muted"
              >{m.personDecideAfter({ date: suggestion.decide_after })}</Text
            >
          {/if}
          <Layout pattern="cluster" gap="xs">
            {#if canApprove}
              <Button
                type="submit"
                name="action"
                value="person-approve"
                variant="success"
                size="sm"
                disabled={waitsForOwner}>{m.personApprove()}</Button
              >
            {/if}
            {#if canReject}
              <Button type="submit" name="action" value="person-reject" size="sm"
                >{m.personReject()}</Button
              >
            {/if}
          </Layout>
        </Layout>
      </form>
    </ListItem>
  {/each}
</List>
