<script lang="ts">
  import type { OtherHandle, PublicCreatorDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import {
    handleFieldLabels,
    handleName,
    platformLabel,
    platformOptions,
    visibilityOptions,
  } from "@/locales/people";
  import { creatorSuggestRoute } from "@/navigation/accounts";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import HandleFields from "@/ui/forms/HandleFields.svelte";
  import { blankHandle } from "@/ui/forms/handle-rows";
  import type { TypedSuggestion } from "./handles";
  import ManagedHandles from "./ManagedHandles.svelte";
  import PersonField from "./PersonField.svelte";
  import SourceField from "./SourceField.svelte";

  /**
   * Changing a page nobody has claimed: its name and accounts, which other page is the same
   * person, or that it is the visitor. What `staff` send takes effect at once, and they also
   * choose who sees each account.
   */
  type Props = {
    profile: PublicCreatorDetail;
    kind: "details" | "merge" | "me";
    staff: boolean;
    /** Every handle including staff-only ones, for staff. */
    handles: OtherHandle[] | null;
    canHide: boolean;
    confirming?: number;
    typed: TypedSuggestion | null;
    apiBaseUrl: string;
  };
  let { profile, kind, staff, handles, canHide, confirming, typed, apiBaseUrl }: Props = $props();
  const route = $derived(creatorSuggestRoute({ id: profile.id }));
  const name = $derived(profile.name ?? m.creatorUnnamed());
  const action = $derived(route.href({ query: { kind: kind === "details" ? undefined : kind } }));
  // The rows start from what was typed and then belong to the visitor.
  // svelte-ignore state_referenced_locally
  let rows = $state(typed !== null && typed.handles.length > 0 ? typed.handles : [blankHandle()]);
</script>

<Layout pattern="stack" gap="lg">
  <SegmentedControl
    label={m.personKind()}
    items={[
      { label: m.personKindDetails(), href: route.href(), current: kind === "details" },
      {
        label: m.personKindMerge(),
        href: route.href({ query: { kind: "merge" } }),
        current: kind === "merge",
      },
      {
        label: m.personThisIsMe(),
        href: route.href({ query: { kind: "me" } }),
        current: kind === "me",
      },
    ]}
  />
  {#if typed !== null}<Notice tone="danger" role="alert">{typed.message}</Notice>{/if}
  <form method="post" {action}>
    <input type="hidden" name="action" value={kind} />
    <Layout pattern="stack" gap="lg">
      {#if kind === "details"}
        <TextField
          name="display_name"
          label={m.personName()}
          maxlength={64}
          width="md"
          value={typed?.name ?? profile.display_name ?? name}
        />
        <HandleFields
          bind:rows
          labels={handleFieldLabels()}
          platforms={platformOptions()}
          visibilities={staff ? visibilityOptions() : undefined}
        />
        {#if (profile.handles ?? []).length > 0}
          <FieldGroup label={m.personHandleWrong()}>
            {#each profile.handles ?? [] as handle (handle.id)}
              <CheckField
                name="removed_handle"
                value={handle.id}
                label={`${platformLabel(handle.platform)} ${handleName(handle)}`}
              />
            {/each}
          </FieldGroup>
        {/if}
        <SourceField value={typed?.source} />
      {:else if kind === "merge"}
        <PersonField
          label={m.personOther()}
          hint={m.personOtherHint()}
          baseUrl={apiBaseUrl}
          initial={typed?.person}
        />
        <SourceField value={typed?.source} required />
      {:else}
        <Text tone="muted">{m.personMeDescription({ name })}</Text>
        <SourceField value={typed?.source} label={m.personMeSource()} required />
      {/if}
      <div>
        <Button type="submit" variant="primary"
          >{staff && kind !== "me" ? m.personSave() : m.personSend()}</Button
        >
      </div>
    </Layout>
  </form>
  {#if kind === "details" && handles !== null && handles.length > 0}
    <Section title={m.personManageHandles()}>
      <ManagedHandles
        {handles}
        label={m.personManageHandles()}
        action={route.href()}
        {confirming}
      />
    </Section>
  {/if}
  {#if kind === "details" && canHide}
    <form method="post" {action}>
      <input type="hidden" name="action" value="hide" />
      <Button type="submit" name="hidden" value={String(!profile.hidden)}
        >{profile.hidden ? m.personHandleShow() : m.personHide()}</Button
      >
    </form>
  {/if}
</Layout>
