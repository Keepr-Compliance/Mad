/**
 * @jest-environment node
 *
 * BACKLOG-4260: quote stripping runs in linear time and reads the whole body.
 *
 * Each timing runs in its own process with a hard stop, so a slow scan fails the
 * test instead of holding the run. The limit is more than 10 times what each
 * scan needs on a laptop (under 0.2 s), which leaves room for a slow CI machine.
 */

import { spawnSync } from "child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "fs";
import * as os from "os";
import * as path from "path";
import * as ts from "typescript";
import type { Communication } from "../../types/models";
import { stripHtmlQuotedContent, stripPlainTextQuotedContent } from "../quoteStripping";
import { generateEmailHTML, generateEmailThreadHTML } from "../../services/folderExport/emailExportHelpers";
import { sanitizeEmailBodyHtml } from "../../services/folderExport/emailBodyCleaner";

const LIMIT_MS = 2_000;
const STOP_MS = 15_000;
const M = 1_000_000;

let folder = "";

beforeAll(() => {
  folder = mkdtempSync(path.join(os.tmpdir(), "quote-stripping-"));
  const source = readFileSync(path.resolve(__dirname, "../quoteStripping.ts"), "utf8");
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  });
  writeFileSync(path.join(folder, "quoteStripping.js"), outputText);
  writeFileSync(
    path.join(folder, "time.js"),
    `const strip = require("./quoteStripping.js")[process.argv[2]];
     const [head, unit, size] = JSON.parse(process.argv[3]);
     const text = head + unit.repeat(Math.ceil(size / unit.length)) + "x";
     const start = performance.now();
     strip(text);
     console.log(JSON.stringify({ length: text.length, ms: performance.now() - start }));`,
  );
});

afterAll(() => rmSync(folder, { recursive: true, force: true }));

function timeOf(name: string, input: [head: string, unit: string, size: number]): number {
  const run = spawnSync(process.execPath, [path.join(folder, "time.js"), name, JSON.stringify(input)], {
    encoding: "utf8",
    timeout: STOP_MS,
    killSignal: "SIGKILL",
  });
  if (run.error || run.signal) return Infinity;
  if (run.status !== 0) throw new Error(run.stderr);
  const { length, ms } = JSON.parse(run.stdout) as { length: number; ms: number };
  expect(length).toBeGreaterThanOrEqual(input[2]);
  return ms;
}

describe("stripHtmlQuotedContent: time on long bodies", () => {
  it.each<[string, string, string, number]>([
    ["ordinary paragraphs", "", '<div class="a"><p style="color:#222">The inspection is on Friday.</p></div>\n', M],
    ["div openers", "", "<div", M],
    ["hr openers", "", "<hr", M],
    ["p openers", "", "<p", M],
    ["blockquote openers", "", "<blockquote", M],
    ["a row of dashes", "<p>a</p>", "-", M],
    ["a long hr style", "<hr style='", "border-top display:inline-block ", M],
    ["a long div style", "<div style='", "border:none border-top ", M],
    ["a long class value", '<div class="', "gmail_quote ", M],
    ["many Gmail blockquotes", "", '<blockquote class="gmail_quote">', 5 * M],
    ["many cited blockquotes", "", '<blockquote type="cite">', 5 * M],
    ["one tag with many attributes", "<blockquote ", 'class="gmail_quote" ', 5 * M],
    ["many attribution lines in p", "", "<p>On aaaaaaaaaaa wrote:</p>", 5 * M],
    ["many attribution lines in div", "", "<div>On aaaaaaaaaaa wrote:</div>", 5 * M],
    ["attribution openers before a long space", "<p>On ".repeat(13), " ", 10 * M],
  ])("%s", (_name, head, unit, size) => {
    expect(timeOf("stripHtmlQuotedContent", [head, unit, size])).toBeLessThan(LIMIT_MS);
  }, STOP_MS * 2);
});

describe("stripPlainTextQuotedContent: time on long bodies", () => {
  it.each<[string, string, string, number]>([
    ["ordinary lines", "", "The inspection is on Friday.\n> quoted\n", M],
    ["a row of dashes", "", "-", 5 * M],
    ["a long space after On", "On ", " ", M / 5],
  ])("%s", (_name, head, unit, size) => {
    expect(timeOf("stripPlainTextQuotedContent", [head, unit, size])).toBeLessThan(LIMIT_MS);
  }, STOP_MS * 2);
});

describe("a long body is read to its end", () => {
  const LAST_LINE = "The final price is $512,000.";
  const paragraphs = (size: number): string => "<p>The inspection is on Friday.</p>\n".repeat(Math.ceil(size / 36));

  it("keeps the last line of a 5 million character body, and a 2 million character attribute", () => {
    const html = `${paragraphs(5 * M)}<p>${LAST_LINE}</p>`;
    expect(stripHtmlQuotedContent(html)).toBe(html);
    const picture = `<img src="data:image/png;base64,${"A".repeat(2 * M)}"><p>${LAST_LINE}</p>`;
    expect(stripHtmlQuotedContent(picture)).toBe(picture);
    const text = `${"The inspection is on Friday.\n".repeat(200_000)}${LAST_LINE}`;
    expect(stripPlainTextQuotedContent(text)).toBe(text);
  });

  it("removes a quote that starts after 5 million characters", () => {
    const own = `${paragraphs(5 * M)}<p>${LAST_LINE}</p>`;
    expect(stripHtmlQuotedContent(`${own}<div class="gmail_quote">Earlier message</div>`)).toBe(own);
    const block = '<blockquote type="cite">Earlier message</blockquote>';
    expect(stripHtmlQuotedContent(`${own}${block}<p>After</p>`)).toBe(`${own}<p>After</p>`);
  });

  it("the exported pages contain the last line of a long email and not its quote", async () => {
    const email = {
      id: "email-1",
      subject: "Inspection",
      sender: "alice@example.com",
      recipients: "bob@example.com",
      sent_at: "2024-01-15T10:00:00Z",
      body: `${paragraphs(300_000)}<p>${LAST_LINE}</p><div class="gmail_quote">Earlier message</div>`,
    } as unknown as Communication;
    for (const page of [
      generateEmailHTML(email, [], true, sanitizeEmailBodyHtml),
      await generateEmailThreadHTML([email], () => [], sanitizeEmailBodyHtml),
    ]) {
      expect(page.split("The inspection is on Friday.").length - 1).toBe(Math.ceil(300_000 / 36));
      expect(page).toContain(LAST_LINE);
      expect(page).not.toContain("Earlier message");
    }
  }, 60_000);
});
