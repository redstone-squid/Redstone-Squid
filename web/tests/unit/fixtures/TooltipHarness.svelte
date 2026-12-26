<script lang="ts">
  import Pencil from "@lucide/svelte/icons/pencil";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import Tooltip from "@/ui/overlays/Tooltip.svelte";
</script>

<Tooltip content="Edit build">
  {#snippet children(props)}<IconButton {...props} icon={Pencil} label="Edit build" />{/snippet}
</Tooltip>
