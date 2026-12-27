/**
 * Decides whether an email's HTML is small enough to clean (BACKLOG-4317).
 *
 * The HTML is read first with parse5, the parser the DOM library itself uses, into
 * plain objects. So what is measured is the tree that will be built: open
 * formatting tags repeated in later paragraphs, SVG content and ignored closing
 * tags included. Reading stops as soon as a limit is passed.
 */

import { defaultTreeAdapter, Parser, type DefaultTreeAdapterMap, type Token } from "parse5";

/** Deepest nesting of elements inside the body. */
export const MAX_NESTING = 3_000;
/** Attributes on one tag. */
const MAX_ATTRIBUTES = 200;
/** Characters in one style attribute. */
const MAX_STYLE_LENGTH = 50_000;
/** Total work, in steps. The costs below were fitted to measured cleaning times (BACKLOG-4317). */
export const MAX_WORK = 20_000_000;

const ELEMENT_COST = 35; // plus the cost of each level above it
/** The cost of one level for the tags where it is not one. */
const LEVEL_COST = new Map([
  ...["table", "thead", "tbody", "tfoot", "tr", "td", "th"].map((name): [string, number] => [name, 2]),
  ["nobr", 6],
]);
const ATTRIBUTE_COST = 15;
const styleCost = (length: number): number => 2 * length + (length * length) / 2_000;
const VALUE_CHARACTER_COST = 0.1;
const TEXT_CHARACTER_COST = 0.5;
/** Taking a node out of its parent, for each node in that parent. */
const REMOVAL_COST = 0.15;
const OPTION_REMOVAL_COST = 0.45;
/** Moving a node out of a removed element around it, plus its depth at the rate below. */
const MOVE_COST = 15;
const MOVE_LEVEL_COST = 0.15;
/** Moving the children of one removed element, for each pair of them. */
const SIBLING_MOVE_COST = 0.4;
/** Putting a node before others, for each node in that parent. */
const INSERTION_COST = 0.3;
const TAG_COST = 1;
/** Looking for the element a closing tag belongs to, for each open element. */
const OPEN_ELEMENT_COST = 0.25;

/** Characters read between two looks at the attributes of an unfinished tag. */
const CHUNK = 16_384;

export class EmailHtmlTooLargeError extends Error {}
const refuse = (what: string): never => {
  throw new EmailHtmlTooLargeError(`The HTML of the email is too large to clean: ${what}`);
};

type Attribute = { name: string; value: string };

const elementCost = (name: string, depth: number): number =>
  ELEMENT_COST + depth * (LEVEL_COST.get(name) ?? 1);

function attributesCost(attributes: ArrayLike<Attribute>): number {
  if (attributes.length > MAX_ATTRIBUTES) refuse("attributes");
  let cost = 0;
  for (let i = 0; i < attributes.length; i++) {
    const { name, value } = attributes[i];
    const isStyle = name.toLowerCase() === "style";
    if (isStyle && value.length > MAX_STYLE_LENGTH) refuse("style");
    cost += ATTRIBUTE_COST + (isStyle ? styleCost(value.length) : value.length * VALUE_CHARACTER_COST);
  }
  return cost;
}

/** The part of a node that parse5's plain objects and DOM nodes have in common. */
export interface TreeNode {
  nodeName: string;
  childNodes?: ArrayLike<TreeNode>;
  /** The content of a template element. */
  content?: TreeNode;
  attrs?: Attribute[];
  attributes?: ArrayLike<Attribute>;
  value?: string;
  data?: string;
}

/**
 * Measure a parsed tree; throws EmailHtmlTooLargeError above a limit. `kept` has
 * the lower-case names of the elements the cleaner keeps: everything else is taken
 * out of the nearest kept element around it. `rootDepth` is the depth of the root,
 * where the body is 0.
 */
export function checkParsedTree(root: TreeNode, kept: ReadonlySet<string>, rootDepth = 0): void {
  let work = 0;
  const parents: { children: number; removal: number }[] = [{ children: 0, removal: 0 }];
  /** `moves`: how many of the elements around the node are removed. */
  const stack: { node: TreeNode; depth: number; parent: number; moves: number }[] = [
    { node: root, depth: rootDepth, parent: 0, moves: 0 },
  ];
  for (let item = stack.pop(); item; item = stack.pop()) {
    const { node, depth } = item;
    const name = node.nodeName.toLowerCase();
    const parent = parents[item.parent];
    parent.children++;
    work += elementCost(name, depth) + item.moves * (MOVE_COST + depth * MOVE_LEVEL_COST);
    if (name === "#text") {
      work += (node.value ?? node.data ?? "").length * TEXT_CHARACTER_COST;
    } else if (!name.startsWith("#")) {
      if (depth > MAX_NESTING) refuse("nesting");
      work += attributesCost(node.attrs ?? node.attributes ?? []);
    }

    let place = item.parent;
    const isKept = kept.has(name) || name === "html" || name === "head";
    const moves = item.moves + (isKept ? 0 : 1);
    const children = node.childNodes ?? [];
    if (!isKept) work += children.length * children.length * SIBLING_MOVE_COST;
    if (isKept) place = parents.push({ children: 0, removal: 0 }) - 1;
    else if (name !== "#text") parent.removal += name === "option" ? OPTION_REMOVAL_COST : REMOVAL_COST;
    if (work > MAX_WORK) refuse("elements");

    if (node.content?.childNodes) stack.push({ node: node.content, depth: depth + 1, parent: place, moves });
    for (let i = children.length - 1; i >= 0; i--) stack.push({ node: children[i], depth: depth + 1, parent: place, moves });
  }
  for (const { children, removal } of parents) work += children * removal;
  if (work > MAX_WORK) refuse("removed elements");
}

