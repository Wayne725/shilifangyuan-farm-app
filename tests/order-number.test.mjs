import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import test from "node:test";

const ts = createRequire(new URL("../web/package.json", import.meta.url))("typescript");
const source = await readFile(new URL("../web/src/lib/order-number.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ES2022 } }).outputText;
const { displayOrderNumber, isProvisionalOrderNumber } = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString("base64")}`);

test("付款前的暫時編號顯示為付款後產生編號，正式編號原樣顯示", () => {
  assert.equal(displayOrderNumber("PM20261130A1B2C3D4"), "付款後產生編號");
  assert.equal(isProvisionalOrderNumber("PM20261130A1B2C3D4"), true);
  for (const number of ["M2026113019", "O2026113001", "SLF2610100630214389", "PM2026113019", "DEMO-MEAL-001"]) {
    assert.equal(displayOrderNumber(number), number, number);
    assert.equal(isProvisionalOrderNumber(number), false, number);
  }
});
