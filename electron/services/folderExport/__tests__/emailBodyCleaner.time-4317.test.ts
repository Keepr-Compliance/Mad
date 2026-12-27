/**
 * @jest-environment node
 *
 * BACKLOG-4317: time the email cleaner needs. Each timing runs in its own process
 * with a hard stop, so a slow cleaner fails the test instead of holding the run.
 */

import { spawnSync } from "child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "fs";
import * as os from "os";
import * as path from "path";
import * as ts from "typescript";

const STOP_MS = 25_000;
let folder = "";

beforeAll(() => {
  folder = mkdtempSync(path.join(os.tmpdir(), "email-cleaner-"));
  for (const name of ["emailBodyCleaner", "emailHtmlLimits"]) {
    const source = readFileSync(path.resolve(__dirname, `../${name}.ts`), "utf8");
    const { outputText } = ts.transpileModule(source, {
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true },
    });
    writeFileSync(path.join(folder, `${name}.js`), outputText);
  }
  writeFileSync(
    path.join(folder, "time.js"),
    `const cleaner = require("./emailBodyCleaner.js");
     const [name, head, unit, count] = JSON.parse(process.argv[2]);
     cleaner.sanitizeEmailBodyHtml("<p>first use</p>");
     const numbers = unit.includes("#");
     let text = numbers ? head : head + unit.repeat(count);
     for (let i = 0; numbers && i < count; i++) text += unit.replace(/#/g, i);
     text += "x";
     const start = performance.now();
     let result;
     try { result = String(cleaner[name](text)).length; } catch (error) { result = error.message; }
     console.log(JSON.stringify({ ms: performance.now() - start, result }));`,
  );
});

afterAll(() => rmSync(folder, { recursive: true, force: true }));

function run(input: [name: string, head: string, unit: string, count: number]): { ms: number; result: number | string } {
  const child = spawnSync(process.execPath, [path.join(folder, "time.js"), JSON.stringify(input)], {
    encoding: "utf8",
    timeout: STOP_MS,
    killSignal: "SIGKILL",
    env: { ...process.env, NODE_PATH: path.resolve(__dirname, "../../../../node_modules") },
  });
  if (child.error || child.signal) return { ms: Infinity, result: "stopped" };
  if (child.status !== 0) throw new Error(child.stderr);
  return JSON.parse(child.stdout) as { ms: number; result: number | string };
}

it.each<[string, string, string, string, number, number]>([
  ["a long word in a style value", "isPlainValue", "", "a", 200_000, 1_000],
  ["a long space in a style value", "isPlainValue", "a", " ", 200_000, 1_000],
  ["many Outlook paragraphs", "sanitizeEmailBodyHtml", "", "<p class=MsoNormal>text <o:p>x</o:p></p>", 20_000, 10_000],
])("cleans in time: %s", (_name, fn, head, unit, count, limit) => {
  const { ms, result } = run([fn, head, unit, count]);
  expect(ms).toBeLessThan(limit);
  expect(typeof result === "number" && result > 0).toBe(true);
}, STOP_MS * 2);

it.each<[string, string, string, number]>([
  ["deep nesting", "", "<div>", 1_000_000],
  ["deep nesting in a short body", "", "<div>", 10_000],
  ["attributes on the body", "", "<body a#=1>", 40_000],
  ["attributes on the html element", "", "<html a#=1>", 40_000],
  ["many elements", "", "<br>", 1_000_000],
  ["comments after the body", "x</body>", "<!--x-->", 1_000_000],
  ["many styles", "", '<p style="color:red">', 1_000_000],
])("refuses in time: %s", (_name, head, unit, count) => {
  const { ms, result } = run(["sanitizeEmailBodyHtml", head, unit, count]);
  expect(ms).toBeLessThan(2_000);
  expect(result).toContain("too large to clean");
}, STOP_MS * 2);
