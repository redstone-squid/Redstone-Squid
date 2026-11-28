<script lang="ts">
  import Search from "@lucide/svelte/icons/search";
  import Button from "@/ui/actions/Button.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Dialog from "@/ui/overlays/Dialog.svelte";
  import Layout from "@/ui/layout/Layout.svelte";

  type Props = {
    commands: { label: string; href: string }[];
    labels: { title: string; close: string; filter: string; empty: string };
  };
  let { commands, labels }: Props = $props();
  let open = $state(false);
  let query = $state("");
  let trigger: HTMLElement | undefined;
  let results = $state<HTMLUListElement>();
  const matches = $derived(
    commands.filter(({ label }) => label.toLowerCase().includes(query.trim().toLowerCase())),
  );

  export function show(from?: HTMLElement): void {
    if (open) return;
    trigger = from;
    query = "";
    open = true;
  }

  function chooseFirst(event: KeyboardEvent): void {
    if (event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
    const first = results?.querySelector("a");
    if (!first) return;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      first.focus();
    } else if (event.key === "Enter") {
      // eslint-disable-next-line unicorn/prefer-keyboard-event-key, @typescript-eslint/no-deprecated -- Safari can clear isComposing before the confirming keydown.
      if (event.keyCode === 229) return;
      event.preventDefault();
      first.click();
    }
  }
</script>

<Dialog bind:open title={labels.title} closeLabel={labels.close} returnFocus={() => trigger}>
  <Layout pattern="stack" gap="sm">
    <TextField
      type="search"
      icon={Search}
      label={labels.filter}
      labelVisibility="hidden"
      placeholder={labels.filter}
      width="full"
      bind:value={query}
      onkeydown={chooseFirst}
    />
    {#if matches.length > 0}
      <ul bind:this={results}>
        {#each matches as command (command.href)}
          <li>
            <Button href={command.href} variant="quiet" fullWidth>
              <span class="w-full text-start">{command.label}</span>
            </Button>
          </li>
        {/each}
      </ul>
    {:else}
      <p role="status">{labels.empty}</p>
    {/if}
  </Layout>
</Dialog>
