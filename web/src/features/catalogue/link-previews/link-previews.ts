import { closeHoverCard, defineHoverCard } from "@/ui/overlays/hover-card";
import type { LinkPreviewKind } from "@/features/catalogue/links";
import { PREVIEW_FRAME } from "@/features/catalogue/builds/preview-frame";

// A thumbnail's larger image. Catalogue tables and lists render on the server, so this upgrades
// their existing links without hydrating each row.
defineHoverCard("image", (src, panel, signal) => {
  const image = new Image();
  image.alt = "";
  image.referrerPolicy = "no-referrer";
  image.className = "block h-auto w-full rounded-sm border border-line bg-surface object-contain";
  image.style.aspectRatio = `${String(PREVIEW_FRAME.width)} / ${String(PREVIEW_FRAME.height)}`;
  image.addEventListener("error", closeHoverCard, { once: true, signal });
  image.src = src;
  panel.append(image);
  return !(image.complete && image.naturalWidth === 0);
});

// Previews of references load their card and its code on the first hover.
const baseUrl = document.body.dataset.apiBaseUrl;
if (baseUrl !== undefined) {
  for (const kind of ["build", "record", "tag", "creator", "name"] satisfies LinkPreviewKind[]) {
    defineHoverCard(kind, (value, panel, signal) =>
      import("./link-preview-cards").then(({ showLinkPreview }) =>
        showLinkPreview(baseUrl, kind, value, panel, signal),
      ),
    );
  }
}
