import { AsyncLocalStorage } from "node:async_hooks";
import { setTimeZoneSource } from "@/locales/format";
import { setLocaleSource, type Locale } from "@/locales/locale";

type RequestLocale = {
  locale: Locale;
  /** The reader's IANA time zone, or null when neither the account nor the browser names one. */
  timeZone: string | null;
};

// Each request renders in its own async context, so concurrent requests keep their locales.
const current = new AsyncLocalStorage<RequestLocale>();
setLocaleSource(() => {
  const request = current.getStore();
  if (request === undefined)
    throw new Error("No request locale. Render inside middleware or pass a locale explicitly.");
  return request.locale;
});
setTimeZoneSource(() => current.getStore()?.timeZone ?? null);

/** Run `render` with `request` behind `getLocale()` and the times that messages format. */
export function withRequestLocale<T>(request: RequestLocale, render: () => T): T {
  return current.run(request, render);
}
