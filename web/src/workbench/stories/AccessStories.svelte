<script lang="ts">
  import AccessCheck from "@/features/access/AccessCheck.svelte";
  import AccessHistory from "@/features/access/AccessHistory.svelte";
  import ChangeEffects from "@/features/access/ChangeEffects.svelte";
  import HolderList from "@/features/access/HolderList.svelte";
  import RoleHolders from "@/features/access/RoleHolders.svelte";
  import RolePatterns from "@/features/access/RolePatterns.svelte";
  import RuleList from "@/features/access/RuleList.svelte";
  import { subjectHref } from "@/features/access/directory";
  import { accessScenario } from "@/workbench/access-fixtures";
  import * as m from "@/locales/messages-access.gen";
  import { workbench } from "@/workbench/appearance";
  import DoneNotice from "@/features/access/DoneNotice.svelte";
  import SubjectField from "@/features/access/SubjectField.svelte";
  import SearchResults from "@/features/access/SearchResults.svelte";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

  let { query = {} }: { query?: { where?: string; node?: string } } = $props();
  const from = workbench.group("access").href();
  const {
    ana,
    guild,
    server,
    builders,
    reviewer,
    assignments,
    grants,
    now,
    directory,
    approve,
    decisions,
    inherited,
    history,
    preview,
  } = accessScenario();
  const personal = assignments.filter((item) => item.subject === ana);
  let where = $derived(query.where === "website" ? "website" : guild);
  let node = $derived(query.node ?? approve);

  // The same GET works before hydration. Once mounted, check the sample without navigating.
  function check(event: SubmitEvent) {
    if (!(event.target instanceof HTMLFormElement)) return;
    event.preventDefault();
    const data = new FormData(event.target);
    where = data.get("where") === "website" ? "website" : guild;
    const name = data.get("node");
    if (typeof name === "string") node = name;
  }
</script>

<Story
  name="AccessCheck"
  source="features/access/AccessCheck.svelte"
  description={m.storyAccessCheck()}
>
  <div role="presentation" onsubmit={check}>
    <AccessCheck
      subject={ana}
      {directory}
      decisions={decisions(where)}
      {node}
      {where}
      action={from}
      places={[
        { value: guild, label: server },
        { value: "website", label: m.accessWebsite() },
      ]}
      assignments={personal}
      grants={grants.filter((item) => item.subject === ana)}
      canGrant={false}
      {from}
    />
  </div>
</Story>

<Story name="RuleList" source="features/access/RuleList.svelte">
  <Variant label={m.storyAccessExpiry()}>
    <RuleList
      label={m.accessRoles()}
      {directory}
      assignments={personal}
      inherited={[
        {
          role: reviewer.id,
          discordRole: directory.discordRoleName(builders.discord_role_id),
          server,
          href: subjectHref(builders) ?? from,
        },
      ]}
      canGrant={false}
      {from}
      {now}
    />
  </Variant>
  <Variant label={m.accessDirect()}>
    <RuleList
      label={m.accessDirect()}
      {directory}
      {grants}
      by="subject"
      canGrant={false}
      {from}
      {now}
    />
  </Variant>
</Story>

<Story name="RoleHolders" source="features/access/RoleHolders.svelte">
  <RoleHolders {directory} {assignments} {now} />
</Story>

<Story name="RolePatterns" source="features/access/RolePatterns.svelte">
  <RolePatterns role={reviewer} {directory} {from} />
</Story>

<Story name="HolderList" source="features/access/HolderList.svelte">
  <HolderList
    label={m.accessAllowed()}
    {directory}
    holders={[{ subject: ana, guild_id: guild, guild_name: server, decision: inherited }]}
  />
</Story>

<Story
  name="ChangeEffects"
  source="features/access/ChangeEffects.svelte"
  description={m.storyAccessChanges()}
>
  <ChangeEffects {directory} {preview} />
</Story>

<Story name="AccessHistory" source="features/access/AccessHistory.svelte">
  <AccessHistory {directory} label={m.accessHistory()} entries={history} />
</Story>

<Story name="SearchResults" source="features/access/SearchResults.svelte">
  <SearchResults
    query="a"
    subjects={[{ key: ana.account_id, name: ana.name, description: null }]}
    {directory}
  />
</Story>

<Story name="DoneNotice" source="features/access/DoneNotice.svelte">
  <DoneNotice done="assign" />
</Story>

<Story name="SubjectField" source="features/access/SubjectField.svelte">
  <SubjectField
    value=""
    roles={[{ key: "role-1-2", name: "@Builders", description: "Redstone Squid" }]}
    suggestions=""
  />
</Story>
