import { execFileSync, spawnSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

// Comparing against Git would reject freshly generated files until they were staged.
const output = mkdtempSync(join(tmpdir(), "squid-sdk-"));
try {
  execFileSync("bun", ["run", "sdk:generate", "--output", output], { stdio: "inherit" });
  const diff = spawnSync("git", ["diff", "--no-index", "--stat", "src/generated", output], {
    stdio: "inherit",
  });
  if (diff.error) throw diff.error;
  if (diff.status !== 0) {
    console.error("The catalogue SDK is stale. Run just generate-api from the repository root.");
    process.exitCode = 1;
  }
} finally {
  rmSync(output, { recursive: true, force: true });
}
