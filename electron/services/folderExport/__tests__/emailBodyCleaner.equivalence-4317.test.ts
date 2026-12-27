/**
 * @jest-environment node
 *
 * BACKLOG-4317: the email cleaner returns what the frozen version returns.
 *
 * One stated difference: when nothing would be left of a page with text, or the page
 * has no body, it is refused, so that the export shows the email's plain text.
 */

import { readFileSync } from "fs";
import * as path from "path";
import * as ts from "typescript";
import { isBlankHtml, isPlainValue, sanitizeEmailBodyHtml } from "../emailBodyCleaner";
import { frozenIsPlainValue, frozenSanitizeEmailBodyHtml } from "./helpers/frozenEmailBodyCleaner-4317";

/** mulberry32, fixed seed. */
function randomSource(seed: number): (limit: number) => number {
  let state = seed;
  return (limit) => {
    state = (state + 0x6d2b79f5) | 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) % limit;
  };
}

const REFUSED = Symbol("refused");
const clean = (html: string): string | typeof REFUSED => {
  try {
    return sanitizeEmailBodyHtml(html);
  } catch {
    return REFUSED;
  }
};

/** Compare every input; returns how many outputs had content and how many were refused. */
async function compare(inputs: Iterable<string>): Promise<{ total: number; withContent: number; refused: number }> {
  const count = { total: 0, withContent: 0, refused: 0 };
  for (const input of inputs) {
    // Let the DOM library release what the last inputs used.
    if (count.total++ % 200 === 0) await new Promise((resolve) => setImmediate(resolve));
    const expected = frozenSanitizeEmailBodyHtml(input);
    const actual = clean(input);
    if (actual === REFUSED && isBlankHtml(expected)) count.refused++;
    else if (actual !== expected) expect({ input, output: actual }).toEqual({ input, output: expected });
    if (!isBlankHtml(expected)) count.withContent++;
  }
  return count;
}

function stringLiterals(file: string): string[] {
  const source = ts.createSourceFile(file, readFileSync(file, "utf8"), ts.ScriptTarget.Latest, true);
  const found: string[] = [];
  const visit = (node: ts.Node): void => {
    if (ts.isStringLiteralLike(node)) found.push(node.text);
    ts.forEachChild(node, visit);
  };
  visit(source);
  return found;
}

const PIECES = [
  "<div>", "</div>", '<div style="color:red;font-family:url(x)">', "<span>", "</span>", "<p>", "</p>", "<b>", "</b>",
  '<b title="a&amp;b&quot;<x>">', "<font color=red>", "</font>", '<a href="https://example.com/?a=1&b=2">', "</a>",
  "<table>", "</table>", "<tr>", "<td bgcolor=red>", "</td>", "</tr>", "<ul>", "<li>", "</ul>", "<br>", "<br/>",
  '<img src="x" onerror=y>', '<img alt="&nbsp;\u00a0" src="https://example.com/a.png">', "<o:p>", "</o:p>",
  "<section>", "</section>", "<!-- c -->", "<!--[if mso]>", "<![endif]-->", "<style>", "</style>", "<title>",
  "</title>", "<script>", "</script>", "<svg>", "</svg>", "<math>", "<h1>", "</h2>", "<body class=x>", "</body>",
  "<html>", "<form>", "<input>", "<select>", "<option>", "</select>", "<pre>\n", "&nbsp;", "\u00a0", "&lt;x&gt;",
  "a & b", "text", " ", "\n", '<p is="x">', '<div is="javascript:a" class=k title="</style>">', "<col>",
  "<noscript>", "</noscript>", "<template>", "</template>", "<textarea>", "</textarea>", "<strike>", "<center>",
  "</center>", "<button>", "<frameset>", "<plaintext>", "<dl><dt>", "<dd>", "<caption>", "<blockquote>",
  "</blockquote>",
];

