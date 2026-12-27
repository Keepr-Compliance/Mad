/**
 * @jest-environment node
 *
 * BACKLOG-4317: which emails are too large to clean, and that the tree measured
 * before cleaning is the tree the DOM library builds.
 */

import { JSDOM } from "jsdom";
import { sanitizeEmailBodyHtml } from "../emailBodyCleaner";
import { checkEmailHtml, EmailHtmlTooLargeError, MAX_NESTING, readDocument, type TreeNode } from "../emailHtmlLimits";
import * as limits from "../emailHtmlLimits";

const KEPT = new Set(["body", "a", "b", "div", "p", "table", "tbody", "tr", "td", "li", "ul", "br", "img", "font"]);

const refusal = (check: () => void): string => {
  try {
    check();
    return "accepted";
  } catch (error) {
    expect(error).toBeInstanceOf(EmailHtmlTooLargeError);
    return (error as Error).message.replace(/^.*: /, "");
  }
};
const refusalOf = (html: string): string => refusal(() => checkEmailHtml(html, KEPT));
const numbered = (count: number, piece: (i: number) => string): string =>
  Array.from({ length: count }, (_, i) => piece(i)).join("");

/** Names, attributes and text of a tree. */
const sketch = (node: TreeNode): unknown[] => [
  node.nodeName,
  node.value ?? node.data ?? "",
  (node.attrs ?? []).map(({ name, value }) => `${name}=${value}`),
  Array.from(node.childNodes ?? []).map(sketch),
];

describe("nesting", () => {
  it.each([
    [MAX_NESTING - 1, "accepted"],
    [MAX_NESTING, "accepted"],
    [MAX_NESTING + 1, "nesting"],
  ])("%d nested divs: %s", (depth, expected) => {
    expect(MAX_NESTING).toBe(3_000);
    expect(refusalOf("<div>".repeat(depth) + "text")).toBe(expected);
    expect(refusalOf("<div>".repeat(depth) + "text" + "</div>".repeat(depth))).toBe(expected);
  });

  it.each([
    ["attribute values with quotes inside", "<div a=b'c d=e\"f>"],
    ["quotes in attribute names", "<div a'=1 \"b=2>"],
    ["an equals sign before a name", "<div ='>'>"],
    ["values that contain a tag end", '<div title=">">'],
    ["closing tags inside a comment", "<div><!-- </div> -->"],
    ["closing tags inside a style", "<div><style></div></style>"],
    ["closing tags that are ignored", "<span><div></span>"],
    ["self-closing HTML tags", "<div/>"],
    ["HTML tags inside SVG", "<svg><foreignObject><div/>"],
    ["self-closing tags after SVG", "<svg></svg><div/>"],
    ["other tags inside math", "<math><mi><div/>"],
    ["upper case", "<DIV\n>"],
  ])("counts %s", (_name, unit) => {
    expect(refusalOf(unit.repeat(MAX_NESTING + 1))).toMatch(/^(nesting|elements)$/);
  });

  it.each([
    "<p>x", "<li>x", "<option>x", "<a name=x>y", "<br>", "<img src=x>", "<div>x</div>", "<p><span>x</p>",
    "<b><div>x</b></div>", "<h1>x</h2>", "<p class=x><o:p>&nbsp;</o:p></p>", "<!--[if mso]><td><![endif]-->",
    "<p title='<div>'>x", "<svg><path/></svg>",
  ])("accepts many tags that follow each other: %s", (unit) => {
    expect(refusalOf(unit.repeat(2_000))).toBe("accepted");
  });
});

describe("cleaning at the nesting limit", () => {
  const nested = (depth: number): string => "<div>".repeat(depth) + "<b>text</b>" + "</div>".repeat(depth);

  it.each([MAX_NESTING - 1, MAX_NESTING])("%d deep: cleaned, with its formatting", (depth) => {
    // The bold tag is one level further down.
    const html = nested(depth - 1);
    expect(sanitizeEmailBodyHtml(html) === html).toBe(true);
  }, 60_000);

  it(`${MAX_NESTING + 1} deep: refused`, () => {
    expect(refusal(() => sanitizeEmailBodyHtml(nested(MAX_NESTING)))).toBe("nesting");
  });
});

