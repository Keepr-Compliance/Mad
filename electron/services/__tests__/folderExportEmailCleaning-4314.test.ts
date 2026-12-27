/**
 * @jest-environment node
 */

/**
 * BACKLOG-4314: every email export (one PDF per email, one PDF per thread,
 * combined PDF) cleans the email's HTML the same way, and the page printed by
 * the folder export is static.
 *
 * Asserts on the HTML each export writes for printing, through the public
 * export methods.
 */

const htmlPages: string[] = [];

jest.mock("electron", () => ({
  BrowserWindow: jest.fn().mockImplementation(() => {
    const handlers: Record<string, () => void> = {};
    return {
      loadFile: async () => {
        if (handlers["did-finish-load"]) setImmediate(handlers["did-finish-load"]);
      },
      webContents: {
        printToPDF: jest.fn().mockResolvedValue(Buffer.from("mock-pdf-data")),
        on: (event: string, cb: () => void) => {
          handlers[event] = cb;
        },
      },
      close: jest.fn(),
      isDestroyed: () => false,
    };
  }),
  app: { getPath: (kind: string) => `/mock/${kind}` },
}));

jest.mock("fs/promises", () => ({
  writeFile: jest.fn(async (_path: string, content: unknown) => {
    if (typeof content === "string" && content.includes("<!DOCTYPE html>")) htmlPages.push(content);
  }),
  mkdir: jest.fn().mockResolvedValue(undefined),
  access: jest.fn().mockResolvedValue(undefined),
  copyFile: jest.fn().mockResolvedValue(undefined),
  unlink: jest.fn().mockResolvedValue(undefined),
}));

jest.mock("../logService", () => {
  const log = jest.fn();
  return { __esModule: true, default: { info: log, warn: log, error: log, debug: log, log } };
});

jest.mock("../databaseService", () => ({
  default: {
    getRawDatabase: () => ({ prepare: () => ({ all: () => [] }) }),
  },
}));

import { BrowserWindow } from "electron";
import { JSDOM } from "jsdom";
import type { Communication } from "../../types/models";
import type { TransactionWithDetails } from "../transactionService/types";
import folderExportService from "../folderExportService";
import { generateEmailHTML, generateEmailThreadHTML } from "../folderExport/emailExportHelpers";
import { sanitizeEmailBodyHtml } from "../folderExport/emailBodyCleaner";
import { testExportPlan } from "./helpers/exportPlanFixture";

const transaction = {
  id: "txn-4314",
  user_id: "user-123",
  property_address: "456 Email Ave",
  transaction_type: "purchase",
  created_at: "2024-01-01T00:00:00Z",
} as unknown as TransactionWithDetails;

/**
 * One email row, field for field as getCommunicationsWithMessages() selects it
 * (electron/services/db/communicationDbService.ts:904-984): `body` is
 * emails.body_html, `body_plain` and `body_text` are emails.body_plain, and the
 * message-only columns are NULL.
 */
function emailRow(html: string | null, plain: string | null): Communication {
  return {
    id: "email-1",
    communication_id: "comm-1",
    user_id: "user-123",
    transaction_id: "txn-4314",
    message_id: null,
    email_id: "email-1",
    link_source: "auto",
    link_confidence: 0.9,
    match_reason: null,
    linked_at: "2024-01-15T10:00:00Z",
    created_at: "2024-01-15T10:00:00Z",
    channel: "email",
    communication_type: "email",
    body_text: plain,
    body_plain: plain,
    body: html,
    subject: "Inspection",
    sender: "alice@test.com",
    recipients: "bob@test.com",
    sent_at: "2024-01-15T10:00:00Z",
    received_at: "2024-01-15T10:00:00Z",
    has_attachments: 0,
    thread_id: "thread-A",
    participants: null,
    thread_display_name: null,
    direction: "inbound",
    external_id: "ext-1",
    associated_message_type: null,
    associated_message_guid: null,
    hidden_from_export: 0,
    source: "gmail",
    cc: null,
    bcc: null,
    attachment_count: 0,
  } as unknown as Communication;
}

type ExportPath = "one PDF per email" | "one PDF per thread" | "combined PDF";
const PATHS: ExportPath[] = ["one PDF per email", "one PDF per thread", "combined PDF"];