/** parse5's parser, counting the work as it goes. */
class MeasuringParser extends Parser<DefaultTreeAdapterMap> {
  private work = 0;

  spend(cost: number): void {
    this.work += cost;
    if (this.work > MAX_WORK) refuse("elements");
  }
  override onStartTag(token: Token.TagToken): void {
    this.spend(TAG_COST + attributesCost(token.attrs));
    super.onStartTag(token);
  }
  override onEndTag(token: Token.TagToken): void {
    const open = this.openElements.stackTop;
    this.spend(TAG_COST + attributesCost(token.attrs));
    super.onEndTag(token);
    // Not the innermost element: the parser looked further up.
    if (this.openElements.stackTop !== open - 1) this.spend(open * OPEN_ELEMENT_COST);
  }
  /** Attributes read so far on the tag being read. */
  attributesInProgress(): number {
    const { currentToken } = this.tokenizer as unknown as { currentToken: { attrs?: unknown[] } | null };
    return currentToken?.attrs?.length ?? 0;
  }
}

/** The document the DOM library will build, as plain objects. Throws EmailHtmlTooLargeError above a limit. */
export function readDocument(html: string, chunk = CHUNK): TreeNode {
  const parser: MeasuringParser = new MeasuringParser({
    // As in the DOM library's DOMParser: the content of noscript is elements.
    scriptingEnabled: false,
    treeAdapter: {
      ...defaultTreeAdapter,
      createElement(tagName, namespace, attributes) {
        // The elements open around the new one, without html.
        const depth = Math.max(parser.openElements.stackTop, 0);
        if (depth > MAX_NESTING) refuse("nesting");
        parser.spend(elementCost(tagName, depth));
        return defaultTreeAdapter.createElement(tagName, namespace, attributes);
      },
      // A later body or html tag gives its attributes to the first one.
      adoptAttributes(recipient, attributes) {
        parser.spend(recipient.attrs.length);
        defaultTreeAdapter.adoptAttributes(recipient, attributes);
        if (recipient.attrs.length > MAX_ATTRIBUTES) refuse("attributes");
      },
      appendChild(parent, node) {
        if (parent.nodeName === "#document") parser.spend(parent.childNodes.length * INSERTION_COST);
        defaultTreeAdapter.appendChild(parent, node);
      },
      insertBefore(parent, node, next) {
        parser.spend(parent.childNodes.length * INSERTION_COST);
        defaultTreeAdapter.insertBefore(parent, node, next);
      },
      insertTextBefore(parent, text, next) {
        parser.spend(parent.childNodes.length * INSERTION_COST);
        defaultTreeAdapter.insertTextBefore(parent, text, next);
      },
    },
  });
  for (let at = 0; at < html.length; at += chunk) {
    parser.tokenizer.write(html.slice(at, at + chunk), at + chunk >= html.length);
    if (parser.attributesInProgress() > MAX_ATTRIBUTES) refuse("attributes");
  }
  return parser.document as TreeNode;
}

/** Throws EmailHtmlTooLargeError when the HTML is above a limit. */
export function checkEmailHtml(html: string, kept: ReadonlySet<string>): void {
  const page = Array.from(readDocument(html).childNodes ?? []).find((node) => node.nodeName === "html");
  if (page) checkParsedTree(page, kept, -1);
}

const NOT_SHOWN = new Set(["head", "script", "style", "template", "title"]);

/** True when the page has text that a reader would see. */
export function hasVisibleText(html: string): boolean {
  const stack: TreeNode[] = [readDocument(html)];
  for (let node = stack.pop(); node; node = stack.pop()) {
    if (node.nodeName === "#text" && node.value?.trim()) return true;
    if (NOT_SHOWN.has(node.nodeName)) continue;
    for (const child of Array.from(node.childNodes ?? [])) stack.push(child);
  }
  return false;
}
