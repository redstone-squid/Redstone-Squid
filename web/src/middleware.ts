import { IN_PLACE_HEADER, LANDING_HEADER } from "@/navigation/in-place";
import { signInRoute } from "@/navigation/site";
import { SpanKind, TraceFlags, trace } from "@opentelemetry/api";
import type { APIContext } from "astro";
import { defineMiddleware, sequence } from "astro:middleware";
import { parseTimeZone } from "@/locales/format";
import { DEFAULT_LOCALE, localeFromPath, localizePath, unprefixedPath } from "@/locales/locale";
import { createApiClient, forwardedFor } from "@/server/api";
import { ApiError } from "@/api-client/api-error";
import {
  apiSessionCookie,
  clearApiSession,
  readPreference,
  restoreApiCsrfToken,
} from "@/server/cookies";
import { getRuntimeConfig } from "@/server/config";
import { loadSession, WriteTokenRequired } from "@/server/session";
import { findRedirect } from "@/server/redirects";
import { withRequestLocale } from "@/server/request-locale";
import { traceHttp } from "@/server/telemetry";
import { parseContrast, parseTheme } from "@/ui/themes";

const traceRequest = defineMiddleware((context, next) => {
  if (context.routePattern.startsWith("/telemetry/")) return next();
  return traceHttp(
    "catalogue request",
    SpanKind.SERVER,
    {
      "http.request.method": context.request.method,
      "http.route": context.routePattern,
    },
    async () => {
      const response = await next();
      const span = trace.getActiveSpan()?.spanContext();
      if (
        span?.traceFlags === TraceFlags.SAMPLED &&
        response.headers.get("Content-Type")?.startsWith("text/html") === true
      ) {
        response.headers.append(
          "Server-Timing",
          `squid;desc="00-${span.traceId}-${span.spanId}-01"`,
        );
      }
      return response;
    },
  );
});

/**
 * Set up request locals and log each request.
 *
 * Every route exists once, without a locale prefix. A prefixed request such as `/zh-cn/records`
 * is rewritten to `/records` with `locals.locale` set, so pages never branch on the URL prefix.
 * Configuration is read here so a bad deployment fails with a 500 before the page starts
 * streaming, rather than truncating a 200 response.
 */
const catalogueRequest = defineMiddleware(async (context, next) => {
  if (context.routePattern.startsWith("/telemetry/")) return next();
  const startedAt = performance.now();
  const { pathname, search } = context.url;
  const prefixed = localeFromPath(pathname);
  const route = unprefixedPath(pathname);
  // Astro.rewrite() in a page runs middleware again with an unprefixed URL, such as /404.
  // Locals are only partly set on the first pass, so read them as partial.
  const inherited = context.locals as Partial<App.Locals>;
  const locale = prefixed ?? inherited.locale ?? DEFAULT_LOCALE;
  context.locals.locale = locale;
  const originalUrl = new URL(context.request.url);
  context.locals.requestedPath =
    inherited.requestedPath ?? `${originalUrl.pathname}${originalUrl.search}`;
  // The service worker precaches /offline once, so it follows the device rather than
  // keeping whatever was pinned at install time.
  const followDevice = route === "/offline";
  context.locals.theme = followDevice ? undefined : parseTheme(readPreference(context, "theme"));
  context.locals.contrast = followDevice
    ? undefined
    : parseContrast(readPreference(context, "contrast"));
  context.locals.shortcuts = readPreference(context, "shortcuts") !== "off";
  const log = (event: string, fields: Record<string, unknown>) =>
    JSON.stringify({
      event,
      method: context.request.method,
      path: pathname,
      duration_ms: Math.round(performance.now() - startedAt),
      ...fields,
    });
  // A moved route answers in the request's locale, before any rendering.
  const moved = findRedirect(route);
  if (moved !== undefined) return context.redirect(localizePath(`${moved}${search}`, locale), 308);
  try {
    context.locals.config = getRuntimeConfig();
    context.locals.api = createApiClient(
      locale,
      context.locals.config,
      forwardedFor(context.request, peerAddress(context)),
    );
    // A rewrite to an error page keeps the session the first pass loaded.
    const previousSession = inherited.session;
    context.locals.session =
      previousSession === undefined ? await loadSession(context) : previousSession;
    // Error rewrites turn POSTs into GETs. Only a fresh navigation may restore the token.
    if (
      previousSession === undefined &&
      context.request.method === "GET" &&
      context.locals.session?.user
    )
      restoreApiCsrfToken(context);
    const timeZone = parseTimeZone(
      context.locals.session?.user?.time_zone ?? readPreference(context, "time_zone"),
    );
    context.locals.timeZone = timeZone;
    let response: Response;
    try {
      const cookie = context.locals.session?.user ? apiSessionCookie(context) : undefined;
      if (cookie !== undefined) context.locals.api.setConfig({ headers: { Cookie: cookie } });
      response = await withRequestLocale({ locale, timeZone }, () =>
        prefixed === undefined ? next() : next(route + search),
      );
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      if (error instanceof WriteTokenRequired) {
        response = context.redirect(
          signInRoute.href(
            { query: { return: context.locals.requestedPath, reauth: "1" } },
            { locale },
          ),
          303,
        );
      } else if (error.status === 401 && context.locals.requiresSession) {
        if (apiSessionCookie(context) !== undefined) clearApiSession(context);
        response = context.redirect(
          signInRoute.href({ query: { return: context.locals.requestedPath } }, { locale }),
          303,
        );
      } else {
        context.locals.pageError = error;
        if (error.status >= 500)
          console.error(log("api_failure", { status: error.status, request_id: error.requestId }));
        // The original request may be a POST whose form body was already consumed.
        response = await context.rewrite(
          new Request(new URL("/error", context.url), { headers: context.request.headers }),
        );
      }
    }
    if (
      context.locals.session !== null ||
      context.locals.sessionError ||
      response.status >= 400 ||
      response.status === 303
    )
      response.headers.set("Cache-Control", "private, no-store");
    const landing = response.headers.get("Location");
    if (landing !== null && context.request.headers.has(IN_PLACE_HEADER))
      response = new Response(null, {
        status: 204,
        headers: { [LANDING_HEADER]: landing, "Cache-Control": "private, no-store" },
      });
    console.info(log("http_request", { status: response.status }));
    return response;
  } catch (error) {
    console.error(
      log("http_request_error", { error: error instanceof Error ? error.message : String(error) }),
    );
    throw error;
  }
});

