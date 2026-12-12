import * as m from "@/locales/messages.gen";
import { expect, test } from "@playwright/test";

test("disabled integrations leave both settings pages readable", async ({ request }) => {
  const headers = { Cookie: "__Host-squid_session=member:no-integrations" };
  const apps = await request.get("/settings/apps", { headers });
  expect(apps.status()).toBe(200);
  const html = await apps.text();
  expect(html).toContain(m.settingsCliUnavailable("en"));
  expect(html).toContain(m.settingsGrantsUnavailable("en"));

  const servers = await request.get("/settings/servers", { headers });
  expect(servers.status()).toBe(200);
  const serverHtml = await servers.text();
  expect(serverHtml).toContain(m.settingsServersUnavailable("en"));
  expect(serverHtml).not.toContain('name="label"');
});

test("CLI devices stay visible when Minecraft grants are unavailable", async ({ request }) => {
  const apps = await request.get("/settings/apps", {
    headers: { Cookie: "__Host-squid_session=member:no-minecraft" },
  });
  expect(apps.status()).toBe(200);
  const html = await apps.text();
  expect(html).toContain("Workshop laptop");
  expect(html).toContain(m.settingsGrantsUnavailable("en"));
});