describe("same output as the frozen cleaner", () => {
  it("on every string literal of the cleaning and quote suites", async () => {
    const electron = path.resolve(__dirname, "../../..");
    const literals = [
      "services/__tests__/folderExportEmailCleaning-4314.test.ts",
      "services/__tests__/folderExportService.test.ts",
      "utils/__tests__/quoteStripping.equivalence-4260.test.ts",
      "services/detectSignals/__tests__/fixtures.ts",
    ].flatMap((file) => stringLiterals(path.join(electron, file)));
    const { withContent, refused } = await compare(literals);
    expect(withContent).toBeGreaterThan(500);
    expect(refused).toBe(0);
  });

  it.each([
    ["Gmail", '<div dir="ltr">Friday at 10 works.<div><br></div><div style="font-family:arial,sans-serif;color:rgb(34,34,34)">Thanks &amp; regards</div></div>'],
    ["Outlook for Windows", '<html xmlns:o="urn:x"><head><style><!-- p.MsoNormal {margin:0in;} --></style></head><body lang=EN-US><div class=WordSection1><p class=MsoNormal>Friday at 10 works.<o:p></o:p></p><p class=MsoNormal><o:p>&nbsp;</o:p></p><p class=MsoNormal><span style=\'font-size:11.0pt;font-family:"Calibri",sans-serif;color:#1F497D\'>Alex<o:p></o:p></span></p></div></body></html>'],
    ["Outlook on the web", '<div style="font-family: Aptos, Calibri; font-size: 12pt; color: rgb(0, 0, 0);" class="elementToProof">Friday at 10 works.</div>'],
    ["Apple Mail", '<html><head><meta http-equiv="content-type" content="text/html; charset=utf-8"></head><body style="overflow-wrap: break-word;">Friday at 10 works.<br id="lineBreakAtBeginningOfMessage"><div><br><div>Alex</div></div></body></html>'],
    ["Yahoo", '<html><body><div class="ydp1yahoo-style-wrap" style="font-family:Helvetica;font-size:13px;"><div dir="ltr" data-setdir="false">Friday at 10 works.</div></div></body></html>'],
    ["newsletter table", '<table width="600" cellpadding="0" align="center"><tbody><tr><td bgcolor="#003366" style="padding:8px"><font color="white">Sale</font><img src="https://example.com/a.png" width="1" height="1"></td></tr></tbody></table>'],
  ])("on a message from: %s", async (_name, html) => {
    expect(await compare([html])).toEqual({ total: 1, withContent: 1, refused: 0 });
  });

  it("on nested tags", async () => {
    const deep = [
      ["div", 500],
      ["div", 1_000],
      ["b", 500],
      ["b", 1_000],
      ["o:p", 100],
      ["o:p", 300],
    ].map(([tag, depth]) => `<${tag}>`.repeat(depth as number) + "text" + `</${tag}>`.repeat(depth as number));
    expect(await compare(deep)).toEqual({ total: 6, withContent: 6, refused: 0 });
  }, 60_000);

  it("except HTML without a body, which is refused", () => {
    expect(clean("<frameset><frame src='https://example.com'></frameset>")).toBe(REFUSED);
  });

  it("on random strings of tags and text", async () => {
    const random = randomSource(4317);
    function* inputs(): Generator<string> {
      for (let i = 0; i < 6_000; i++) {
        const few = Array.from({ length: 3 + random(14) }, () => PIECES[random(PIECES.length)]);
        // Every other one ends in text, so that most outputs have something to compare.
        yield Array.from({ length: 2 + random(40) }, () => few[random(few.length)]).join("") + (i % 2 ? "text" : "");
      }
    }
    const { withContent, refused } = await compare(inputs());
    expect(withContent).toBeGreaterThan(2_500);
    expect(refused).toBeLessThan(900);
  }, 120_000);
});

describe("isBlankHtml", () => {
  it.each<[string, boolean]>([
    ["", true],
    [" \n", true],
    ["&nbsp;\u00a0", true],
    ['<div title="a>b"><p class="x">&nbsp;</p><hr></div>', true],
    ['<div title="<img src=x>">\n</div>', true],
    ["<p>a</p>", false],
    ["a", false],
    ["<p></p>a", false],
    ['<div title="a>b"></div>x', false],
    ['<div><img src="https://example.com/a.png"></div>', false],
    ["<img>", false],
    ["<p>&lt;</p>", false],
  ])("%j: %s", (html, blank) => {
    expect(isBlankHtml(html)).toBe(blank);
  });
});

describe("isPlainValue: same answers as the frozen version", () => {
  const TOKENS = ["rgb", "RGBA", "calc", "url", "-", "_", " ", "\t", "\u00a0", "(", ")", "1px", "é", "\u0000", ",", "\\", "@"];

  it("on all strings of up to 4 tokens and on random longer ones", () => {
    let refused = 0;
    let total = 0;
    const check = (value: string): void => {
      const expected = frozenIsPlainValue(value);
      if (isPlainValue(value) !== expected) expect({ value, plain: !expected }).toEqual({ value, plain: expected });
      total++;
      if (!expected) refused++;
    };
    const sweep = (value: string, left: number): void => {
      check(value);
      if (left > 0) for (const token of TOKENS) sweep(value + token, left - 1);
    };
    sweep("", 4);
    const random = randomSource(1);
    // Without the last two tokens, which decide the answer on their own.
    const rest = TOKENS.slice(0, -2);
    for (let i = 0; i < 50_000; i++) {
      check(Array.from({ length: 5 + random(20) }, () => rest[random(rest.length)]).join(""));
    }
    expect(refused).toBeGreaterThan(20_000);
    expect(total - refused).toBeGreaterThan(20_000);
  });
});
