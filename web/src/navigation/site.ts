import { oneOf, text } from "./query";
import { defineRoute } from "./route";

export const homeRoute = defineRoute("/");
export const aboutRoute = defineRoute("/about");
export const termsRoute = defineRoute("/terms");
export const privacyRoute = defineRoute("/privacy");
export const appearanceRoute = defineRoute("/appearance");
/** `reauth` asks a signed-in visitor to sign in again before a sensitive action. */
export const signInRoute = defineRoute("/sign-in", {
  redirect_to: text,
  auth_error: text,
  reauth: oneOf(["1"]),
});
export const signOutRoute = defineRoute("/sign-out", { return: text });
