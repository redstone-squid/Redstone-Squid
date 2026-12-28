<script lang="ts">
  import Bell from "@lucide/svelte/icons/bell";
  import BellOff from "@lucide/svelte/icons/bell-off";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";

  /**
   * Follow or stop following a record, as a form that posts to its page. Anonymous visitors get
   * a link to sign in. `subscription` is the visitor's follow, or null without one.
   */
  export type RecordFollow = { signInHref: string } | { subscription: number | null };
  let { follow }: { follow: RecordFollow } = $props();
</script>

{#if "signInHref" in follow}
  <Button href={follow.signInHref} icon={Bell}>{m.creatorFollow()}</Button>
{:else}
  <form method="post">
    {#if follow.subscription === null}
      <Button type="submit" name="follow" value="add" icon={Bell}>{m.creatorFollow()}</Button>
    {:else}
      <input type="hidden" name="subscription" value={follow.subscription} />
      <Button
        type="submit"
        name="follow"
        value="remove"
        icon={BellOff}
        aria-pressed="true"
        title={m.recordUnfollow()}>{m.creatorFollowing()}</Button
      >
    {/if}
  </form>
{/if}
