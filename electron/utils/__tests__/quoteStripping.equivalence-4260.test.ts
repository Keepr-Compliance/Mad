/**
 * @jest-environment node
 *
 * BACKLOG-4260: stripHtmlQuotedContent returns, for every input, what the
 * pattern-by-pattern version below returns.
 *
 * The oracle is that version, FROZEN (code only). It is not imported from source,
 * so a change to the module cannot change it.
 *
 * Corpus: every string literal of the suites that already exercise quote
 * stripping, one reply per mail client, all token strings up to length 5 over a
 * small alphabet per quote style, and seeded random strings.
 */

import { readFileSync } from "fs";
import * as path from "path";
import * as ts from "typescript";
import { stripHtmlQuotedContent } from "../quoteStripping";

// Frozen oracle. DO NOT EDIT.
function legacyStrip(html: string): string {
  let result = html;
  result = result.replace(/<div[^>]*id=["']ms-outlook-mobile-body-separator-line["'][^>]*>[\s\S]*$/gi, "");
  result = result.replace(/<hr[^>]*tabindex=["']-1["'][^>]*>[\s\S]*$/gi, "");
  result = result.replace(/<div[^>]*id=["'](?:x_)?divRplyFwdMsg["'][^>]*>[\s\S]*$/gi, "");
  result = result.replace(/<hr[^>]*style=["'][^"']*display:\s*inline-block[^"']*border-top[^"']*["'][^>]*>[\s\S]*$/gi, "");
  result = result.replace(/<hr[^>]*style=["'][^"']*border-top[^"']*display:\s*inline-block[^"']*["'][^>]*>[\s\S]*$/gi, "");
  result = result.replace(/<div[^>]*style=["'][^"']*border:\s*none[^"']*border-top[^"']*["'][^>]*>[\s\S]*$/gi, "");
  result = result.replace(/<div[^>]*class=["'][^"']*protonmail_quote[^"']*["'][^>]*>[\s\S]*$/gi, "");
  result = result.replace(/<div[^>]*class=["'][^"']*gmail_quote[^"']*["'][^>]*>[\s\S]*$/gi, "");
  result = result.replace(/<blockquote[^>]*class=["'][^"']*gmail_quote[^"']*["'][^>]*>[\s\S]*?<\/blockquote>/gi, "");
  result = result.replace(/<blockquote[^>]*type=["']cite["'][^>]*>[\s\S]*?<\/blockquote>/gi, "");
  result = result.replace(/<div[^>]*>-{3,}\s*Original Message\s*-{3,}[\s\S]*$/gi, "");
  result = result.replace(/-{3,}\s*Original Message\s*-{3,}[\s\S]*$/gi, "");
  result = result.replace(/<div[^>]*>On\s.{10,80}\s+wrote:\s*<\/div>/gi, "");
  result = result.replace(/<p[^>]*>On\s.{10,80}\s+wrote:\s*<\/p>/gi, "");
  return result.trim();
}

/** Compare on every input; returns how many inputs lost a quote. */
function compare(inputs: Iterable<string>): { total: number; stripped: number } {
  let total = 0;
  let stripped = 0;
  for (const input of inputs) {
    const expected = legacyStrip(input);
    const actual = stripHtmlQuotedContent(input);
    if (actual !== expected) expect({ input, output: actual }).toEqual({ input, output: expected });
    total++;
    if (expected !== input.trim()) stripped++;
  }
  return { total, stripped };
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

describe("one reply per mail client", () => {
  const OWN = "<div>Friday at 10 works for me.</div>";
  const CLIENTS: [name: string, html: string, expected: string][] = [
    [
      "Gmail",
      `<div dir="ltr">${OWN}</div><br><div class="gmail_quote gmail_quote_container"><div dir="ltr" class="gmail_attr">On Mon, Jan 5, 2026 at 9:00 AM Alex &lt;<a href="mailto:alex@example.com">alex@example.com</a>&gt; wrote:<br></div><blockquote class="gmail_quote" style="margin:0px 0px 0px 0.8ex;border-left:1px solid rgb(204,204,204)">Does Friday work?</blockquote></div>`,
      `<div dir="ltr">${OWN}</div><br>`,
    ],
    [
      "Outlook on the web",
      `${OWN}<hr style="display:inline-block;width:98%" tabindex="-1"><div id="divRplyFwdMsg" dir="ltr"><font face="Calibri"><b>From:</b> Alex</font></div><div>Does Friday work?</div>`,
      OWN,
    ],
    [
      "Outlook for Windows",
      `${OWN}<div><div style="border:none;border-top:solid #E1E1E1 1.0pt;padding:3.0pt 0in 0in 0in"><p class="MsoNormal"><b>From:</b> Alex<br><b>Sent:</b> Monday</p></div></div><p>Does Friday work?</p>`,
      `${OWN}<div>`,
    ],
    [
      "Outlook mobile",
      `${OWN}<div id="ms-outlook-mobile-body-separator-line" dir="ltr"><br></div><div>Does Friday work?</div>`,
      OWN,
    ],
    [
      "Apple Mail",
      `${OWN}<div><br><blockquote type="cite"><div>On Jan 5, 2026, at 9:00 AM, Alex &lt;alex@example.com&gt; wrote:</div><br><div>Does Friday work?</div></blockquote></div>`,
      `${OWN}<div><br></div>`,
    ],
    [
      "Proton Mail",
      `${OWN}<div class="protonmail_quote">On Monday, Alex wrote:<br><blockquote class="protonmail_quote" type="cite">Does Friday work?</blockquote></div>`,
      OWN,
    ],
    [
      "Yahoo (kept: not a style this function knows)",
      `${OWN}<div id="ydp1yahoo_quoted_1" class="ydp1yahoo_quoted"><div>On Monday, January 5, 2026, Alex wrote:</div><div>Does Friday work?</div></div>`,
      `${OWN}<div id="ydp1yahoo_quoted_1" class="ydp1yahoo_quoted"><div>Does Friday work?</div></div>`,
    ],
    [
      "divider line with forwarded headers",
      `${OWN}<div>-----Original Message-----</div><div>From: Alex</div><div>Does Friday work?</div>`,
      OWN,
    ],
    [
      "forwarded message (kept)",
      `${OWN}<div>---------- Forwarded message ---------<br>From: Alex<br>Subject: Friday</div>`,
      `${OWN}<div>---------- Forwarded message ---------<br>From: Alex<br>Subject: Friday</div>`,
    ],
    ["plain-text style quotes inside HTML (kept)", `${OWN}<div>&gt; Does Friday work?</div>`, `${OWN}<div>&gt; Does Friday work?</div>`],
  ];

  it.each(CLIENTS)("%s", (_name, html, expected) => {
    expect(stripHtmlQuotedContent(html)).toBe(expected);
    expect(legacyStrip(html)).toBe(expected);
  });
});

describe("same output as the frozen version", () => {
  it("on every string literal of the existing quote suites", () => {
    const services = path.resolve(__dirname, "../../services");
    const literals = [
      "__tests__/folderExportService.test.ts",
      "__tests__/folderExportEmailCleaning-4314.test.ts",
      "detectSignals/__tests__/fixtures.ts",
      "detectSignals/__tests__/canonicalText.test.ts",
    ].flatMap((file) => stringLiterals(path.join(services, file)));
    const { total, stripped } = compare(literals);
    expect(total).toBeGreaterThan(500);
    expect(stripped).toBeGreaterThan(15);
  });

  /** Per quote style: the pieces of its tag, plus what can stand between them. */
  const ALPHABETS: Record<string, string[]> = {
    "separator id": ["<div ", ">", "a", 'id="', "ms-outlook-mobile-body-separator-line", '"', "'"],
    "reply id": ["<div ", ">", "a", "ID='", "divRplyFwdMsg", "x_", '"'],
    tabindex: ["<hr ", ">", "a", 'tabindex="', "-1", '"', "'"],
    "hr style": ["<hr ", ">", 'style="', "display: inline-block", "border-top", '"', "'"],
    "div style": ["<div ", ">", 'style="', "border:\nnone", "border-top", '"', "'"],
    "proton class": ["<div ", ">", 'class="', "protonmail_quote", " a", '"', "'"],
    "gmail class": ["<div ", ">", "class='", "gmail_quote", " a", '"', "'"],
    "gmail blockquote": ["<blockquote ", ">", 'class="gmail_quote"', 'class="', '"', "a", "</blockquote>"],
    "cite blockquote": ["<BLOCKQUOTE ", ">", 'type="cite"', 'type="', '"', "a", "</blockquote>"],
    divider: ["<div>", ">", "-", "---", " ", "Original Message", "a"],
    "attribution in div": ["<div", ">", "On ", "abcdefghij", " ", " wrote: ", "</div>"],
    "attribution in p": ["<p>", "<pre>", "On\n", "abcdefghij", "\n", "\nwrote:", "</p>"],
  };

  /** All strings of up to `depth` tokens, after a prefix that gets them started. */
  function* sweep(tokens: string[], depth: number, prefix: string): Generator<string> {
    yield prefix;
    if (depth === 0) return;
    for (const token of tokens) yield* sweep(tokens, depth - 1, prefix + token);
  }

  const STARTS: Record<string, string[]> = {
    "separator id": ['x<div id="ms-outlook-mobile-body-separator-line'],
    "reply id": ["x<div id='divRplyFwdMsg"],
    tabindex: ['x<hr tabindex="-1'],
    "hr style": ['x<hr style="display:inline-block', 'x<hr style="border-top'],
    "div style": ['x<div style="border:none'],
    "proton class": ['x<div class="'],
    "gmail class": ["x<div class='"],
    "gmail blockquote": ["x<blockquote class='gmail_quote'", 'x<blockquote class="gmail_quote" class="gmail_quote'],
    "cite blockquote": ["x<blockquote type='cite'"],
    divider: ["x<div>--", "x---Original Message"],
    "attribution in div": ["x<div>On abcdefghij wrote:</div", "x<div>On "],
    "attribution in p": ["x<p>On abcdefghij wrote:</p>", "x<p>On abcdefghi"],
  };

  it.each(Object.keys(ALPHABETS))("on every token string: %s", (style) => {
    let stripped = 0;
    for (const start of ["", ...STARTS[style]]) {
      stripped += compare(sweep(ALPHABETS[style], 5, start)).stripped;
    }
    expect(stripped).toBeGreaterThan(50);
  });

  it("on the length limits of the attribution line", () => {
    const inputs: string[] = [];
    for (let length = 0; length <= 90; length++) {
      for (const space of [" ", "   ", "\n", "\u00a0", "\u2028", " ".repeat(90)]) {
        for (const text of ["a".repeat(length), " ".repeat(length), "a".repeat(length) + "\n" + "a".repeat(12)]) {
          for (const tag of ["div", "p"]) {
            inputs.push(`<${tag}>On ${text}${space}wrote:</${tag}>`);
            inputs.push(`<${tag}>On abcdefghij wrote:</${tag}>${text}${space}wrote:${space}</${tag}> end`);
          }
        }
      }
    }
    expect(compare(inputs).stripped).toBeGreaterThan(1000);
  });

  it("on random strings over all pieces", () => {
    const pieces = [
      ...Object.values(ALPHABETS).flat(),
      "\u00a0", "\u2028", "\u0130", "\u017f", "\u212a", "<", "&gt;", "</BLOCKQUOTE>", "-----Original Message-----",
    ];
    // mulberry32, fixed seed.
    let state = 4260;
    const random = (limit: number): number => {
      state = (state + 0x6d2b79f5) | 0;
      let t = Math.imul(state ^ (state >>> 15), 1 | state);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) % limit;
    };
    function* inputs(): Generator<string> {
      for (let i = 0; i < 100_000; i++) {
        const few = Array.from({ length: 3 + random(9) }, () => pieces[random(pieces.length)]);
        yield Array.from({ length: 2 + random(20) }, () => few[random(few.length)]).join("");
      }
    }
    expect(compare(inputs()).stripped).toBeGreaterThan(5_000);
  });
});