/** Run one export and return the body element of its single email. */
async function exportedBody(exportPath: ExportPath, html: string | null, plain: string | null = null): Promise<Element> {
  htmlPages.length = 0;
  const rows = [emailRow(html, plain)];
  if (exportPath === "combined PDF") {
    await folderExportService.exportTransactionToCombinedPDF(
      transaction,
      rows,
      "/mock/output/Combined.pdf",
      { hiddenTextCount: 0, hiddenTexts: [], filesNotIncluded: [] }
    );
  } else {
    await folderExportService.exportTransactionToFolder(
      transaction,
      testExportPlan(rows, {
        contentType: "emails",
        attachmentType: "none",
        emailMode: exportPath === "one PDF per email" ? "individual" : "thread",
      }),
      { transactionId: transaction.id, outputPath: "/mock/output" }
    );
  }
  const selector = exportPath === "one PDF per email" ? ".email-body" : ".thread-msg-body";
  const bodies = htmlPages.flatMap((page) => Array.from(new JSDOM(page).window.document.querySelectorAll(selector)));
  expect(bodies).toHaveLength(1);
  return bodies[0];
}

/** Anything in the element that is not static content. */
function activeParts(root: Element): string[] {
  const found: string[] = [];
  for (const el of Array.from(root.querySelectorAll("*"))) {
    if (["script", "iframe", "meta", "object", "embed", "base", "link", "form", "svg"].includes(el.localName)) {
      found.push(`<${el.localName}>`);
    }
    for (const attr of Array.from(el.attributes)) {
      if (/^on/i.test(attr.name)) found.push(`${el.localName}[${attr.name}]`);
      if (/^\s*javascript:/i.test(attr.value)) found.push(`${el.localName}[${attr.name}=javascript:]`);
    }
  }
  return found;
}

const FORMATTED =
  '<div><b>Bold</b> <a href="https://example.com/doc">link</a>' +
  '<table border="1"><tbody><tr><td colspan="2" style="color: red">cell</td></tr></tbody></table>' +
  '<img src="https://example.com/a.png" alt="remote"><img src="cid:part1@example" alt="inline"></div>';

