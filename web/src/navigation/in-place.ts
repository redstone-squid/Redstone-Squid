/**
 * A form posted in the background sends `IN_PLACE_HEADER`. Middleware then answers a redirect
 * with a 204 naming its target in `LANDING_HEADER`, since `fetch` follows redirects itself and
 * cannot follow one to another site, such as Discord's sign-in.
 */
export const IN_PLACE_HEADER = "X-In-Place";
export const LANDING_HEADER = "X-Landing";
