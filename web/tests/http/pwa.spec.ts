import { expect, test } from "@playwright/test";

test("serves an installable web app manifest", async ({ request }) => {
  const manifest = (await (await request.get("/manifest.webmanifest")).json()) as {
    name: string;
    icons: { purpose?: string }[];
  };
  expect(manifest.name).toBe("Redstone Squid");
  expect(manifest.icons.some((icon) => icon.purpose === "maskable")).toBe(true);
});
