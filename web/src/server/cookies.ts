import type { APIContext } from "astro";

type Cookies = Pick<APIContext, "cookies">;

/** Preferences saved on this browser. */
type Preference =
  | "time_zone"
  | "theme"
  | "contrast"
  | "records_scope"
  | "filters_more"
  | "shortcuts"
  | "review_list";

export function readPreference({ cookies }: Cookies, name: Preference): string | undefined {
  return cookies.get(name)?.value;
}

/** Store `value`, or delete the cookie for `undefined` to restore the default. */
export function writePreference(
  { cookies }: Cookies,
  name: Preference,
  value: string | undefined,
): void {
  if (value === undefined) {
    cookies.delete(name, { path: "/" });
    return;
  }
  cookies.set(name, value, {
    path: "/",
    // Browsers cap cookie lifetimes at 400 days.
    maxAge: 400 * 24 * 60 * 60,
    sameSite: "lax",
    httpOnly: true,
    // Not `secure`: it holds a browsing preference, and the test server is plain HTTP.
  });
}

/**
 * The cookies the API sets at sign-in: the session and the token that browser writes echo in
 * a `CSRF-Token` header. The site forwards them to the API, restores a missing write token
 * on a signed-in page load, and clears both on sign-out.
 */
const API_SESSION = "__Host-squid_session";
const API_CSRF = "squid_csrf";

/** The visitor's API cookies as a `Cookie` header, or undefined when they have no session. */
export function apiSessionCookie({ cookies }: Cookies): string | undefined {
  const session = cookies.get(API_SESSION)?.value;
  if (session === undefined) return undefined;
  const csrf = cookies.get(API_CSRF)?.value;
  return csrf === undefined
    ? `${API_SESSION}=${session}`
    : `${API_SESSION}=${session}; ${API_CSRF}=${csrf}`;
}

export function apiCsrfToken({ cookies }: Cookies): string | undefined {
  return cookies.get(API_CSRF)?.value;
}

export function restoreApiCsrfToken(context: Cookies): void {
  if (apiCsrfToken(context) !== undefined) return;
  context.cookies.set(API_CSRF, crypto.randomUUID(), { path: "/", secure: true, sameSite: "lax" });
}

export function clearApiSession({ cookies }: Cookies): void {
  cookies.delete(API_SESSION, { path: "/", secure: true, httpOnly: true, sameSite: "lax" });
  cookies.delete(API_CSRF, { path: "/", secure: true, sameSite: "lax" });
}
