/** Tell the server this browser's time zone, for visitors with none saved on their account. */
// eslint-disable-next-line no-restricted-globals -- this formats nothing, and importing the formatters would add them to every page.
const zone = new Intl.DateTimeFormat().resolvedOptions().timeZone;
// Browsers cap cookie lifetimes at 400 days.
const lifetime = 400 * 24 * 60 * 60;
// eslint-disable-next-line no-restricted-properties -- only the browser knows its zone; src/server/cookies.ts reads it.
document.cookie = `time_zone=${encodeURIComponent(zone)}; path=/; max-age=${String(lifetime)}; samesite=lax`;
