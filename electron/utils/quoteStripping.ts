/**
 * Quote stripping for email bodies — BACKLOG-4257 (moved from
 * electron/services/folderExport/emailExportHelpers.ts, which re-exports both).
 *
 * Pure: no imports, no I/O, no logging. Lives here so modules that must not
 * reach the database or the logger (electron/services/detectSignals/) can use it;
 * emailExportHelpers.ts imports exportUtils, which imports dbConnection and
 * logService.
 */

/**
 * How the HTML scans work (BACKLOG-4260). Each scan reads the body forward once,
 * so its time grows in proportion to the length of the body. No length limit is
 * applied and nothing is cut except the quoted part.
 *
 * A quote is recognized by its opening tag. In every scan:
 *   - an opener is a prefix: "<p" also opens "<pre";
 *   - the first opener since the last ">" is where the removed part starts;
 *   - an attribute value ends at the next quote of either kind, and may contain ">".
 * quoteStripping.equivalence-4260.test.ts holds these rules in place.
 */

/** A quote style recognized by one attribute of its opening tag. */
interface QuoteTag {
  /** Finds the opener, ">" and the attribute up to its opening quote. */
  tokens: RegExp;
  isQuote: (attributeValue: string) => boolean;
}

/** True when `second` occurs after the first occurrence of `first`. */
function inOrder(value: string, first: RegExp, second: RegExp): boolean {
  const match = value.match(first);
  return match?.index !== undefined && second.test(value.slice(match.index + match[0].length));
}

const INLINE_BLOCK = /display:\s*inline-block/i;
const BORDER_NONE = /border:\s*none/i;
const BORDER_TOP = /border-top/i;

