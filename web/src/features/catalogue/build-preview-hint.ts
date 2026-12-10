import { PREVIEW_FRAME } from "./preview-frame";

// Catalogue tables and lists render on the server. Upgrade their existing links without
// hydrating each row or requesting the image when the pointer merely crosses it.
class BuildPreviewHint extends HTMLElement {
  private cleanup?: () => void;

  connectedCallback() {
    const link = this.closest("a");
    if (!link || !("showPopover" in HTMLElement.prototype)) return;

    const image = new Image();
    image.alt = "";
    image.popover = "hint";
    if (image.popover !== "hint") image.popover = "auto";
    image.referrerPolicy = "no-referrer";
    image.className =
      "fixed inset-auto m-0 h-auto max-h-dvh w-80 max-w-full rounded-sm border border-line bg-surface object-contain shadow-overlay";
    image.style.aspectRatio = `${PREVIEW_FRAME.width} / ${PREVIEW_FRAME.height}`;
    document.body.append(image);

    const listeners = new AbortController();
    const options = { signal: listeners.signal };
    let showTimer: number | undefined;
    let hideTimer: number | undefined;
    let active: AbortController | undefined;
    const keep = () => {
      window.clearTimeout(hideTimer);
      hideTimer = undefined;
    };
    // The delay lets the pointer cross between the thumbnail and the preview.
    const leave = () => {
      hideTimer ??= window.setTimeout(close, 120);
    };
    const close = () => {
      window.clearTimeout(showTimer);
      keep();
      active?.abort();
      active = undefined;
      image.hidePopover();
    };
    const open = () => {
      keep();
      if (active !== undefined) return;
      active = new AbortController();
      const signal = active.signal;
      window.addEventListener("scroll", close, { signal, capture: true });
      window.addEventListener("resize", close, { signal });
      document.addEventListener(
        "keydown",
        (event) => {
          if (event.key === "Escape") close();
        },
        { signal },
      );
      // Focus can open the preview while the pointer is elsewhere, so pointerleave never
      // fires; any movement away from the thumbnail and preview dismisses it.
      document.addEventListener(
        "pointermove",
        (event) => {
          const target = event.target as Node;
          if (link.contains(target) || image.contains(target)) keep();
          else leave();
        },
        { signal },
      );
      showTimer = window.setTimeout(() => {
        const src = this.dataset.src;
        if (src === undefined) return;
        if (image.getAttribute("src") !== src) image.src = src;
        if (image.complete && image.naturalWidth === 0) return;
        image.showPopover();
        const anchor = link.getBoundingClientRect();
        image.style.left = `${Math.max(0, Math.min(anchor.left, document.documentElement.clientWidth - image.offsetWidth))}px`;
        image.style.top = `${anchor.bottom + image.offsetHeight <= window.innerHeight ? anchor.bottom : Math.max(0, anchor.top - image.offsetHeight)}px`;
      }, 350);
    };

    link.addEventListener(
      "pointerenter",
      (event) => {
        if (event.pointerType !== "touch") open();
      },
      options,
    );
    link.addEventListener("pointerleave", leave, options);
    link.addEventListener(
      "focus",
      () => {
        if (link.matches(":focus-visible")) open();
      },
      options,
    );
    link.addEventListener(
      "blur",
      () => {
        if (!image.matches(":hover") && !link.matches(":hover")) leave();
      },
      options,
    );
    image.addEventListener("pointerenter", keep, options);
    image.addEventListener("pointerleave", leave, options);
    image.addEventListener("error", close, options);
    // The browser light-dismisses popovers too; reset so the next hover opens it again.
    image.addEventListener(
      "toggle",
      (event) => {
        if (event.newState === "closed") close();
      },
      options,
    );
    this.cleanup = () => {
      close();
      listeners.abort();
      image.remove();
    };
  }

  disconnectedCallback() {
    this.cleanup?.();
  }
}

customElements.define("build-preview-hint", BuildPreviewHint);