describe("total work", () => {
  it.each<[string, string, string]>([
    ["many elements", "<br>".repeat(700_000), "elements"],
    ["formatting tags repeated in every paragraph", numbered(500, (i) => `<p><b title=${i}>x</p>`), "elements"],
    ["formatting tags repeated in every block", numbered(500, (i) => `<div><font size=${i}>x</div>`), "elements"],
    ["many elements deep down", "<div>".repeat(2_000) + "<br>".repeat(20_000), "elements"],
    ["closing tags that match nothing", "<span>".repeat(2_000) + "</div>".repeat(20_000), "elements"],
    ["text put before a table", "<table><p>x".repeat(20_000), "elements"],
    ["comments before the page", "<!-- x -->".repeat(20_000), "elements"],
    ["many removed elements in one place", "<section>x</section>".repeat(20_000), "removed elements"],
    ["many long styles", `<p style="font:${"a ".repeat(24_000)}">x`.repeat(20), "elements"],
    ["attributes added to the body", numbered(40_000, (i) => `<body a${i}=1>`), "attributes"],
    ["attributes added to the html element", numbered(40_000, (i) => `<html a${i}=1>`), "attributes"],
    ["repeated body tags", "<body a=1>".repeat(3_000_000), "elements"],
    ["one tag with many attributes", `<p ${numbered(300, (i) => `a${i} `)}>`, "attributes"],
    ["one unfinished tag with many attributes", `<p ${numbered(200_000, (i) => `a${i} `)}`, "attributes"],
    ["removed elements around each other", "<section><div>".repeat(1_000) + "x", "elements"],
    ["many children of a removed element", `<section>${"<p>x</p>".repeat(10_000)}</section>`, "elements"],
    ["a long style", `<p style="font:${"a ".repeat(26_000)}">x`, "style"],
  ])("refuses %s", (_name, html, reason) => {
    expect(refusalOf(html)).toBe(reason);
  });

  it.each<[string, string]>([
    ["a long newsletter", '<table><tr><td style="color:red;padding:4px"><a href="https://example.com/">Sale</a></td></tr></table>'.repeat(40_000)],
    ["a long Outlook message", `<p class=MsoNormal style='margin:0in;font-size:11.0pt;font-family:"Calibri",sans-serif'>Friday at 10 works.<o:p></o:p></p>`.repeat(35_000)],
    ["a picture inside a style", `<div style="background:url(data:image/png;base64,${"Ab1+".repeat(10_000)})">x</div>`],
    ["a large embedded picture", `<img src="data:image/png;base64,${"Ab1+".repeat(2_000_000)}">`],
    ["a long text", `<p>${"word ".repeat(1_000_000)}</p>`],
  ])("accepts %s", (_name, html) => {
    expect(refusalOf(html)).toBe("accepted");
  });
});

it("reads tags, comments, entities and characters the same wherever the text is cut", () => {
  const html = "<div title='a>b'>\r\n&amp;&notit;\u{1f600}<!-- <p> --><svg/><br/></div><p>x";
  const whole = JSON.stringify(sketch(readDocument(html, html.length)));
  expect(whole).toContain("\u{1f600}");
  for (let chunk = 1; chunk < html.length; chunk++) {
    expect(JSON.stringify(sketch(readDocument(html, chunk)))).toBe(whole);
  }
  // At the length used for emails.
  for (let shift = 0; shift < html.length; shift++) {
    const filler = "y".repeat(16_384 - shift);
    const cut = JSON.stringify(sketch(readDocument(filler + html))).replace(filler, "FILLER");
    expect(cut === JSON.stringify(sketch(readDocument(`FILLER${html}`, Infinity)))).toBe(true);
  }
});