/**
 * The address this request came from. Astro trusts `X-Forwarded-For` only for hosts in
 * `security.allowedDomains`, which is unset, so this is the socket's peer: the gateway in
 * production. Prerendered and test requests have none, and reading it there throws.
 */
function peerAddress(context: APIContext): string | undefined {
  try {
    return context.clientAddress;
  } catch {
    return undefined;
  }
}

/** Headers that complement the content security policy in `astro.config.ts`. */
const securityHeaders = defineMiddleware(async (_context, next) => {
  const response = await next();
  const headers = response.headers;
  headers.set("X-Content-Type-Options", "nosniff");
  headers.set("Referrer-Policy", "strict-origin-when-cross-origin");
  // Browsers ignore this over plain HTTP, so development is unaffected. Subdomains are left
  // out because the host is shared with other services.
  headers.set("Strict-Transport-Security", "max-age=31536000");
  // Nothing on the site opens or is opened by another origin's window, or embeds our files.
  headers.set("Cross-Origin-Opener-Policy", "same-origin");
  headers.set("Cross-Origin-Resource-Policy", "same-origin");
  headers.set("Permissions-Policy", DENIED_FEATURES.map((feature) => `${feature}=()`).join(", "));
  // The policy's `report-to csp` posts violations here; see src/pages/telemetry/csp.ts.
  headers.set("Reporting-Endpoints", 'csp="/telemetry/csp"');
  return response;
});

/** Powerful browser features the site never uses, denied so injected code cannot ask. */
const DENIED_FEATURES = [
  "accelerometer",
  "browsing-topics",
  "camera",
  "display-capture",
  "geolocation",
  "gyroscope",
  "hid",
  "magnetometer",
  "microphone",
  "midi",
  "payment",
  "serial",
  "usb",
];

// The standalone server streams HTML without compression. Keep private responses out
// of the compressor so user input never shares a compression context with session data.
const publicHtml = defineMiddleware(async (context, next) => {
  const response = await next();
  const { headers, body } = response;
  if (
    context.request.method !== "GET" ||
    response.status !== 200 ||
    !body ||
    !headers.get("Content-Type")?.startsWith("text/html") ||
    headers.has("Content-Encoding") ||
    headers.has("Set-Cookie") ||
    headers.get("Cache-Control")?.match(/private|no-store|no-transform/i)
  )
    return response;

  headers.append("Vary", "Accept-Encoding");
  const accepts = context.request.headers.get("Accept-Encoding")?.split(",");
  if (!accepts?.some((encoding) => encoding.trim().toLowerCase() === "gzip")) return response;
  headers.delete("Content-Length");
  headers.set("Content-Encoding", "gzip");
  return new Response(body.pipeThrough(new CompressionStream("gzip")), { headers });
});

// Astro resolves next(path) between middleware steps. Before that, localized pages match /404.
const traceResolvedRoute = defineMiddleware((context, next) => {
  trace.getActiveSpan()?.setAttribute("http.route", context.routePattern);
  return next();
});

export const onRequest = sequence(
  securityHeaders,
  traceRequest,
  publicHtml,
  catalogueRequest,
  traceResolvedRoute,
);
