import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import ts from "typescript";

const compilerOptions = {
  allowJs: true,
  checkJs: true,
  noEmit: true,
  skipLibCheck: true,
  target: ts.ScriptTarget.ES2022,
  module: ts.ModuleKind.NodeNext,
  types: ["node"],
};

// Catch unknown identifiers without imposing full TypeScript types on JS/browser fixtures.
function missingNames(files) {
  const program = ts.createProgram(files, compilerOptions);
  return files.flatMap(path => {
    const source = program.getSourceFile(path);
    assert.ok(source, `Browser fixture not found: ${path}`);
    return program.getSemanticDiagnostics(source)
      .filter(diagnostic => [2304, 2552].includes(diagnostic.code))
      .map(diagnostic => {
        const { line } = source.getLineAndCharacterOfPosition(diagnostic.start ?? 0);
        return `${basename(path)}:${line + 1}: ${ts.flattenDiagnosticMessageText(diagnostic.messageText, " ")}`;
      });
  });
}

test("mock and ERPNext browser fixtures use declared names", () => {
  const files = ["real-smoke.mjs", "receiving.mjs"].map(name => fileURLToPath(new URL(name, import.meta.url)));
  assert.deepEqual(missingNames(files), []);
});

test("an editor from another test block is not in scope", () => {
  const directory = mkdtempSync(join(tmpdir(), "smartstock-browser-scope-"));
  try {
    const file = join(directory, "wrong-context.mjs");
    writeFileSync(file, '{ const ctx = { newPage() {} }; }\nawait ctx.newPage();\n');
    const diagnostics = missingNames([file]);
    assert.equal(diagnostics.length, 1);
    assert.match(diagnostics[0], /wrong-context\.mjs:2: Cannot find name 'ctx'/);
  } finally {
    rmSync(directory, { recursive: true });
  }
});
