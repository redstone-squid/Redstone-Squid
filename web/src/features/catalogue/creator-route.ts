import { Route } from "@/navigation/route";

/** How a creator page lists builds. Cards are the default and leave `view` out of the URL. */
export type CreatorView = "cards" | "table";

/** A creator page's own query. The path is the account's, so only `update` is meaningful. */
export const creatorRoute = new Route<{ view: "table"; page: number; confirm: "clear" }>(
  "/accounts",
);

export const readCreatorView = (params: URLSearchParams): CreatorView =>
  params.get("view") === "table" ? "table" : "cards";
