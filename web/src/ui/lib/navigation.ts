/** Enhance only an ordinary click. The browser handles downloads, new tabs and other targets. */
export function isPlainClick(event: MouseEvent): event is MouseEvent & { target: Element } {
  if (
    event.defaultPrevented ||
    event.button !== 0 ||
    event.ctrlKey ||
    event.metaKey ||
    event.shiftKey ||
    event.altKey ||
    !(event.target instanceof Element)
  )
    return false;
  const link = event.target.closest<HTMLAnchorElement>("a[href]");
  return (
    link === null ||
    (!link.hasAttribute("download") && (link.target === "" || link.target === "_self"))
  );
}

/** Whether only the query or fragment can differ from the open page. */
export const isThisPage = (url: URL) =>
  url.origin === location.origin && url.pathname === location.pathname;
