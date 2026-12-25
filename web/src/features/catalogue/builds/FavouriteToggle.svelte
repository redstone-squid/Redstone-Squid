<script lang="ts">
  import Star from "@lucide/svelte/icons/star";
  import { untrack } from "svelte";
  import { ApiError } from "@/api-client/api-error";
  import { BrowserApi, errorMessage } from "@/api-client/mutation";
  import { accountRemoveFavourite, accountSaveFavourite } from "@/generated/sdk.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import { announce } from "@/ui/feedback/announcer";

  /**
   * The star on a build's page. Anonymous visitors get a link to sign in. For members it is a
   * form that posts to the page; once hydrated, the star flips at once and saves in the
   * background, flipping back and announcing the error if the save fails.
   */
  type Props = {
    buildId: number;
    favourite: boolean | { signInHref: string };
    apiBaseUrl: string;
  };
  let { buildId, favourite, apiBaseUrl }: Props = $props();

  const api = $derived(new BrowserApi(apiBaseUrl));
  // `saved` is what the star shows and `stored` what the API last confirmed. Clicks during a
  // save only flip `saved`; the loop then sends whatever state the visitor ended on.
  const initial = untrack(() => favourite === true);
  let saved = $state(initial);
  let stored = initial;
  let syncing = false;

  async function sync() {
    if (syncing) return;
    syncing = true;
    try {
      while (stored !== saved) {
        const want = saved;
        const options = { client: api.client, path: { build_id: buildId } };
        await api.mutate(
          (headers) =>
            want
              ? accountSaveFavourite({ ...options, headers })
              : accountRemoveFavourite({ ...options, headers }),
          { idempotencyKey: crypto.randomUUID() },
        );
        stored = want;
      }
    } catch (caught) {
      saved = stored;
      announce(errorMessage(ApiError.from(caught)));
    } finally {
      syncing = false;
    }
  }

  function toggle(event: SubmitEvent) {
    event.preventDefault();
    saved = !saved;
    void sync();
  }
</script>

{#if typeof favourite === "object"}
  <Button
    href={favourite.signInHref}
    variant="quiet"
    icon={Star}
    iconOnly
    data-hotkey="s"
    label={m.favouritesAdd()}
  />
{:else}
  <form method="post" onsubmit={toggle}>
    <input type="hidden" name="build_id" value={buildId} />
    <Button
      type="submit"
      name="favourite"
      value={saved ? "remove" : "add"}
      variant="quiet"
      icon={Star}
      iconOnly
      data-hotkey="s"
      iconClass={saved ? "fill-favourite text-favourite" : undefined}
      label={saved ? m.favouritesAdded() : m.favouritesAdd()}
    />
  </form>
{/if}
