<script lang="ts">
  import Dialog from "@/ui/overlays/Dialog.svelte";
  import SearchBox from "@/ui/patterns/SearchBox.svelte";

  /**
   * The site search the header opens. Its field starts empty each time. The header passes the
   * labels, so this chunk does not load the message catalog.
   */
  type Props = {
    action: string;
    labels: { title: string; close: string; clear: string; submit: string };
  };
  let { action, labels }: Props = $props();
  let open = $state(false);

  export function show(): void {
    open = true;
  }
</script>

<Dialog bind:open title={labels.title} closeLabel={labels.close}>
  <SearchBox
    compact
    {action}
    label={labels.title}
    clearLabel={labels.clear}
    submitLabel={labels.submit}
  />
</Dialog>
