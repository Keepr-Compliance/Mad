/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L3): the three account checks in `handleDeepLinkCallback`,
 * pinned on the syntax tree of main.ts.
 *
 * `unlockWiring-4274.test.ts` pins where each check sits as text. This file
 * pins its shape, so a condition put around a check, or around its refusal,
 * is not read as the check still being there. For each check:
 *   - the declaration is `const <name> = await <expected call>;`;
 *   - the very next statement, in the same block, is `if (<name>) { ... }`:
 *     the condition is the bare identifier (not wrapped, not and-ed), and the
 *     `if` has no `else`;
 *   - the block's last statement is a bare `return;`, directly in the block.
 */
import fs from "fs";
import path from "path";
import ts from "typescript";

const MAIN = path.resolve(__dirname, "../../../main.ts");
const text = fs.readFileSync(MAIN, "utf8").replace(/\r\n/g, "\n");
const sourceFile = ts.createSourceFile(MAIN, text, ts.ScriptTarget.Latest, true);

function findFunction(name: string): ts.FunctionDeclaration {
  const found: ts.FunctionDeclaration[] = [];
  sourceFile.forEachChild((node) => {
    if (ts.isFunctionDeclaration(node) && node.name?.text === name) found.push(node);
  });
  expect(found).toHaveLength(1);
  return found[0];
}

interface Check {
  name: string;
  call: string;
}

const CHECKS: Check[] = [
  { name: "lockedRefusal", call: "refuseUnlockFor(accountFromAccessToken(accessToken))" },
  { name: "refusedBeforeSave", call: "refuseUnlockFor({ id: user.id, email: userEmail })" },
  { name: "refusedBeforeDefer", call: "refuseUnlockFor({ id: user.id, email: userEmail }, { databaseOpen: false })" },
];

/** The statement `const <name> = ...;` that declares `name`, with the statement list it sits in. */
function declarationOf(fn: ts.FunctionDeclaration, name: string): { statement: ts.VariableStatement; siblings: ts.NodeArray<ts.Statement> } {
  const found: { statement: ts.VariableStatement; siblings: ts.NodeArray<ts.Statement> }[] = [];
  const visit = (node: ts.Node): void => {
    if (ts.isBlock(node)) {
      for (const statement of node.statements) {
        if (
          ts.isVariableStatement(statement) &&
          statement.declarationList.declarations.some((d) => ts.isIdentifier(d.name) && d.name.text === name)
        ) {
          found.push({ statement, siblings: node.statements });
        }
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(fn);
  expect({ name, declarations: found.length }).toEqual({ name, declarations: 1 });
  return found[0];
}

function squash(node: ts.Node): string {
  return node.getText(sourceFile).replace(/\s+/g, " ").trim();
}

describe("handleDeepLinkCallback: the account checks keep their shape", () => {
  const fn = findFunction("handleDeepLinkCallback");

  it.each(CHECKS)("$name: declared once as the awaited call, then refused by the very next statement", ({ name, call }) => {
    const { statement, siblings } = declarationOf(fn, name);
    expect(statement.declarationList.flags & ts.NodeFlags.Const).toBeTruthy();
    expect(statement.declarationList.declarations).toHaveLength(1);
    const initializer = statement.declarationList.declarations[0].initializer;
    expect(initializer && squash(initializer)).toBe(`await ${call}`);

    const next = siblings[siblings.indexOf(statement) + 1];
    expect(next && ts.isIfStatement(next)).toBe(true);
    const refusal = next as ts.IfStatement;
    // Not wrapped, not and-ed with anything: the bare identifier.
    expect(ts.isIdentifier(refusal.expression) ? refusal.expression.text : squash(refusal.expression)).toBe(name);
    expect(refusal.elseStatement).toBeUndefined();
  });

  it.each(CHECKS)("$name: the refusal block ends the function for that path with a bare return", ({ name }) => {
    const { statement, siblings } = declarationOf(fn, name);
    const refusal = siblings[siblings.indexOf(statement) + 1] as ts.IfStatement;
    expect(ts.isBlock(refusal.thenStatement)).toBe(true);
    const body = (refusal.thenStatement as ts.Block).statements;
    const last = body[body.length - 1];
    expect(last && ts.isReturnStatement(last)).toBe(true);
    expect((last as ts.ReturnStatement).expression).toBeUndefined();
  });

  it("checks 2 and 3 are the first statement of their branch, and check 1 precedes noteSignIn in its block", () => {
    const first = (name: string) => {
      const { statement, siblings } = declarationOf(fn, name);
      return siblings.indexOf(statement);
    };
    expect(first("refusedBeforeSave")).toBe(0);
    expect(first("refusedBeforeDefer")).toBe(0);

    const { siblings } = declarationOf(fn, "lockedRefusal");
    const texts = siblings.map(squash);
    const checkAt = texts.findIndex((t) => t.startsWith("const lockedRefusal"));
    const noteAt = texts.findIndex((t) => t === "noteSignIn();");
    const setAt = texts.findIndex((t) => t.includes(".auth.setSession("));
    expect(checkAt).toBeGreaterThanOrEqual(0);
    expect(noteAt).toBeGreaterThan(checkAt);
    expect(setAt).toBeGreaterThan(checkAt);
  });
});
