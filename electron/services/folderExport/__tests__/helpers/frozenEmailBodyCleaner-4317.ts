/**
 * The email HTML cleaner as it was before BACKLOG-4317, FROZEN (code only), so a
 * test can compare the current cleaner with it. DO NOT EDIT.
 */

import { JSDOM } from "jsdom";
import createDOMPurify, { type WindowLike } from "dompurify";

const KEPT_STYLE_PROPERTIES =
  /^(color|background(-color)?|opacity|visibility|display|vertical-align|text-align|float|clear|direction|unicode-bidi|white-space|word-break|word-wrap|overflow-wrap|hyphens|line-height|letter-spacing|word-spacing|text-indent|text-transform|text-overflow|text-decoration(-(color|line|style|thickness))?|font(-(family|size|style|weight|variant|stretch))?|(min-|max-)?(width|height)|margin(-(top|right|bottom|left))?|padding(-(top|right|bottom|left))?|box-sizing|table-layout|border-collapse|border-spacing|caption-side|empty-cells|list-style(-(type|position))?|overflow(-(x|y))?|border(-(top|right|bottom|left))?(-(color|style|width))?|border-(top-|bottom-)?(left-|right-)?radius|page-break-(before|after|inside))$/;

const KEPT_STYLE_FUNCTIONS = new Set(["rgb", "rgba", "hsl", "hsla", "calc"]);

const COLOR_ATTRIBUTES = ["bgcolor", "color"];
const PLAIN_COLOR = /^#?[a-z0-9]+$/i;

const KEPT_ADDRESSES: Record<string, RegExp> = {
  src: /^(?:https?:|data:image\/)/i,
  href: /^(?:https?|mailto|tel):/i,
};

function splitDeclarations(style: string): string[] | null {
  const parts: string[] = [];
  let start = 0;
  let quote = "";
  let depth = 0;
  for (let i = 0; i < style.length; i++) {
    const ch = style[i];
    if (ch === "\\") {
      i++; // the escaped character never ends a string or a declaration
    } else if (quote) {
      if (ch === quote) quote = "";
      else if (ch === "\n" || ch === "\r" || ch === "\f") return null;
    } else if (ch === '"' || ch === "'") {
      quote = ch;
    } else if (ch === "(") {
      depth++;
    } else if (ch === ")") {
      if (--depth < 0) return null;
    } else if ("{}[]".includes(ch) || (ch === "/" && style[i + 1] === "*")) {
      return null;
    } else if (ch === ";" && depth === 0) {
      parts.push(style.slice(start, i));
      start = i + 1;
    }
  }
  if (quote || depth !== 0) return null;
  parts.push(style.slice(start));
  return parts;
}

export function frozenIsPlainValue(value: string): boolean {
  if (/[\\@]/.test(value)) return false;
  for (const call of value.matchAll(/([\w-]*)\s*\(/g)) {
    if (call[1] && !KEPT_STYLE_FUNCTIONS.has(call[1].toLowerCase())) return false;
  }
  return true;
}

function keptStyle(style: string): string {
  const kept: string[] = [];
  for (const declaration of splitDeclarations(style) ?? []) {
    const colon = declaration.indexOf(":");
    if (colon < 0) continue;
    const property = declaration.slice(0, colon).trim().toLowerCase();
    const value = declaration.slice(colon + 1).trim();
    if (value && KEPT_STYLE_PROPERTIES.test(property) && frozenIsPlainValue(value)) {
      kept.push(`${property}: ${value}`);
    }
  }
  return kept.join("; ");
}

const domPurifyWindow = new JSDOM("").window;
const emailDOMPurify = createDOMPurify(domPurifyWindow as unknown as WindowLike);

emailDOMPurify.addHook("afterSanitizeAttributes", (node) => {
  const style = node.getAttribute("style");
  if (style !== null) {
    const kept = keptStyle(style);
    if (kept) node.setAttribute("style", kept);
    else node.removeAttribute("style");
  }
  for (const name of COLOR_ATTRIBUTES) {
    const color = node.getAttribute(name);
    if (color !== null && !PLAIN_COLOR.test(color.trim())) node.removeAttribute(name);
  }
  for (const [name, keptAddress] of Object.entries(KEPT_ADDRESSES)) {
    const address = node.getAttribute(name);
    if (address !== null && !keptAddress.test(address)) {
      node.removeAttribute(name);
    }
  }
});

export function frozenSanitizeEmailBodyHtml(html: string | null | undefined): string {
  if (!html) return "";
  return emailDOMPurify.sanitize(html, {
    ALLOWED_TAGS: [
      "a", "b", "blockquote", "br", "caption", "cite", "code",
      "col", "colgroup", "dd", "div", "dl", "dt", "em", "h1",
      "h2", "h3", "h4", "h5", "h6", "hr", "i", "img", "li",
      "ol", "p", "pre", "small", "span", "strong", "sub", "sup",
      "table", "tbody", "td", "tfoot", "th", "thead", "tr", "u", "ul",
      "s", "strike", "del", "ins", "font", "center", "big",
    ],
    ALLOWED_ATTR: [
      "href", "src", "alt", "title", "width", "height", "style",
      "class", "colspan", "rowspan", "align", "valign", "border",
      "cellpadding", "cellspacing", "dir", "lang",
      "bgcolor", "color", "face", "size",
    ],
    ALLOWED_URI_REGEXP: /^(?:(?:https?|mailto|tel):|[^a-z]|[a-z+.-]+(?:[^a-z+.\-:]|$))/i,
    FORBID_TAGS: ["script", "style", "iframe", "object", "embed", "form", "input", "button", "textarea", "meta", "link", "base"],
    WHOLE_DOCUMENT: false,
  });
}