describe("after parsing", () => {
  it("the tree the DOM library built is measured again", () => {
    // Without the check before parsing, the second one refuses.
    const before = jest.spyOn(limits, "checkEmailHtml").mockImplementation(() => undefined);
    try {
      expect(refusal(() => sanitizeEmailBodyHtml("<div>".repeat(MAX_NESTING + 1) + "text"))).toBe("nesting");
      expect(before).toHaveBeenCalledTimes(1);
    } finally {
      before.mockRestore();
    }
    // The next email is cleaned as usual.
    expect(sanitizeEmailBodyHtml('<p onclick="run()">Next <b>email</b></p>')).toBe("<p>Next <b>email</b></p>");
  }, 60_000);

  it("the tree measured before cleaning is the tree that is built", async () => {
    const PIECES = [
      "<div>", "</div>", "<div/>", "<span>", "</span>", "<p>", "</p>", "<b>", "</b>", "<b title=1>", "<i>", "<font a=1>",
      "<font a=2>", "</font>", "<a href=x>", "</a>", "<table>", "</table>", "<tr>", "<td>", "</td>", "<ul>", "<li>",
      "</ul>", "<svg>", "</svg>", "<svg/>", "<foreignObject>", "<title>", "</title>", "<math>", "<mi>", "</math>",
      "<annotation-xml encoding='text/html'>", "<![CDATA[", "]]>", "<style>", "</style>", "<!--", "-->", "--!>", "<!-->",
      "<div a='", "<div a=\"", "'>", '">', "<div =\"", "<div a=b'c>", "<div a'=\">", "=", "'", '"', ">", "/>", "<select>",
      "</select>", "<option>", "<button>", "<template>", "</template>", "<noscript>", "</noscript>", "<textarea>",
      "</textarea>", "<h1>", "</h2>", "<dl><dt>", "<dd>", "<form>", "<nobr>", "<br/>", "<hr>", "text", " ", "<body>", "<html>",
    ];
    let state = 43170;
    const random = (limit: number): number => {
      state = (state + 0x6d2b79f5) | 0;
      let t = Math.imul(state ^ (state >>> 15), 1 | state);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) % limit;
    };
    const parser = new (new JSDOM("").window.DOMParser)();
    const shape = (root: TreeNode): { elements: number; depth: number } => {
      const found = { elements: 0, depth: 0 };
      const stack = [{ node: root, depth: 0 }];
      for (let item = stack.pop(); item; item = stack.pop()) {
        const { node, depth } = item;
        if (!node.nodeName.startsWith("#")) {
          found.elements++;
          found.depth = Math.max(found.depth, depth);
        }
        const children = [...Array.from(node.childNodes ?? []), ...(node.content ? [node.content] : [])];
        for (const child of children) stack.push({ node: child, depth: depth + 1 });
      }
      return found;
    };

    let compared = 0;
    let deepest = 0;
    for (let i = 0; i < 8_000; i++) {
      if (i % 200 === 0) await new Promise((resolve) => setImmediate(resolve));
      const few = Array.from({ length: 3 + random(9) }, () => PIECES[random(PIECES.length)]);
      const html = Array.from({ length: 2 + random(60) }, () => few[random(few.length)]).join("");
      const built = shape(parser.parseFromString(html, "text/html") as unknown as TreeNode);
      const before = shape(readDocument(html));
      // Read in pieces of any length, the tree is the same.
      for (const chunk of [1, 7]) expect({ html, ...shape(readDocument(html, chunk)) }).toEqual({ html, ...before });
      if (built.depth !== before.depth || built.elements !== before.elements) {
        expect({ html, ...before }).toEqual({ html, ...built });
      }
      compared++;
      deepest = Math.max(deepest, built.depth);
    }
    expect(compared).toBe(8_000);
    expect(deepest).toBeGreaterThan(40);
  }, 120_000);
});
