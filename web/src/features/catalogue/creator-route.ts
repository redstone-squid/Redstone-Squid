import { Route } from "@/navigation/route";

/** How a creator page lists builds. Cards are the default and leave `view` out of the URL. */
export type CreatorView = "cards" | "table";

/**
 * The query of creator and credited-name pages. Only `update` is meaningful: the path varies.
 * `owner` narrows a name's builds to one owner's public ID, or to `UNATTRIBUTED`.
 */
export const creatorRoute = new Route<{
  view: "table";
  page: number;
  confirm: "clear";
  claim: "1";
  owner: string;
}>("/creators");

export const readCreatorView = (params: URLSearchParams): CreatorView =>
  params.get("view") === "table" ? "table" : "cards";

/** The `owner` value on a credited name's page for builds no public profile owns. */
export const UNATTRIBUTED = "none";
