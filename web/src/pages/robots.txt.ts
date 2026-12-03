import type { APIRoute } from "astro";

export const GET: APIRoute = ({ locals }) => {
  const { config } = locals;
  return new Response(
    // Every page links to its own /sign-in?redirect_to=..., so crawlers would fetch one per page.
    [
      "User-agent: *",
      "Allow: /",
      "Disallow: /api/",
      "Disallow: /sign-in",
      "Disallow: /zh-cn/sign-in",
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
