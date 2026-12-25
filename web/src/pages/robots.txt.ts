import type { APIRoute } from "astro";
import { NO_FILTERS } from "@/features/catalogue/filters/catalogue-filters";

export const GET: APIRoute = ({ locals }) => {
  const { config } = locals;
  return new Response(
    // Every page links to its own /sign-in?redirect_to=..., so crawlers would fetch one per page.
    // Filters combine into endless listings that each miss the API's caches, and report forms
    // are noindex, so crawlers only spend the server's time on them.
    [
      "User-agent: *",
      "Allow: /",
      "Disallow: /api/",
      "Disallow: /sign-in",
      "Disallow: /zh-cn/sign-in",
      "Disallow: /*/report$",
      "Disallow: /*/report?",
      ...Object.keys(NO_FILTERS).map((filter) => `Disallow: /*?*${filter}=`),
      `Sitemap: ${config.siteUrl}/sitemap.xml`,
      "",
    ].join("\n"),
    {
      headers: {
        "Content-Type": "text/plain; charset=utf-8",
        "Cache-Control": "public, max-age=3600",
      },
    },
  );
};
