import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import type { BaselinePreferences } from "@/generated/types.gen";
import { createApiClient } from "@/server/api";
import type { RuntimeConfig } from "@/server/config";

const API = "https://api.catalogue.test";
const config: RuntimeConfig = {
  apiBaseUrl: "https://catalogue.test",
  apiInternalUrl: API,
  siteUrl: "https://catalogue.test",
  discordCommunityUrl: "https://discord.gg/redstone",
  botInviteUrl: "https://discord.com/oauth2/authorize",
  turnstileSiteKey: null,
};
const preferences: BaselinePreferences = { options: [], selection: null, default: 0 };

const server = setupServer();
beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
afterEach(() => {
  server.resetHandlers();
  vi.useRealTimers();
});
afterAll(() => server.close());

/** Count title-baseline requests, answering with `status`. */
function answer(status = 200) {
  const cookies: (string | null)[] = [];
  server.use(
    http.get(`${API}/v1/title-baseline`, ({ request }) => {
      cookies.push(request.headers.get("Cookie"));
      return status === 200
        ? HttpResponse.json(preferences)
        : HttpResponse.json({ title: "Unavailable" }, { status });
    }),
  );
  return cookies;
}

// The module keeps the shared copy, so each test loads a fresh one.
async function loader() {
  vi.resetModules();
  return (await import("@/server/baselines")).loadBaselines;
}

describe("title baselines", () => {
  const client = createApiClient("en", config, undefined);

  it("asks the API once for every signed-out page in the window", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    const loadBaselines = await loader();
    const cookies = answer();
    await Promise.all([loadBaselines(client, undefined), loadBaselines(client, undefined)]);
    expect(cookies).toHaveLength(1);
    vi.advanceTimersByTime(30_000);
    await loadBaselines(client, undefined);
    expect(cookies).toHaveLength(2);
  });

  it("asks again after a failure instead of serving it to the next visitor", async () => {
    const loadBaselines = await loader();
    answer(503);
    await expect(loadBaselines(client, undefined)).rejects.toMatchObject({ status: 503 });
    const cookies = answer();
    await expect(loadBaselines(client, undefined)).resolves.toEqual(preferences);
    expect(cookies).toHaveLength(1);
  });

  it("asks for every signed-in page, since the saved choice is the viewer's", async () => {
    const loadBaselines = await loader();
    const cookies = answer();
    await loadBaselines(client, "squid_session=a");
    await loadBaselines(client, "squid_session=a");
    expect(cookies).toEqual(["squid_session=a", "squid_session=a"]);
  });
});