/** Everything from one of these tags to the end of the body is the quote. In order. */
const TRAILING_QUOTES: QuoteTag[] = [
  // --- Outlook / Microsoft Graph patterns ---
  // Outlook mobile separator line + <hr> + divRplyFwdMsg (entire quoted block)
  { tokens: /<div|>|id=["']/gi, isQuote: (v) => /^ms-outlook-mobile-body-separator-line$/i.test(v) },
  // Outlook reply divider: <hr tabindex="-1" ...> followed by <div id="divRplyFwdMsg">
  { tokens: /<hr|>|tabindex=["']/gi, isQuote: (v) => v === "-1" },
  // Outlook reply divider: <div id="divRplyFwdMsg"> or <div id="x_divRplyFwdMsg">
  { tokens: /<div|>|id=["']/gi, isQuote: (v) => /^(?:x_)?divRplyFwdMsg$/i.test(v) },
  // Outlook separator: <hr> with display:inline-block (Outlook-specific pattern)
  { tokens: /<hr|>|style=["']/gi, isQuote: (v) => inOrder(v, INLINE_BLOCK, BORDER_TOP) },
  { tokens: /<hr|>|style=["']/gi, isQuote: (v) => inOrder(v, BORDER_TOP, INLINE_BLOCK) },
  // Outlook "From:" block: uses border:none + border-top (Outlook's specific separator pattern)
  { tokens: /<div|>|style=["']/gi, isQuote: (v) => inOrder(v, BORDER_NONE, BORDER_TOP) },

  // --- Proton Mail patterns ---
  // Proton Mail wraps quotes in <div class="protonmail_quote">...<blockquote class="protonmail_quote">
  { tokens: /<div|>|class=["']/gi, isQuote: (v) => /protonmail_quote/i.test(v) },

  // --- Gmail patterns ---
  // Gmail quoted blocks: <div class="gmail_quote">...</div> (to the end -- quote is always last)
  { tokens: /<div|>|class=["']/gi, isQuote: (v) => /gmail_quote/i.test(v) },
];

/** Each of these blocks is removed up to its first closing tag. In order. */
const QUOTE_BLOCKS: QuoteTag[] = [
  // Gmail blockquotes: <blockquote class="gmail_quote">
  { tokens: /<blockquote|>|class=["']/gi, isQuote: (v) => /gmail_quote/i.test(v) },
  // Generic <blockquote> with type="cite" (used by many clients for quoted replies)
  { tokens: /<blockquote|>|type=["']/gi, isQuote: (v) => /^cite$/i.test(v) },
];
const BLOCKQUOTE_CLOSE = "</blockquote>";

/**
 * Index of the first match at or after a position, or Infinity. Positions must
 * not decrease between calls; the last answer is kept, so all calls together
 * read the text once.
 */
function forwardFinder(text: string, pattern: RegExp): (from: number) => number {
  const re = new RegExp(pattern.source, "gi");
  let found = -1;
  return (from) => {
    if (found < from) {
      re.lastIndex = from;
      found = re.exec(text)?.index ?? Infinity;
    }
    return found;
  };
}

/** Remove everything from the first matching tag to the end. */
function cutTrailingQuote(html: string, { tokens, isQuote }: QuoteTag): string {
  const nextQuoteMark = forwardFinder(html, /["']/);
  const lastTagEnd = html.lastIndexOf(">");
  let open = -1;
  for (const token of html.matchAll(tokens)) {
    if (token[0] === ">") {
      open = -1;
    } else if (token[0][0] === "<") {
      if (open < 0) open = token.index;
    } else if (open >= 0) {
      const valueStart = token.index + token[0].length;
      const valueEnd = nextQuoteMark(valueStart);
      if (valueEnd > lastTagEnd) return html; // the tag never ends, nor does any later one
      if (isQuote(html.slice(valueStart, valueEnd))) return html.slice(0, open);
    }
  }
  return html;
}

/** Remove every matching blockquote, each up to the first closing tag after it. */
function removeQuoteBlocks(html: string, { tokens, isQuote }: QuoteTag): string {
  const nextQuoteMark = forwardFinder(html, /["']/);
  const nextTagEnd = forwardFinder(html, />/);
  const nextClose = forwardFinder(html, /<\/blockquote>/);
  const re = new RegExp(tokens.source, tokens.flags);
  const kept: string[] = [];
  let keptFrom = 0;
  let open = -1;
  let blockEnd = -1;
  for (let token = re.exec(html); token; token = re.exec(html)) {
    if (token[0] === ">") {
      if (blockEnd >= 0) {
        kept.push(html.slice(keptFrom, open));
        keptFrom = blockEnd;
        re.lastIndex = blockEnd;
      }
      open = -1;
      blockEnd = -1;
    } else if (token[0][0] === "<") {
      if (open < 0) open = token.index;
    } else if (open >= 0) {
      const valueStart = token.index + token[0].length;
      const valueEnd = nextQuoteMark(valueStart);
      if (valueEnd !== Infinity && isQuote(html.slice(valueStart, valueEnd))) {
        // With several matching attributes in one tag, the last one counts.
        const close = nextClose(nextTagEnd(valueEnd + 1) + 1);
        if (close !== Infinity) blockEnd = close + BLOCKQUOTE_CLOSE.length;
      }
    }
  }
  kept.push(html.slice(keptFrom));
  return kept.join("");
}

/** Where a text that starts at `from` ends, or -1 when it does not match there. */
type TextMatcher = (from: number) => number;

/** "-----Original Message-----" and everything after it. */
function originalMessageMatcher(html: string): TextMatcher {
  const divider = /-{3,}\s*Original Message\s*-{3,}/iy;
  return (from) => {
    divider.lastIndex = from;
    return divider.test(html) ? html.length : -1;
  };
}

/**
 * "On", one whitespace character, 10 to 80 characters on one line, whitespace,
 * "wrote:", optional whitespace, closing tag. When several "wrote:" fit, the last
 * one counts. The endings are listed once, so whitespace is read once. Positions
 * must not decrease between calls.
 */
function attributionMatcher(html: string, closeTag: "</div>" | "</p>"): TextMatcher {
  const endings: { spaceStart: number; wrote: number; end: number }[] = [];
  for (const m of html.matchAll(new RegExp(`\\swrote:\\s*${closeTag}`, "gi"))) {
    let spaceStart = m.index;
    while (spaceStart > 0 && /\s/.test(html[spaceStart - 1])) spaceStart--;
    endings.push({ spaceStart, wrote: m.index + 1, end: m.index + m[0].length });
  }
  const opening = /On\s(.{10,80})/iy;
  let first = 0;
  return (from) => {
    if (first >= endings.length) return -1;
    opening.lastIndex = from;
    const match = opening.exec(html);
    if (!match) return -1;
    const start = from + 3;
    const longest = start + match[1].length;
    while (first < endings.length && endings[first].wrote <= start + 10) first++;
    let end = -1;
    for (let i = first; i < endings.length && endings[i].spaceStart <= longest; i++) {
      end = endings[i].end;
    }
    return end;
  };
}

/**
 * Remove every stretch that starts at a tag and whose text, right after the
 * tag's ">", is matched by `textEnd`.
 */
function removeTagsWithText(html: string, tokens: RegExp, textEnd: TextMatcher): string {
  const re = new RegExp(tokens.source, tokens.flags);
  const kept: string[] = [];
  let keptFrom = 0;
  let open = -1;
  for (let token = re.exec(html); token; token = re.exec(html)) {
    if (token[0] !== ">") {
      if (open < 0) open = token.index;
      continue;
    }
    if (open >= 0) {
      const end = textEnd(token.index + 1);
      if (end >= 0) {
        kept.push(html.slice(keptFrom, open));
        keptFrom = end;
        re.lastIndex = end;
      }
    }
    open = -1;
  }
  kept.push(html.slice(keptFrom));
  return kept.join("");
}

/**
 * Strip quoted content from HTML email bodies.
 * Handles Outlook (Graph API), Gmail, Proton Mail, and generic email reply patterns.
 */
export function stripHtmlQuotedContent(html: string): string {
  let result = html;

  for (const quote of TRAILING_QUOTES) result = cutTrailingQuote(result, quote);
  for (const quote of QUOTE_BLOCKS) result = removeQuoteBlocks(result, quote);

  // "-----Original Message-----" text (Outlook plain-style within HTML)
  result = removeTagsWithText(result, /<div|>/gi, originalMessageMatcher(result));
  // Tried once per run of dashes, from the start of the run.
  const divider = result.search(/(?<!-)-{3,}\s*Original Message\s*-{3,}/i);
  if (divider >= 0) result = result.slice(0, divider);
  // "On [date] ... wrote:" lines (Gmail/Apple Mail reply headers)
  result = removeTagsWithText(result, /<div|>/gi, attributionMatcher(result, "</div>"));
  result = removeTagsWithText(result, /<p|>/gi, attributionMatcher(result, "</p>"));

  return result.trim();
}

/**
 * Strip quoted content from plain text email bodies.
 * Removes lines starting with ">", "On ... wrote:" headers, and "Original Message" dividers.
 */
export function stripPlainTextQuotedContent(text: string): string {
  const lines = text.split("\n");
  const result: string[] = [];
  for (const line of lines) {
    // Stop at "On ... wrote:" line
    if (/^On\s.{10,80}\s+wrote:\s*$/i.test(line.trim())) break;
    // Stop at "-----Original Message-----"
    if (/^-{3,}\s*Original Message\s*-{3,}/i.test(line.trim())) break;
    // Skip quoted lines (starting with >)
    if (/^\s*>/.test(line)) continue;
    result.push(line);
  }
  return result.join("\n").trim();
}
