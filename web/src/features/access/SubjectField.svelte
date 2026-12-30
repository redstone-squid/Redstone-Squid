<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import TextField from "@/ui/forms/TextField.svelte";

  /**
   * Who an access change is for: a person or a Discord role, typed by name. `suggest-people`
   * adds matching people to the `roles` the browser suggests, from the API at `suggestions`.
   */
  type Props = {
    value: string;
    roles: { key: string; name: string; description: string }[];
    suggestions: string;
  };
  let { value, roles, suggestions }: Props = $props();
  const listId = $props.id();
</script>

<TextField
  name="who"
  label={m.accessWho()}
  hint={m.accessWhoHint()}
  {value}
  required
  autocomplete="off"
  list={listId}
  data-suggest-people={suggestions}
/>
<input type="hidden" name="subject" value="" />
<datalist id={listId}>
  {#each roles as role (role.key)}
    <option value={role.name} data-subject={role.key}>{role.description}</option>
  {/each}
</datalist>
