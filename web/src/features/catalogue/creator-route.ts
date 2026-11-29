import { Route } from "@/navigation/route";

/** How a creator page lists builds. Cards are the default and leave `view` out of the URL. */
export type CreatorView = "cards" | "table";

/** The query shared by account and credited-name pages. Only `update` is meaningful: the path varies. */
export const creatorRoute = new Route<{
  view: "table";
  page: number;
  confirm: "clear";
  claim: "1";
}>("/accounts");

export const readCreatorView = (params: URLSearchParams): CreatorView =>
  params.get("view") === "table" ? "table" : "cards";
