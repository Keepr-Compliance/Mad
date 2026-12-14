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
 *
 * BACKLOG-4274 (L3b): the checks are methods of the object
 * `beginSignInCallback()` returns, declared as the callback's first statement
 * (the lock is read once per callback). Also pinned here, so the decision
 * cannot be replaced from inside main.ts:
 *   - `signInLock` is declared once, as `const signInLock = beginSignInCallback();`,
 *     the first statement of the function, and ended in the `finally`;
 *   - no decision name is declared anywhere in main.ts (a local stand-in);
 *   - the decision modules are imported with named imports only (no
 *     namespace import, no alias, no require or dynamic import of a
 *     windowLock module) and no string in main.ts names an export of them;
 *   - handleDeepLinkCallback reads the lock nowhere else.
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
  { name: "lockedRefusal", call: "signInLock.refuse(accountFromAccessToken(accessToken))" },
  { name: "refusedBeforeSave", call: "signInLock.refuse({ id: user.id })" },
  { name: "refusedBeforeDefer", call: "signInLock.refuse({ id: user.id }, { databaseOpen: false })" },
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

/** Every name bound in main.ts: variables, functions, classes, parameters, import bindings. */
function boundNames(): Array<{ name: string; kind: string }> {
  const out: Array<{ name: string; kind: string }> = [];
  const visit = (node: ts.Node): void => {
    const named = node as ts.Node & { name?: ts.Node };
    if (
      (ts.isVariableDeclaration(node) ||
        ts.isFunctionDeclaration(node) ||
        ts.isFunctionExpression(node) ||
        ts.isClassDeclaration(node) ||
        ts.isParameter(node) ||
        ts.isBindingElement(node) ||
        ts.isImportSpecifier(node) ||
        ts.isNamespaceImport(node) ||
        ts.isImportClause(node) ||
        ts.isImportEqualsDeclaration(node)) &&
      named.name &&
      ts.isIdentifier(named.name)
    ) {
      out.push({ name: named.name.text, kind: ts.SyntaxKind[node.kind] });
    }
    ts.forEachChild(node, visit);
  };
  visit(sourceFile);
  return out;
}

const DECISION_MODULES = ["./services/windowLock/signInCallbackLock", "./services/windowLock/unlockSignIn"];
const DECISION_NAMES = [
  "beginSignInCallback",
  "refuseLockedSignIn",
  "decideLockedSignIn",
  "isLockedAccount",
  "signInCallbacksInFlight",
  "snapshotLockedSdkSession",
  "lockedAccount",
  "finishLockedSignIn",
  "restoreLockedSdkSession",
  "accountFromAccessToken",
  "lockedSignInError",
  "refuseUnlockFor",
  "refusesLegacyCallback",
  // lockState.ts: the lock itself
  "isWindowLocked",
  "setWindowLocked",
  "clearWindowLock",
  "windowLockState",
  "onWindowLockChange",
];

describe("BACKLOG-4274 (L3b): the lock is read once and the decision cannot be replaced in main.ts", () => {
  const fn = findFunction("handleDeepLinkCallback");

  it("the first statement is `const signInLock = beginSignInCallback();`, and signInLock is declared nowhere else", () => {
    const first = fn.body!.statements[0];
    expect(squash(first)).toBe("const signInLock = beginSignInCallback();");
    expect(ts.isVariableStatement(first) && first.declarationList.flags & ts.NodeFlags.Const).toBeTruthy();
    expect(boundNames().filter((b) => b.name === "signInLock")).toHaveLength(1);
  });

  it("the callback's try ends the lock read in its finally", () => {
    const tries = fn.body!.statements.filter(ts.isTryStatement);
    expect(tries).toHaveLength(1);
    expect(fn.body!.statements.indexOf(tries[0])).toBe(1);
    expect(fn.body!.statements).toHaveLength(2);
    expect(tries[0].finallyBlock && squash(tries[0].finallyBlock)).toBe("{ signInLock.end(); }");
  });

  it("handleDeepLinkCallback reads the lock nowhere else", () => {
    const body = squash(fn);
    for (const reader of ["isWindowLocked", "windowLockState", "onWindowLockChange", "beginSignInCallback"]) {
      const count = body.split(reader).length - 1;
      expect({ reader, count }).toEqual({ reader, count: reader === "beginSignInCallback" ? 1 : 0 });
    }
  });

  it("no decision name is declared in main.ts except as one named import", () => {
    const bound = boundNames().filter((b) => DECISION_NAMES.includes(b.name));
    for (const b of bound) expect(b).toEqual({ name: b.name, kind: "ImportSpecifier" });
    expect(bound.filter((b) => b.name === "beginSignInCallback")).toHaveLength(1);
  });

  it("the decision modules are imported with named imports only, once each, without aliases", () => {
    const imports = sourceFile.statements.filter(ts.isImportDeclaration);
    for (const mod of DECISION_MODULES) {
      const decls = imports.filter((d) => (d.moduleSpecifier as ts.StringLiteral).text === mod);
      expect({ mod, count: decls.length }).toEqual({ mod, count: 1 });
      const clause = decls[0].importClause!;
      expect(clause.name).toBeUndefined();
      expect(clause.namedBindings && ts.isNamedImports(clause.namedBindings)).toBe(true);
      for (const el of (clause.namedBindings as ts.NamedImports).elements) expect(el.propertyName).toBeUndefined();
    }
    expect(
      imports.find((d) => (d.moduleSpecifier as ts.StringLiteral).text === "./services/windowLock/signInCallbackLock")!
        .importClause!.namedBindings!.getText(sourceFile)
        .replace(/\s+/g, " "),
    ).toBe("{ beginSignInCallback }");
  });

  it("every import of a windowLock module is named imports only, without aliases (no namespace, no default)", () => {
    const imports = sourceFile.statements.filter(ts.isImportDeclaration).filter((d) =>
      /\/windowLock(\/|Handlers)/.test((d.moduleSpecifier as ts.StringLiteral).text),
    );
    expect(imports.length).toBeGreaterThanOrEqual(2);
    for (const d of imports) {
      const mod = (d.moduleSpecifier as ts.StringLiteral).text;
      const clause = d.importClause;
      expect({ mod, default: clause?.name?.text }).toEqual({ mod, default: undefined });
      expect({ mod, named: !!clause?.namedBindings && ts.isNamedImports(clause.namedBindings) }).toEqual({ mod, named: true });
      for (const el of (clause!.namedBindings as ts.NamedImports).elements) {
        expect({ mod, alias: el.propertyName?.text }).toEqual({ mod, alias: undefined });
      }
    }
  });

  it("no require, dynamic import or import-equals reaches a windowLock module, and no string names a decision", () => {
    const offending: string[] = [];
    const visit = (node: ts.Node): void => {
      if (ts.isCallExpression(node)) {
        const callee = node.expression;
        const isLoader =
          callee.kind === ts.SyntaxKind.ImportKeyword || (ts.isIdentifier(callee) && callee.text === "require");
        if (isLoader && node.arguments.some((a) => /windowLock/.test(a.getText(sourceFile)))) offending.push(squash(node));
      }
      if (ts.isImportEqualsDeclaration(node) && /windowLock/.test(node.getText(sourceFile))) offending.push(squash(node));
      if ((ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) && DECISION_NAMES.includes(node.text)) {
        offending.push(squash(node));
      }
      ts.forEachChild(node, visit);
    };
    visit(sourceFile);
    expect(offending).toEqual([]);
  });
});
