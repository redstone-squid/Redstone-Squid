import type { APIRoute } from "astro";
import { catalogueIssueFile } from "@/generated/sdk.gen";
import { requireSession } from "@/server/session";

export const GET: APIRoute = async (context) => {
  const params = context.url.searchParams;
  const path = {
    build_id: Number(params.get("build")),
    index: Number(params.get("index")),
    revision: Number(params.get("revision")),
  };
  if (!Object.values(path).every(Number.isSafeInteger)) return new Response(null, { status: 400 });
  const { response } = await catalogueIssueFile({
    client: context.locals.api,
    headers: { Cookie: requireSession(context) },
    path,
    parseAs: "stream",
  });
  if (!response?.ok) return new Response(null, { status: response?.status ?? 502 });
  return new Response(response.body, {
    headers: {
      "Content-Type": response.headers.get("content-type") ?? "application/octet-stream",
      "Cache-Control": "private, no-store",
      "X-Content-Type-Options": "nosniff",
      "Content-Security-Policy": "default-src 'none'; sandbox",
    },
  });
};
