/**
 * @jest-environment node
 */

/**
 * BACKLOG-4317: an email whose HTML cannot be cleaned is exported as its plain text
 * under one short line, in every email export, and the other emails are complete.
 */

const files: { path: string; content: unknown }[] = [];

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
  writeFile: jest.fn(async (path: string, content: unknown) => {
    files.push({ path, content });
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

import { JSDOM } from "jsdom";
import type { Communication } from "../../types/models";
import type { TransactionWithDetails } from "../transactionService/types";
import folderExportService from "../folderExportService";
import { generateEmailHTML, generateEmailThreadHTML } from "../folderExport/emailExportHelpers";
import { sanitizeEmailBodyHtml } from "../folderExport/emailBodyCleaner";
import * as cleaner from "../folderExport/emailBodyCleaner";
import * as turns from "../folderExport/nextTurn";
import { testExportPlan } from "./helpers/exportPlanFixture";

const LINE = "This email's formatting could not be shown.";

const transaction = {
  id: "txn-4317",
  user_id: "user-123",
  property_address: "456 Email Ave",
  transaction_type: "purchase",
  created_at: "2024-01-01T00:00:00Z",
} as unknown as TransactionWithDetails;

/** One email row, as in folderExportEmailCleaning-4314.test.ts. */
function emailRow(n: number, html: string | null, plain: string | null): Communication {
  return {
    id: `email-${n}`,
    communication_id: `comm-${n}`,
    user_id: "user-123",
    transaction_id: "txn-4317",
    message_id: null,
    email_id: `email-${n}`,
    link_source: "auto",
    created_at: `2024-01-0${n}T10:00:00Z`,
    channel: "email",
    communication_type: "email",
    body_text: plain,
    body_plain: plain,
    body: html,
    subject: `Subject ${n}`,
    sender: "alice@example.com",
    recipients: "bob@example.com",
    sent_at: `2024-01-0${n}T10:00:00Z`,
    received_at: `2024-01-0${n}T10:00:00Z`,
    has_attachments: 0,
    thread_id: `thread-${n}`,
    hidden_from_export: 0,
    source: "gmail",
    cc: null,
    bcc: null,
    attachment_count: 0,
  } as unknown as Communication;
}

type Mode = "one PDF per email" | "one PDF per thread" | "combined PDF";
const MODES: Mode[] = ["one PDF per email", "one PDF per thread", "combined PDF"];

/** Run one export; returns the PDFs written and the printed body of every email. */
async function exportEmails(mode: Mode, rows: Communication[]): Promise<{ pdfs: string[]; bodies: Element[] }> {
  files.length = 0;
  if (mode === "combined PDF") {
    await folderExportService.exportTransactionToCombinedPDF(transaction, rows, "/mock/output/Combined.pdf", {
      hiddenTextCount: 0,
      hiddenTexts: [],
      filesNotIncluded: [],
    });
  } else {
    await folderExportService.exportTransactionToFolder(
      transaction,
      testExportPlan(rows, {
        contentType: "emails",
        attachmentType: "none",
        emailMode: mode === "one PDF per email" ? "individual" : "thread",
      }),
      { transactionId: transaction.id, outputPath: "/mock/output" },
    );
  }
  const selector = mode === "one PDF per email" ? ".email-body" : ".thread-msg-body";
  const pages = files.filter(({ content }) => typeof content === "string" && content.includes("<!DOCTYPE html>"));
  return {
    pdfs: files.map(({ path }) => path).filter((path) => path.endsWith(".pdf")),
    bodies: pages.flatMap(({ content }) => Array.from(new JSDOM(content as string).window.document.querySelectorAll(selector))),
  };
}

const nested = (depth: number): string =>
  "<div>".repeat(depth) + "<b>Deep</b> text<script>run()</script>" + "</div>".repeat(depth);

beforeAll(() => {
  // The print window waits 500 ms per page before printing; no need to here.
  const realSetTimeout = global.setTimeout;
  jest
    .spyOn(global, "setTimeout")
    .mockImplementation(((fn: () => void) => realSetTimeout(fn, 0)) as unknown as typeof setTimeout);
});
afterAll(() => {
  jest.restoreAllMocks();
});

describe.each(MODES)("%s", (mode) => {
  it.each([3_001, 10_000, 100_000])(
    "shows the plain text of an email nested %d deep, quickly, and every other email in full",
    async (depth) => {
      const started = performance.now();
      const { pdfs, bodies } = await exportEmails(mode, [
        emailRow(1, "<p>First <b>email</b></p>", "First email"),
        emailRow(2, nested(depth), "Line one <b>\nLine two & more\n> Earlier message"),
        emailRow(3, "<p>Third <b>email</b></p>", "Third email"),
      ]);
      expect(performance.now() - started).toBeLessThan(3_000);

      // A folder has the summary and one PDF per email or thread.
      expect(pdfs).toHaveLength(mode === "combined PDF" ? 1 : 4);
      expect(bodies).toHaveLength(3);
      expect(bodies[0].innerHTML).toContain("<p>First <b>email</b></p>");
      expect(bodies[2].innerHTML).toContain("<p>Third <b>email</b></p>");

      const [note, text, ...rest] = Array.from(bodies[1].children);
      expect(note.textContent).toBe(LINE);
      expect(text.className).toBe("email-body-text");
      expect(text.textContent).toBe("Line one <b>\nLine two & more");
      expect(text.children).toHaveLength(0);
      expect(rest).toEqual([]);
    },
    30_000,
  );

  it("shows the line alone when the email has no plain text", async () => {
    const { bodies } = await exportEmails(mode, [
      emailRow(1, nested(3_001), null),
      emailRow(2, "<!-- <p> --><svg><text>Text two</text></svg>", null),
    ]);
    expect(bodies.map((body) => body.textContent?.trim())).toEqual([LINE, LINE]);
  });

  it("shows the plain text when nothing is left of the HTML", async () => {
    const { bodies } = await exportEmails(mode, [
      emailRow(1, "<html><frameset><frame src='https://example.com'></frameset></html>", "Text one"),
      emailRow(2, "<style>p{}</style><meta name=a>", "Text two"),
      emailRow(3, "<!-- <p> --><svg><text>Text three</text></svg>", "Text three"),
      emailRow(4, "<div><svg><text>Text four</text></svg></div>", "Text four"),
      emailRow(5, "<div><p>&nbsp;</p></div>", "Text five"),
    ]);
    expect(bodies.map((body) => body.textContent?.replace(/\s+/g, " ").trim())).toEqual([
      `${LINE}Text one`,
      `${LINE}Text two`,
      `${LINE}Text three`,
      `${LINE}Text four`,
      `${LINE}Text five`,
    ]);
  });

  it("does not show the line on ordinary emails", async () => {
    const { bodies } = await exportEmails(mode, [
      emailRow(1, "<p>First</p>", "First"),
      emailRow(2, null, "Second"),
      emailRow(3, '<img src="https://example.com/a.png">', ""),
      emailRow(4, "<html><head></head><body></body></html>", null),
      emailRow(5, "<html><head><title>Title</title><style>p{}</style></head><body></body></html>", ""),
    ]);
    expect(bodies).toHaveLength(5);
    for (const body of bodies) expect(body.textContent).not.toContain(LINE);
  });
});

describe("waits for the next turn once after each HTML email", () => {
  const COUNT = 300;
  /** 300 HTML emails and 5 plain ones, in threads of 10 where a thread is exported at once. */
  const rows = [
    ...Array.from({ length: COUNT }, (_, i) => ({
      ...emailRow(1, `<p>Email ${i}</p>`, `Email ${i}`),
      id: `html-${i}`,
      email_id: `html-${i}`,
      subject: `Subject ${Math.floor(i / 10)}`,
      thread_id: `thread-${Math.floor(i / 10)}`,
    })),
    ...Array.from({ length: 5 }, (_, i) => ({ ...emailRow(2, null, `Plain ${i}`), id: `plain-${i}`, email_id: `plain-${i}` })),
  ] as unknown as Communication[];

  it.each(MODES)("%s", async (mode) => {
    const waits = jest.spyOn(turns, "nextTurn");
    const cleanedPerTurn: number[] = [];
    let cleaned = 0;
    waits.mockImplementation(async () => {
      cleanedPerTurn.push(cleaned);
      cleaned = 0;
      await new Promise((resolve) => setImmediate(resolve));
    });
    const clean = jest.spyOn(cleaner, "sanitizeEmailBodyHtml").mockImplementation((html) => {
      cleaned++;
      return html ?? "";
    });
    try {
      const { bodies } = await exportEmails(mode, rows);
      expect(bodies).toHaveLength(COUNT + 5);
      expect(clean).toHaveBeenCalledTimes(COUNT);
      expect(cleanedPerTurn).toEqual(Array.from({ length: COUNT }, () => 1));
    } finally {
      waits.mockRestore();
      clean.mockRestore();
    }
  }, 60_000);

  it("lets waiting work run", async () => {
    let ran = false;
    setImmediate(() => {
      ran = true;
    });
    await turns.nextTurn();
    expect(ran).toBe(true);
  });
});

describe("an email that is only a quote", () => {
  it("stays empty, without the line", async () => {
    const html =
      "<html><head><title>Title</title><style>p{}</style></head><body>" +
      '<div id="divRplyFwdMsg">From: Alex</div><div>Earlier message</div></body></html>';
    const email = emailRow(1, html, "From: Alex\nEarlier message");
    for (const page of [
      generateEmailHTML(email, [], true, sanitizeEmailBodyHtml),
      await generateEmailThreadHTML([email], () => [], sanitizeEmailBodyHtml),
    ]) {
      expect(page).not.toContain(LINE);
      expect(page).not.toContain("Earlier message");
    }
  });
});

describe("any error of the cleaner", () => {
  const email = emailRow(1, "<p>Formatted</p>", "Plain text\n> Earlier message");
  const failing = (): string => {
    throw new RangeError("Maximum call stack size exceeded");
  };

  it.each<[string, (html: string) => string]>([
    ["an error", failing],
    ["an empty result", () => ""],
    ["a blank result", () => " \n"],
    ["a result without text or picture", () => '<div title="a>b"><p>&nbsp;</p><br></div>'],
  ])("shows the plain text after %s", async (_name, clean) => {
    const single = generateEmailHTML(email, [], true, clean);
    const thread = await generateEmailThreadHTML([email], () => [], clean);
    for (const page of [single, thread]) {
      expect(page).toContain(LINE);
      expect(page).toContain('<div class="email-body-text">Plain text</div>');
      expect(page).not.toContain("Formatted");
      expect(page).not.toContain("Earlier message");
      expect(page).toContain("Subject 1");
    }
  });

  it("keeps the other messages of the same thread", async () => {
    const page = await generateEmailThreadHTML(
      [email, emailRow(2, "<p>Second <b>message</b></p>", "Second message")],
      () => [],
      (html) => (html.includes("Formatted") ? failing() : sanitizeEmailBodyHtml(html)),
    );
    expect(page.split(LINE)).toHaveLength(2);
    expect(page).toContain("<p>Second <b>message</b></p>");
  });
});
