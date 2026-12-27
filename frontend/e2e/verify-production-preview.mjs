// Verify that the standalone synthetic put-away page cannot ship with ordinary app assets.
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { basename, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = process.argv[2] || fileURLToPath(new URL("../../smartstock/public/frontend/", import.meta.url));
const markers = ["putaway-demo", "DEMO-SSD-1", "DEMO-CABLE-2", "sample-operator", "tracked-demo-unidentified", "Tracked receiving preview"];
for (const entry of ["index.html", "app.js", "app.css"]) {
  assert(statSync(join(root, entry)).isFile(), `Missing required frontend asset: ${entry}`);
}
function visit(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    assert(!entry.isSymbolicLink(), `Unexpected link in frontend build: ${basename(path)}`);
    if (entry.isDirectory()) visit(path);
    else if (entry.isFile()) {
      assert(!entry.name.includes("putaway-demo"), "The developer-only preview was included in the build");
      if (/\.(?:html|[cm]?js|map|json|css)$/i.test(entry.name)) {
        const content = readFileSync(path, "utf8");
        for (const marker of markers) assert(!content.includes(marker), `Developer sample marker in frontend asset: ${basename(path)}`);
      }
    }
  }
}
visit(root);
console.log("PASS production frontend excludes developer put-away preview and sample data");
