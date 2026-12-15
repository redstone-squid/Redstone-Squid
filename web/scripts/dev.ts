import "./i18n/build";
import { spawn } from "node:child_process";
import { FIXTURE_API_COMMAND } from "@tests/support/servers";

// Keep the dev servers separate from Playwright's reusable production servers.
const fixtures = !process.argv.includes("--api");
const port = process.env.DEV_WEB_PORT ?? "4322";
const apiPort = fixtures ? (process.env.FIXTURE_API_PORT ?? "8788") : "8000";
const host = "127.0.0.1";
const site = `http://${host}:${port}`;
const api = `http://${host}:${apiPort}`;

// Keep Astro in the foreground even when the caller is an editor agent.
const catalogue = spawn(
  "node",
  ["node_modules/astro/bin/astro.mjs", "dev", "--ignore-lock", "--host", host, "--port", port],
  {
    env: {
      ...process.env,
      DEV_WEB_PORT: port,
      ASTRO_TELEMETRY_DISABLED: "1",
      SITE_URL: site,
      API_BASE_URL: api,
      API_INTERNAL_URL: api,
    },
    stdio: "inherit",
  },
);
const fixture = fixtures
  ? spawn(FIXTURE_API_COMMAND[0], FIXTURE_API_COMMAND.slice(1), {
      env: { ...process.env, FIXTURE_API_PORT: apiPort, FIXTURE_API_HOST: host },
      stdio: "inherit",
    })
  : undefined;

function stop() {
  catalogue.kill();
  fixture?.kill();
}
process.once("SIGINT", stop);
process.once("SIGTERM", stop);
for (const child of [catalogue, fixture]) {
  child?.on("exit", (code) => {
    if (code !== null && code !== 0) process.exitCode = code;
    stop();
  });
  child?.on("error", (error) => {
    console.error(error.message);
    process.exitCode = 1;
    stop();
  });
}
console.info(`${site}/builds · ${site}/records · ${site}/design-system`);
