<script module lang="ts">
  type Turnstile = NonNullable<Window["turnstile"]>;

  let loading: Promise<Turnstile> | undefined;

  /** Load Turnstile's script once per page; a failed load is retried by the next widget. */
  function turnstile(): Promise<Turnstile> {
    loading ??= new Promise<Turnstile>((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
      script.async = true;
      script.addEventListener("load", () => {
        if (window.turnstile) resolve(window.turnstile);
        else reject(new Error("Turnstile did not load."));
      });
      script.addEventListener("error", () => {
        loading = undefined;
        script.remove();
        reject(new Error("Turnstile did not load."));
      });
      document.head.append(script);
    });
    return loading;
  }
</script>

<script lang="ts">
  import type { Attachment } from "svelte/attachments";

  /**
   * Cloudflare Turnstile's check that a person is sending the form around it. Turnstile adds its
   * token to the form as `cf-turnstile-response`. It needs JavaScript, so hydrate it and tell
   * visitors without JavaScript what to do instead.
   */
  let { siteKey }: { siteKey: string } = $props();

  const widget: Attachment<HTMLElement> = (element) => {
    let id: string | undefined;
    let removed = false;
    // A failed load leaves the form without a token, and the API says so when it is sent.
    turnstile().then(
      (api) => {
        if (!removed) id = api.render(element, { sitekey: siteKey, theme: "auto" });
      },
      () => undefined,
    );
    return () => {
      removed = true;
      const rendered = id;
      if (rendered !== undefined) void turnstile().then((api) => api.remove(rendered));
    };
  };
</script>

<div {@attach widget}></div>
