import { expect, test } from "@playwright/test";

test("serves an installable web app manifest", async ({ request }) => {
  const manifest = (await (await request.get("/manifest.webmanifest")).json()) as {
    name: string;
    icons: { purpose?: string }[];
  };
  expect(manifest.name).toBe("Redstone Squid");
  expect(manifest.icons.some((icon) => icon.purpose === "maskable")).toBe(true);
});

test("the Chinese install manifest opens the Chinese site", async ({ request }) => {
  const page = await request.get("/zh-cn/offline");
  expect(await page.text()).toContain('rel="manifest" href="/zh-cn/manifest.webmanifest"');
  const response = await request.get("/zh-cn/manifest.webmanifest");
  expect(response.ok()).toBe(true);
  expect(await response.json()).toMatchObject({
    id: "/",
    lang: "zh-CN",
    name: "红石鱿鱼",
    start_url: "/zh-cn",
  });
});
