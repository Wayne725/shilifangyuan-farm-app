import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import test from "node:test";

const ts = createRequire(new URL("../web/package.json", import.meta.url))("typescript");
const source = await readFile(new URL("../web/src/lib/email-typo.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ES2022 } }).outputText;
const { suggestEmailFix } = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString("base64")}`);

test("常見信箱網域打錯時建議正確網域，保留帳號原樣", () => {
  const cases = {
    "buyer01@gmail.con": "buyer01@gmail.com",
    "Amy.Lin@gmial.com": "Amy.Lin@gmail.com",
    "abc@gmai.com": "abc@gmail.com",
    "abc@gmail.co": "abc@gmail.com",
    "abc@gmail.com.tw": "abc@gmail.com",
    "abc@GMAIL.CON": "abc@gmail.com",
    " abc@gmaill.com ": "abc@gmail.com",
    "abc@yahoo.com.t": "abc@yahoo.com.tw",
    "abc@yaho.com.tw": "abc@yahoo.com.tw",
    "abc@yahoo.con.tw": "abc@yahoo.com.tw",
    "abc@hotmial.com": "abc@hotmail.com",
    "abc@outlook.con": "abc@outlook.com",
    "abc@icloud.cmo": "abc@icloud.com",
    "abc@company.con": "abc@company.com",
    "abc@shop.con.tw": "abc@shop.com.tw",
  };
  for (const [typed, expected] of Object.entries(cases)) assert.equal(suggestEmailFix(typed), expected, typed);
});

test("正確或無法判斷的信箱不提醒", () => {
  for (const value of [
    "", "abc", "abc@", "@gmail.com", "abc@gmail.com", "abc@yahoo.com.tw", "abc@yahoo.com", "abc@hotmail.com.tw",
    "abc@ymail.com", "abc@mail.com", "abc@me.com", "abc@qq.com", "abc@163.com", "abc@126.com",
    "abc@iss.nthu.edu.tw", "abc@mx.nthu.edu.tw", "abc@nkust.edu.tw", "abc@ms12.hinet.net", "abc@company.com.tw",
    "abc@gm", "abc@gmail", "abc@gmail.c",
  ]) assert.equal(suggestEmailFix(value), null, value);
});
