<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { isPlainClick, isThisPage } from "@/ui/lib/navigation";
  import Dialog from "@/ui/overlays/Dialog.svelte";
  import { readFormPage, type FormPage } from "./form-dialog";
  import { refresh, send } from "./in-place";

  /**
   * A form page shown over the page that links to it. Saving closes the dialog and refreshes
   * the page underneath, or follows the form to another page. A refused form stays as the
   * visitor filled it in, with the reason below; any other answer, such as "Report sent",
   * takes its place. Links back to the page underneath, such as Cancel, close the dialog.
   */
  type Props = {
    page: FormPage;
    /** Where `page` was loaded from. */
    url: string;
    /** The control that opened the dialog, which gets focus back. */
    opener: HTMLElement | null;
  };
  let { page: initial, url, opener }: Props = $props();
  // svelte-ignore state_referenced_locally
  let page = $state.raw(initial);
  // svelte-ignore state_referenced_locally
  let returnTo = opener;
  let open = $state(true);
  let pending = $state(false);
  let failure = $state<string | null>(null);

  async function onsubmit(event: SubmitEvent): Promise<void> {
    // A form that only looks something up opens its answer as a page.
    if ((event.target as HTMLFormElement).method === "get") return;
    event.preventDefault();
    // The page's own handler would replace the page underneath.
    event.stopPropagation();
    if (pending) return;
    pending = true;
    failure = null;
    try {
      const reply = await send(event.target as HTMLFormElement, event.submitter);
      if ("landing" in reply) {
        if (!isThisPage(reply.landing)) {
          location.assign(reply.landing);
          return;
        }
        returnTo = await refresh(reply.landing, returnTo);
        open = false;
      } else {
        const alert = reply.page.querySelector("main [role=alert]");
        const next = alert === null ? readFormPage(reply.page, url) : null;
        if (next === null) failure = alert?.textContent.trim() ?? m.errorGeneric();
        else page = next;
      }
    } catch {
      failure = m.errorOffline();
    }
    pending = false;
  }

  function onclick(event: MouseEvent): void {
    if (!isPlainClick(event)) return;
    const link = event.target.closest<HTMLAnchorElement>("a[href]");
    if (link === null || !isThisPage(new URL(link.href))) return;
    event.preventDefault();
    open = false;
    if (link.hash !== "") location.hash = link.hash;
  }
</script>

<svelte:window onpageshow={() => (pending = false)} />

<Dialog
  bind:open
  title={page.title}
  description={page.description}
  closeLabel={m.settingsClose()}
  dismissible={!pending}
  returnFocus={() => returnTo}
>
  <Layout pattern="stack" gap="md">
    <!-- The wrapper only listens for its form's events as they bubble; it is not a control. -->
    <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
    <div {onsubmit} {onclick} {@attach (node) => node.replaceChildren(page.body)}></div>
    {#if failure !== null}<Notice tone="danger" role="alert">{failure}</Notice>{/if}
  </Layout>
</Dialog>
