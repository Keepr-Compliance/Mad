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

    it("drops background colors and leaves the markup around them intact", async () => {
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
      expect(paragraphs[0].getAttribute("style")).toBe("color: red;");
      expect(paragraphs[1].hasAttribute("style")).toBe(false);
      expect(paragraphs[1].getAttribute("title")).toBe("><img src=x onerror=run()>");
      expect(activeParts(body)).toEqual([]);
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

  it("gives the same body HTML on every path", async () => {
    const bodies: string[] = [];
    for (const exportPath of PATHS) bodies.push((await exportedBody(exportPath, FORMATTED)).innerHTML.trim());

    expect(bodies[0]).toContain("<b>Bold</b>");
    expect(new Set(bodies).size).toBe(1);
  });

  it.each(["one PDF per email", "one PDF per thread"] as const)("%s prints in a sandboxed window with scripts off", async (exportPath) => {
    const windowMock = BrowserWindow as unknown as jest.Mock;
    windowMock.mockClear();
    await exportedBody(exportPath, "<p>Hello</p>");

    // Summary report + the email file.
    expect(windowMock).toHaveBeenCalledTimes(2);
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
