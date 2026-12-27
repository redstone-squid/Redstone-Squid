import { originalFileRoute } from "@/navigation/review";
import type { APIRoute } from "astro";
import { catalogueIssueFile } from "@/generated/sdk.gen";
import { requireSession } from "@/server/session";

export const GET: APIRoute = async (context) => {
  const { build, index, revision } = originalFileRoute.read(context.url);
  if (
    build === undefined ||
    build < 1 ||
    index === undefined ||
    index < 0 ||
    revision === undefined ||
    revision < 0
  )
    return new Response(null, { status: 400 });
  const { response } = await catalogueIssueFile({
    client: context.locals.api,
    headers: { Cookie: requireSession(context) },
    path: { build_id: build, index, revision },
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
