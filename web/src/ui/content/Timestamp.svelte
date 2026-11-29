<script lang="ts">
  import type { TimeText } from "./types";

  /** A machine-readable date or duration; see `TimeText`. */
  let { datetime, label, title }: TimeText = $props();
</script>

<time {datetime} {title}>{label}</time>