describe("email export HTML cleaning (BACKLOG-4314)", () => {
  // The print window waits 500 ms per page before printing; no need to here.
  beforeAll(() => {
    const realSetTimeout = global.setTimeout;
    jest
      .spyOn(global, "setTimeout")
      .mockImplementation(((fn: () => void) => realSetTimeout(fn, 0)) as unknown as typeof setTimeout);
  });
  afterAll(() => {
    jest.restoreAllMocks();
  });

  describe.each(PATHS)("%s", (exportPath) => {
    it("keeps only static content", async () => {
      const body = await exportedBody(
        exportPath,
        '<html><head><meta http-equiv="refresh" content="0;url=https://example.com"></head>' +
          '<body onload="run()"><p>Safe text</p><script>run()</script>' +
          '<img src="x" onerror="run()"><a href="javascript:run()">click</a>' +
          '<iframe src="https://example.com"></iframe>' +
          '<meta http-equiv="refresh" content="0;url=https://example.com"></body></html>'
      );

      expect(body.textContent).toContain("Safe text");
      expect(body.textContent).toContain("click");
      expect(activeParts(body)).toEqual([]);
      expect(body.innerHTML).not.toContain("run()");
    });

    it.each([
      ["a quote inside a tag name", '<p>Safe text</p><scr<blockquote type="cite">quoted</blockquote>ipt>run()</script>'],
      [
        "a quote that ends inside an attribute value",
        '<p>Safe text</p><blockquote class="gmail_quote">quoted<b title="</blockquote><img src=x onerror=run()>">b</b></blockquote>',
      ],
    ])("cleans after quotes are stripped: %s", async (_name, html) => {
      const body = await exportedBody(exportPath, html);

      expect(body.textContent).toContain("Safe text");
      expect(activeParts(body)).toEqual([]);
    });

    it("keeps plain background colors and leaves the markup around them intact", async () => {
      const body = await exportedBody(
        exportPath,
        '<p style="color: red; background: #fff">one</p>' +
          '<p style="background-color:red" title="><img src=x onerror=run()>">two</p>' +
          "<p>Background: the roof is new.</p><p>Price agreed; closing soon.</p>"
      );

      const paragraphs = Array.from(body.querySelectorAll("p"));
      expect(paragraphs.map((p) => p.textContent)).toEqual([
        "one",
        "two",
        "Background: the roof is new.",
        "Price agreed; closing soon.",
      ]);
      expect(paragraphs[0].getAttribute("style")).toBe("color: red; background: #fff");
      expect(paragraphs[1].getAttribute("style")).toBe("background-color: red");
      expect(paragraphs[1].getAttribute("title")).toBe("><img src=x onerror=run()>");
      expect(activeParts(body)).toEqual([]);
    });

    it.each<[string, string, string | null]>([
      ["url()", 'list-style-image: url(https://host.example/x)', "color: red"],
      ["url() in a kept property", 'list-style: url(https://host.example/x)', "color: red"],
      ["an escaped function name", 'list-style: u\\72l(https://host.example/x)', "color: red"],
      ["image-set()", 'list-style: image-set("https://host.example/x" 1x)', "color: red"],
      ["src()", 'list-style: src("https://host.example/x")', "color: red"],
      ["expression()", 'width: expression(host.example)', "color: red"],
      ["a semicolon inside quotes", `font-family: "a;list-style:url(https://host.example/x)"`, "color: red"],
      ["a semicolon inside parentheses", 'width: calc(1px;list-style:url(https://host.example/x))', "color: red"],
      ["an escaped quote", `font-family: "\\";list-style:url(https://host.example/x);x:"`, "color: red"],
      ["a comment", 'width/* host.example */: 1px', null],
      ["an unclosed parenthesis", 'width: calc(1px;list-style:url(https://host.example/x)', null],
      ["an at-rule", '@import "https://host.example/x"', "color: red"],
      ["a property outside the list", 'position: fixed; cursor: url(https://host.example/x)', "color: red"],
      ["url() in a background", "background: #003366 url(https://host.example/x) no-repeat", "color: red"],
      ["url() in a background color", "background-color: url(https://host.example/x)", "color: red"],
      ["a gradient in a background", "background: linear-gradient(red, blue)", "color: red"],
      ["image-set() in a background", 'background: image-set("https://host.example/x" 1x)', "color: red"],
      ["a background image", "background-image: url(https://host.example/x)", "color: red"],
      ["an escape in a plain value", "font-family: Ari\\61l", "color: red"],
      ["an at sign in a plain value", "font-family: @host", "color: red"],
    ])("drops a style declaration with %s", async (_name, style, kept) => {
      const body = await exportedBody(
        exportPath,
        `<p style='color: red; ${style}'>one</p><p style="color: blue">two</p>`
      );

      const [one, two] = Array.from(body.querySelectorAll("p"));
      expect(one.textContent).toBe("one");
      expect(one.getAttribute("style")).toBe(kept);
      expect(two.getAttribute("style")).toBe("color: blue");
    });

    it.each([
      ["//host.example/x.png"],
      ["\\\\host.example\\x.png"],
      ["/\\host.example/x.png"],
      ["&#9;/&#10;/host.example/x.png"],
      ["file:///host.example/x.png"],
      ["file://host.example/x.png"],
      ["host.example/x.png"],
      ["data:text/html,host.example"],
      ["ht tp://host.example/x.png"],
    ])("drops the address %s", async (address) => {
      const body = await exportedBody(
        exportPath,
        `<div>text<img alt="pic" src="${address}"><a href="${address}">click</a></div>`
      );

      expect(body.querySelector("img")?.hasAttribute("src")).toBe(false);
      expect(body.querySelector("a")?.hasAttribute("href")).toBe(false);
      expect(body.innerHTML).not.toContain("host.example");
      expect(body.textContent).toContain("click");
    });

    it("keeps http, https, mail, phone and embedded-image addresses", async () => {
      const links = ["http://example.com/", "https://example.com/", "mailto:a@example.com", "tel:5550100"];
      const images = ["http://example.com/a.png", "https://example.com/a.png", "data:image/png;base64,AAAA"];
      const body = await exportedBody(
        exportPath,
        `<div>${links.map((l) => `<a href="${l}">l</a>`).join("")}${images.map((i) => `<img src="${i}">`).join("")}</div>`
      );

      expect(Array.from(body.querySelectorAll("a")).map((a) => a.getAttribute("href"))).toEqual(links);
      expect(Array.from(body.querySelectorAll("img")).map((i) => i.getAttribute("src"))).toEqual(images);
    });

    it("keeps an address with spaces around it", async () => {
      const body = await exportedBody(exportPath, '<a href=" https://example.com/ ">l</a>');

      expect(body.querySelector("a")?.getAttribute("href")).toBe("https://example.com/");
    });

    it.each([
      ["style", '<style>@import "https://host.example/x";</style>'],
      ["link", '<link rel="stylesheet" href="https://host.example/x">'],
      ["base", '<base href="https://host.example/">'],
      ["meta", '<meta http-equiv="refresh" content="0;url=https://host.example/">'],
      ["object", '<object data="https://host.example/x"></object>'],
      ["embed", '<embed src="https://host.example/x">'],
      ["svg", '<svg><image href="https://host.example/x"/><use href="https://host.example/x#a"/></svg>'],
      ["video", '<video poster="https://host.example/x" src="https://host.example/x"></video>'],
      ["background attribute", '<table background="https://host.example/x"><tr><td background="https://host.example/x">c</td></tr></table>'],
      ["srcset", '<picture><source srcset="https://host.example/x"><img srcset="https://host.example/x 2x"></picture>'],
    ])("removes: %s", async (_name, html) => {
      const body = await exportedBody(exportPath, `<div>before</div>${html}<div>after</div>`);

      expect(body.textContent).toContain("before");
      expect(body.textContent).toContain("after");
      expect(body.innerHTML).not.toContain("host.example");
    });

    it("keeps the formatting properties real emails use", async () => {
      const style =
        "margin: 0px; padding: 4px 8px; font-family: 'Segoe UI', Arial; font-size: 11pt; color: rgb(1, 2, 3); " +
        "border: 1px solid #ccc; width: calc(100% - 10px); display: none; text-align: center; white-space: pre-wrap";
      const body = await exportedBody(exportPath, `<p style="${style}">one</p>`);

      expect(body.querySelector("p")?.getAttribute("style")).toBe(style);
    });

    it("keeps light text on a colored cell together with the color of the cell", async () => {
      const body = await exportedBody(
        exportPath,
        '<table><tbody><tr>' +
          '<td style="background-color:#003366;color:#ffffff">a</td>' +
          '<td style="background: #036 none repeat scroll 0 0; color: white">b</td>' +
          '<td style="background: rgb(0, 51, 102); color: white">c</td>' +
          '<td bgcolor="#003366"><font color="white" size="2" face="Arial, sans-serif">d</font></td>' +
          "</tr></tbody></table>"
      );

      const [a, b, c, d] = Array.from(body.querySelectorAll("td"));
      expect(a.getAttribute("style")).toBe("background-color: #003366; color: #ffffff");
      expect(b.getAttribute("style")).toBe("background: #036 none repeat scroll 0 0; color: white");
      expect(c.getAttribute("style")).toBe("background: rgb(0, 51, 102); color: white");
      expect(d.getAttribute("bgcolor")).toBe("#003366");
      expect(d.innerHTML).toBe('<font color="white" size="2" face="Arial, sans-serif">d</font>');
    });

    it("keeps a color attribute only when it is a plain color", async () => {
      const body = await exportedBody(
        exportPath,
        '<table bgcolor="url(https://host.example/x)"><tbody><tr><td bgcolor="//host.example/x">' +
          '<font color="//host.example/x">a</font></td></tr></tbody></table>'
      );

      expect(body.textContent).toContain("a");
      expect(body.innerHTML).not.toContain("host.example");
    });

    it("keeps struck-out and inserted text marked as such", async () => {
      const html =
        "Price <s>$500,000</s> <strike>$495,000</strike> <del>$492,000</del> <ins>$490,000</ins>";
      const body = await exportedBody(exportPath, `<p>${html}</p>`);

      expect(body.querySelector("p")?.innerHTML).toBe(html);
    });

    it("keeps ordinary formatting", async () => {
      const body = await exportedBody(exportPath, FORMATTED);

      expect(body.querySelector("b")?.textContent).toBe("Bold");
      expect(body.querySelector("a")?.getAttribute("href")).toBe("https://example.com/doc");
      expect(body.querySelector("td")?.getAttribute("colspan")).toBe("2");
      expect(body.querySelector("td")?.getAttribute("style")).toBe("color: red");
      expect(body.querySelector('img[alt="remote"]')?.getAttribute("src")).toBe("https://example.com/a.png");
      // The image element stays; a cid: source has no file to point at and is dropped.
      expect(body.querySelector('img[alt="inline"]')?.hasAttribute("src")).toBe(false);
    });

    it("keeps line breaks and literal characters of a plain-text email", async () => {
      const plain = "Hi Bob,\n\nBackground: 3 < 5 & rising\n  indented <script>run()</script>\nAlice";
      const body = await exportedBody(exportPath, null, plain);

      expect(body.classList.contains("email-body-text")).toBe(true);
      expect(body.textContent?.trim()).toBe(plain);
      expect(body.children).toHaveLength(0);
    });
  });

  it("keeps every message of a thread in the combined PDF when a body mentions </body>", async () => {
    htmlPages.length = 0;
    const first = emailRow('<p title="</body>">First message</p>', null);
    const second = {
      ...emailRow("<p>Second message</p>", null),
      id: "email-2",
      email_id: "email-2",
      sent_at: "2024-01-16T10:00:00Z",
    } as unknown as Communication;
    await folderExportService.exportTransactionToCombinedPDF(transaction, [first, second], "/mock/output/Combined.pdf", {
      hiddenTextCount: 0,
      hiddenTexts: [],
      filesNotIncluded: [],
    });

    const page = new JSDOM(htmlPages[0]).window.document;
    expect(Array.from(page.querySelectorAll(".thread-msg-body")).map((b) => b.textContent?.trim())).toEqual([
      "First message",
      "Second message",
    ]);
  });

  describe("prints markup in header fields and attachment names as text", () => {
    const markup = (field: string) => `<i>${field}</i>`;
    const email = {
      ...emailRow("<p>Body</p>", null),
      subject: markup("subject"),
      sender: markup("sender"),
      recipients: markup("recipients"),
      cc: markup("cc"),
    } as unknown as Communication;
    const attachments = [{ filename: markup("filename"), file_size_bytes: 1 }];
    const pages: Array<[string, () => string | Promise<string>, Record<string, string>]> = [
      [
        "one PDF per email",
        () => generateEmailHTML(email, attachments, true, sanitizeEmailBodyHtml),
        {
          subject: ".email-subject",
          sender: ".email-meta div:nth-child(1)",
          recipients: ".email-meta div:nth-child(2)",
          cc: ".email-meta div:nth-child(3)",
          filename: ".attachments li",
        },
      ],
      [
        "one PDF per thread",
        () => generateEmailThreadHTML([email], () => attachments, sanitizeEmailBodyHtml),
        {
          title: ".thread-header h1",
          subject: ".thread-msg-subject",
          sender: ".thread-msg-subject ~ .thread-msg-meta:nth-child(2)",
          recipients: ".thread-msg-subject ~ .thread-msg-meta:nth-child(3)",
          cc: ".thread-msg-subject ~ .thread-msg-meta:nth-child(4)",
          filename: ".thread-msg-attachments",
        },
      ],
    ];
    const cases = pages.flatMap(([page, render, fields]) =>
      Object.entries(fields).map(([field, selector]) => ({ page, render, field, selector }))
    );

    it.each(cases)("$page: $field", async ({ render, field, selector }) => {
      const element = new JSDOM(await render()).window.document.querySelector(selector);

      expect(element?.textContent).toContain(markup(field === "title" ? "subject" : field));
      expect(element?.querySelector("i")).toBeNull();
    });
  });

  it("gives the same body HTML on every path", async () => {
    const bodies: string[] = [];
    for (const exportPath of PATHS) bodies.push((await exportedBody(exportPath, FORMATTED)).innerHTML.trim());

    expect(bodies[0]).toContain("<b>Bold</b>");
    expect(new Set(bodies).size).toBe(1);
  });

  it.each<[ExportPath, number]>([
    ["one PDF per email", 2], // summary report + the email file
    ["one PDF per thread", 2],
    ["combined PDF", 1],
  ])("%s prints in a sandboxed window with scripts off", async (exportPath, windows) => {
    const windowMock = BrowserWindow as unknown as jest.Mock;
    windowMock.mockClear();
    await exportedBody(exportPath, "<p>Hello</p>");

    expect(windowMock).toHaveBeenCalledTimes(windows);
    for (const [options] of windowMock.mock.calls) {
      expect(options.webPreferences).toMatchObject({
        nodeIntegration: false,
        contextIsolation: true,
        sandbox: true,
        javascript: false,
      });
    }
  });
});
