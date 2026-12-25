import node from "@astrojs/node";
import svelte from "@astrojs/svelte";
import tailwindcss from "@tailwindcss/vite";
import { AstroPWAIntegration } from "@vite-pwa/astro";
import { defineConfig } from "astro/config";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { SPECULATION_RULES } from "./src/layouts/speculation-rules";
import { PUBLIC_LOCALES, localizePath } from "./src/locales/locale";

// Changes on every build so installed workers refetch the server-rendered offline pages.
const revision = process.env.GITHUB_SHA ?? String(Date.now());

export default defineConfig({
  adapter: node({ mode: "standalone" }),
  integrations: [
    svelte(),
    // Installable app with an offline page; pages themselves always come from the network.
    // See src/sw.ts. The icons come from public/favicon.svg via `bun run pwa:icons`.
    AstroPWAIntegration({
      strategies: "buildSW",
      injectRegister: false,
      additionalManifestEntries: PUBLIC_LOCALES.flatMap((locale) => [
        { url: localizePath("/offline", locale), revision },
        { url: localizePath("/manifest.webmanifest", locale), revision },
      ]),
      manifest: false, // The locale-aware endpoint serves the install metadata.
      buildSW: {
        swSrc: "src/sw.ts",
        globPatterns: ["_astro/*.css"],
      },
    }),
  ],
  output: "server",
  security: {
    checkOrigin: true,
    // Astro hashes the scripts and styles it emits and sends the policy as a header on
    // server-rendered pages. Not applied under `astro dev`.
    csp: {
      directives: [
        "default-src 'self'",
        // Build previews and avatars are user-submitted HTTPS URLs on any host. The schematic
        // viewer generates its textures as data and blob URLs.
        "img-src 'self' https: data: blob:",
        // Uploaded videos are served from the API's media host, which may be another origin.
        "media-src 'self' https:",
        // The gallery plays linked YouTube and Bilibili videos; Bilibili's player redirects phones
        // to its main site. Report forms show Cloudflare Turnstile's check to signed-out visitors.
        "frame-src https://www.youtube-nocookie.com https://player.bilibili.com https://www.bilibili.com/blackboard/ https://challenges.cloudflare.com",
        // The schematic viewer's mesh workers fetch their WebAssembly from a data URL (Schem-at/schematic-renderer#12).
        "connect-src 'self' data:",
        // The workbench's specimen fonts are inlined into its stylesheet.
        "font-src 'self' data:",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
        // The schematic viewer builds its mesh workers from inline code (Schem-at/schematic-renderer#12).
        "worker-src 'self' blob:",
        // The endpoint is named in the Reporting-Endpoints header set by src/middleware.ts.
        "report-to csp",
      ],
      scriptDirective: {
        // The schematic viewer and its workers compile Nucleation's WebAssembly.
        // Turnstile's script updates in place, so it cannot carry an integrity hash.
        resources: ["'self'", "'wasm-unsafe-eval'", "https://challenges.cloudflare.com"],
        // Chrome ignores 'inline-speculation-rules' once a policy lists hashes, as Astro's does.
        hashes: [
          SPECULATION_RULES,
          readFileSync(new URL("./public/pagination-transition.js", import.meta.url)),
          readFileSync(new URL("./public/list-position.js", import.meta.url)),
          readFileSync(new URL("./public/apple-keys.js", import.meta.url)),
        ].map(
          (source) => `sha256-${createHash("sha256").update(source).digest("base64")}` as const,
        ),
      },
      styleDirective: {
        resources: [
          "'self'",
          // Components put data-driven sizes in style attributes, such as a meter's fill.
          // An attribute cannot hold selectors, so this only lets injected markup restyle itself.
          { resource: "'unsafe-inline'", kind: "attribute" },
        ],
      },
    },
  },
  vite: {
    // The sample API only accepts the configured browser origin.
    server: { strictPort: process.env.DEV_WEB_PORT !== undefined },
    plugins: [
      tailwindcss(),
      {
        name: "squid:client-budget-manifest",
        configEnvironment(name) {
          return name === "client" ? { build: { manifest: true } } : undefined;
        },
      },
    ],
    build: {
      cssMinify: true,
    },
  },
});
