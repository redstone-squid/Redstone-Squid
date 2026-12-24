// The worker only exists in production builds; see src/sw.ts.
if (import.meta.env.PROD && "serviceWorker" in navigator) {
  // The site works without it, and browsers that block site data refuse it.
  navigator.serviceWorker.register("/sw.js").catch(() => undefined);
}
