<script lang="ts">
  import type { UnlinkedCreditDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { handleFieldLabels, platformOptions, visibilityOptions } from "@/locales/people";
  import { catalogueReference } from "@/locales/openings";
  import { creditSuggestRoute } from "@/navigation/accounts";
  import Button from "@/ui/actions/Button.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import HandleFields from "@/ui/forms/HandleFields.svelte";
  import { blankHandle } from "@/ui/forms/handle-rows";
  import type { TypedSuggestion } from "./handles";
  import PersonField from "./PersonField.svelte";
  import SourceField from "./SourceField.svelte";

  /**
   * Who made the builds credited under a name: the visitor, someone with a page, or someone new.
   * All of the builds nobody owns are checked, since one name can credit several people.
   */
  type Props = {
    name: string;
    kind: "me" | "listed" | "new";
    staff: boolean;
    credits: UnlinkedCreditDetail[];
    typed: TypedSuggestion | null;
    apiBaseUrl: string;
  };
  let { name, kind, staff, credits, typed, apiBaseUrl }: Props = $props();
  const route = $derived(creditSuggestRoute({ name }));
  const href = (value: "listed" | "new" | undefined) => route.href({ query: { kind: value } });
  // The rows start from what was typed and then belong to the visitor.
  // svelte-ignore state_referenced_locally
  let rows = $state(typed !== null && typed.handles.length > 0 ? typed.handles : [blankHandle()]);
</script>

<Layout pattern="stack" gap="lg">
  <SegmentedControl
    label={m.personWho()}
    items={[
      { label: m.personWhoMe(), href: href(undefined), current: kind === "me" },
      { label: m.personWhoListed(), href: href("listed"), current: kind === "listed" },
      { label: m.personWhoNew(), href: href("new"), current: kind === "new" },
    ]}
  />
  {#if typed !== null}<Notice tone="danger" role="alert">{typed.message}</Notice>{/if}
  <form method="post" action={href(kind === "me" ? undefined : kind)}>
    <Layout pattern="stack" gap="lg">
      {#if kind === "listed"}
        <PersonField
          label={m.personWhoPerson()}
          hint={m.personOtherHint()}
          baseUrl={apiBaseUrl}
          initial={typed?.person}
        />
      {:else if kind === "new"}
        <TextField
          name="display_name"
          label={m.personName()}
          required
          maxlength={64}
          width="md"
          value={typed?.name ?? name}
        />
        <HandleFields
          bind:rows
          labels={handleFieldLabels()}
          platforms={platformOptions()}
          visibilities={staff ? visibilityOptions() : undefined}
        />
      {/if}
      <FieldGroup label={m.personWhoBuilds()}>
        {#each credits as { credit_id, build } (credit_id)}
          <CheckField
            name="credit_id"
            value={credit_id}
            checked={typed === null || typed.credits.includes(credit_id)}
            label={`${catalogueReference(build.catalogue_name)} (${m.submissionBuildNumber({ id: build.id })})`}
          />
        {/each}
      </FieldGroup>
      {#if kind === "me"}
        <SourceField value={typed?.source} label={m.personMeSource()} />
      {:else}
        <SourceField value={typed?.source} />
      {/if}
      <div>
        <Button type="submit" variant="primary"
          >{staff && kind !== "me" ? m.personSave() : m.personSend()}</Button
        >
      </div>
    </Layout>
  </form>
</Layout>
