import { text } from "./query";
import { defineRoute } from "./route";

export const homeRoute = defineRoute("/");
export const aboutRoute = defineRoute("/about");
export const termsRoute = defineRoute("/terms");
export const privacyRoute = defineRoute("/privacy");
export const offlineRoute = defineRoute("/offline");
export const appearanceRoute = defineRoute("/appearance");
export const signInRoute = defineRoute("/sign-in", { redirect_to: text, auth_error: text });
export const signOutRoute = defineRoute("/sign-out", { return: text });
