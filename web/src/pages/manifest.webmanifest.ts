import type { APIRoute } from "astro";
import { localizePath } from "@/locales/locale";
import * as m from "@/locales/messages.gen";
import { THEME_COLORS } from "@/ui/themes";

export const GET: APIRoute = ({ locals: { locale } }) =>
  Response.json(
    {
      id: "/",
      lang: locale,
      name: m.siteName(locale),
      short_name: m.siteName(locale),
      description: m.footerNote(locale),
      start_url: localizePath("/", locale),
      scope: "/",
      display: "standalone",
      background_color: THEME_COLORS.light,
      theme_color: THEME_COLORS.light,
      color_scheme_dark: {
        background_color: THEME_COLORS.dark,
        theme_color: THEME_COLORS.dark,
      },
      icons: [
        { src: "/pwa-64x64.png", sizes: "64x64", type: "image/png" },
        { src: "/pwa-192x192.png", sizes: "192x192", type: "image/png" },
        { src: "/pwa-512x512.png", sizes: "512x512", type: "image/png" },
        {
          src: "/maskable-icon-512x512.png",
          sizes: "512x512",
          type: "image/png",
          purpose: "maskable",
        },
      ],
    },
    { headers: { "Content-Type": "application/manifest+json; charset=utf-8" } },
  );
