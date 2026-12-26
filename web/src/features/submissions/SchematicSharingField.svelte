<script lang="ts">
  import type { SchematicSharingSummary, SubmissionSchematicLicense } from "@/generated/types.gen";
  import type { SharingPlan } from "./edit-changes.svelte";
  import * as m from "@/locales/messages.gen";
  import { schematicLicenseLabel } from "@/locales/vocabulary.gen";
  import Link from "@/ui/content/Link.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import type { SelectOption } from "@/ui/forms/field";
  import Layout from "@/ui/layout/Layout.svelte";

  /**
   * One of a build's schematics, with who can download it now and a choice of what the edit
   * does to it: keep, stop public downloads, publish under a license, or remove it. Only
   * someone who may license the file (`can_license`) is offered publishing; choosing it asks
   * for a license and the rights attestation, labelled by `rightsLabel`. When there is nothing
   * to choose, or the viewer is not the draft's `owner`, only the current state shows.
   */
  type Props = {
    schematic: SchematicSharingSummary;
    licenses: SelectOption[];
    licenseHint?: string;
    rightsLabel: string;
    owner: boolean;
    disabled?: boolean;
    plan: SharingPlan;
  };
  let {
    schematic,
    licenses,
    licenseHint,
    rightsLabel,
    owner,
    disabled = false,
    plan = $bindable(),
  }: Props = $props();

  const name = $derived(m.draftSchematicNumber({ id: schematic.id }));
  const licenseName = $derived(
    schematic.license === null ? "" : schematicLicenseLabel(schematic.license),
  );
  const status = $derived(
    schematic.sharing === "public"
      ? m.draftSchematicPublic({ license: licenseName })
      : schematic.sharing === "withdrawn"
        ? m.draftSchematicWithdrawn()
        : m.draftSchematicReviewers(),
  );
  const actions = $derived<SelectOption[]>([
    { value: "keep", label: m.draftSchematicKeep() },
    ...(schematic.sharing === "public"
      ? [{ value: "withdraw", label: m.draftSchematicWithdraw() }]
      : []),
    ...(schematic.can_license
      ? [
          {
            value: "publish",
            label:
              schematic.sharing === "public"
                ? m.draftSchematicRelicense()
                : m.draftSchematicPublish(),
          },
        ]
      : []),
    ...(schematic.sharing === "public"
      ? [{ value: "remove", label: m.draftSchematicRemove() }]
      : []),
  ]);
  const hint = $derived(
    plan.action === "withdraw"
      ? schematic.license === "all_rights_reserved"
        ? m.draftSchematicWithdrawReservedHint()
        : m.draftSchematicWithdrawHint({ license: licenseName })
      : plan.action === "remove"
        ? m.draftSchematicRemoveHint()
        : undefined,
  );
</script>

<Layout pattern="stack" gap="sm">
  <Layout pattern="cluster" gap="sm">
    {#if schematic.download_url !== null}
      <Link href={schematic.download_url}>{name}</Link>
    {:else}
      <span>{name}</span>
    {/if}
    <span class="text-fg-muted">{status}</span>
  </Layout>
  {#if owner && actions.length === 1}
    <span class="text-fg-muted">{m.draftSchematicNotYours()}</span>
  {:else if owner}
    <SelectField
      label={m.draftSchematicAction({ name })}
      {hint}
      {disabled}
      options={actions}
      value={plan.action}
      onchange={(event) => {
        const action = event.currentTarget.value as SharingPlan["action"];
        plan = {
          action,
          license: action === "publish" ? (plan.license ?? schematic.license) : null,
          attested: false,
        };
      }}
    />
    {#if plan.action === "publish"}
      <SelectField
        label={m.draftSchematicLicense({ name })}
        hint={licenseHint}
        {disabled}
        options={licenses}
        placeholder={m.draftSchematicLicensePlaceholder()}
        value={plan.license ?? ""}
        onchange={(event) => {
          const license = event.currentTarget.value as SubmissionSchematicLicense | "";
          plan = { ...plan, license: license === "" ? null : license };
        }}
      />
      <CheckField
        {disabled}
        label={rightsLabel}
        checked={plan.attested}
        onchange={() => {
          plan = { ...plan, attested: !plan.attested };
        }}
      />
    {/if}
  {/if}
</Layout>
