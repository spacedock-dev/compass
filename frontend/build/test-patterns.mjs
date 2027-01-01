/* Reads Vitest and story files for `scripts/test_guard.py`, which owns what is refused.

   Input: `[[repository path, source], ...]` on stdin, and the repository root as the argument. Output: one row
   for each test or story: `{id, file, title, pattern, uses}`, where `pattern` is null, `no-assertion`,
   `constants-only` or `mock-only`. `no-assertion` is said only when every call in the test and its
   hooks is understood: followed into test source, or known to be plain. */
import { existsSync, globSync, readFileSync, statSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ts = createRequire(import.meta.url)('@typescript/typescript6');

const REAL = 'real';
const CONSTANT = 'constant';
const LITERAL = 'literal';
const MOCK = 'mock';
// `toHaveBeenCalledOnce` counts the calls, which is let through like `toHaveBeenCalledTimes(1)`.
const BARE_MOCK = new Set(['toHaveBeenCalled', 'toBeCalled']);
const TESTS = new Set(['it', 'test']);
const CHECKS =
  /^_*(assert|expect|check|verify|must|require|prove|fail)|^waitForElementToBeRemoved$/i;
// Testing Library's queries that throw are the assertion of many a test.
const QUERIES = /^(get|find)(All)?By/;
const CONSTANT_NAME = /^_?[A-Z][A-Z0-9_]+$/;
// Calls that cannot assert: rendering, clicking, building data and the language's own.
const PLAIN_CALLS = new Set([
  ...['render', 'renderHook', 'rerender', 'unmount', 'cleanup', 'act', 'within', 'step'],
  ...['waitFor', 'fireEvent', 'userEvent', 'fn', 'setTimeout', 'structuredClone'],
  ...['requestAnimationFrame', 'getComputedStyle'],
  ...Object.getOwnPropertyNames(globalThis),
]);
const PLAIN_OWNERS = new Set([
  ...['userEvent', 'user', 'fireEvent', 'vi', 'screen', 'canvas', 'canvasElement', 'document'],
  ...['window', 'console', 'args', 'JSON', 'Math', 'Object', 'Array', 'Promise', 'globalThis'],
]);
const PLAIN_METHODS = new Set([
  ...[Array, String, Map, Set, Promise, Function, Object, Date, RegExp, Number].flatMap((kind) => [
    ...Object.getOwnPropertyNames(kind.prototype),
    ...Object.getOwnPropertyNames(kind),
  ]),
  ...['click', 'focus', 'blur', 'closest', 'contains', 'matches', 'remove', 'append'],
  ...['appendChild', 'replaceChildren', 'querySelector', 'querySelectorAll', 'getAttribute'],
  ...['setAttribute', 'hasAttribute', 'removeAttribute', 'dispatchEvent', 'addEventListener'],
  ...['removeEventListener', 'getBoundingClientRect', 'scrollIntoView', 'preventDefault'],
  ...['createElement', 'getElementById', 'getElementsByTagName', 'getPropertyValue'],
  ...['setProperty', 'item', 'play', 'rerender', 'unmount', 'queryByRole', 'queryByText'],
  ...['queryAllByRole', 'queryAllByText', 'queryByLabelText', 'queryByTestId', 'mockClear'],
  ...['mockReset', 'mockReturnValue', 'mockReturnValueOnce', 'mockResolvedValue'],
  ...['mockResolvedValueOnce', 'mockRejectedValue', 'mockImplementation'],
]);
const PACKAGES = /^(node:|vitest|@testing-library\/|@storybook\/|storybook\/|react(-dom)?($|\/))/;
// A module of the shipped page, which holds no assertion of a test.
const isProduct = (root, path) => {
  const name = relative(resolve(root, 'frontend/src'), path);
  return !name.startsWith('..') && !/test|mock|fake|fixture|stor(y|ies)/i.test(name);
};

const parse = (name, text) =>
  ts.createSourceFile(
    name,
    text,
    ts.ScriptTarget.Latest,
    true,
    name.endsWith('x') ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  );

const isFunction = (node) =>
  node &&
  (ts.isArrowFunction(node) || ts.isFunctionExpression(node) || ts.isFunctionDeclaration(node));

const modules = new Map();

/** A file's functions and methods by name, and where each imported name comes from. */
function read(path, root, text) {
  const source = parse(path, text ?? readFileSync(path, 'utf8'));
  const functions = new Map();
  const values = new Map();
  const imports = new Map();
  const methods = new Map();
  // Two helpers of one name in different blocks are both kept: either may be the one called.
  const add = (map, name, value) => map.set(name, [...(map.get(name) ?? []), value]);
  const note = (name, value) => {
    values.set(name, value);
    if (isFunction(value)) add(functions, name, value);
  };
  const visit = (node) => {
    if (ts.isFunctionDeclaration(node) && node.name) note(node.name.text, node);
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer)
      note(node.name.text, node.initializer);
    if (ts.isImportDeclaration(node) && node.importClause) {
      const specifier = node.moduleSpecifier.text;
      const from = locate(path, specifier, root);
      const { name, namedBindings } = node.importClause;
      const note = (local, exported) => imports.set(local, [from, exported, specifier]);
      if (name) note(name.text, 'default');
      if (namedBindings && ts.isNamespaceImport(namedBindings)) note(namedBindings.name.text, '*');
      else
        for (const each of namedBindings?.elements ?? [])
          note(each.name.text, (each.propertyName ?? each.name).text);
    }
    if (ts.isMethodDeclaration(node) && node.body) add(methods, node.name.getText(), node);
    ts.forEachChild(node, visit);
  };
  visit(source);
  return { source, functions, methods, values, imports, path };
}

/** The repository file a specifier names, or null for a package or an unreadable one. */
function locate(from, specifier, root) {
  let base = null;
  if (specifier.startsWith('@/')) base = resolve(root, 'frontend/src', specifier.slice(2));
  else if (specifier.startsWith('.')) base = resolve(dirname(from), specifier);
  if (!base) return null;
  for (const end of ['', '.ts', '.tsx', '.mts', '.mjs', '/index.ts']) {
    const path = base + end;
    if (/\.(m?ts|tsx|mjs)$/.test(path) && existsSync(path) && statSync(path).isFile()) return path;
  }
  return null;
}

let shipped;

/** Every function and method name the shipped page defines. */
function productNames(root) {
  if (shipped) return shipped;
  shipped = new Set();
  const visit = (node) => {
    const named =
      ts.isMethodDeclaration(node) ||
      ts.isFunctionDeclaration(node) ||
      ts.isMethodSignature(node) ||
      ts.isPropertySignature(node) ||
      ts.isShorthandPropertyAssignment(node) ||
      (ts.isPropertyAssignment(node) && isFunction(node.initializer));
    if (named && node.name) shipped.add(node.name.getText());
    ts.forEachChild(node, visit);
  };
  for (const name of globSync('frontend/src/**/*.{ts,tsx}', { cwd: root })) {
    const path = resolve(root, name);
    if (isProduct(root, path)) visit(parse(path, readFileSync(path, 'utf8')));
  }
  return shipped;
}

/** The module and value a name stands for, such as a story another story borrows from. */
function storedValue(module, name, root, seen = new Set()) {
  if (module.values.has(name)) return [module, module.values.get(name)];
  const [path, exported] = module.imports.get(name) ?? [];
  if (!path || seen.has(path)) return null;
  seen.add(path);
  return storedValue(load(path, root), exported, root, seen);
}

function load(path, root) {
  if (!modules.has(path)) modules.set(path, read(path, root));
  return modules.get(path);
}

/** The module and functions a name stands for, here or behind an import. */
function find(module, name, root, seen = new Set()) {
  if (module.functions.has(name)) return [module, module.functions.get(name)];
  const [path, exported] = module.imports.get(name) ?? [];
  if (!path || seen.has(path)) return null;
  seen.add(path);
  return find(load(path, root), exported, root, seen);
}

/** The test functions and methods of one name, in this file and the test modules it imports. */
function reachable(module, name, root) {
  const found = [];
  const seen = new Set();
  const visit = (here) => {
    if (seen.has(here.path)) return;
    seen.add(here.path);
    for (const map of [here.methods, here.functions])
      for (const fn of map.get(name) ?? []) found.push([here, fn]);
    for (const [path] of here.imports.values())
      if (path && !isProduct(root, path)) visit(load(path, root));
  };
  visit(module);
  return found;
}

/** The constants an expression names. */
const named = (node) => mentioned(node).filter((name) => CONSTANT_NAME.test(name));

const couldAssert = new WeakMap();

class Reading {
  checks = new Set();
  acts = false;
  // A call that could assert and cannot be read.
  opaque = false;
  literals = new Set();
  seen = new Set();
  constructor(root) {
    this.root = root;
  }

  follow(module, fn) {
    if (this.seen.has(fn) || isProduct(this.root, module.path)) return;
    this.seen.add(fn);
    const outer = this.literals;
    this.literals = new Set();
    if (fn.body) this.walk(module, fn.body);
    this.literals = outer;
  }

  computed(module, name) {
    const found = storedValue(module, name, this.root);
    return Boolean(found?.[1] && ts.isCallExpression(found[1]));
  }

  constant(module, node) {
    if (!node) return false;
    if (ts.isLiteralExpression(node) || node.kind === ts.SyntaxKind.TrueKeyword) return true;
    if (node.kind === ts.SyntaxKind.FalseKeyword || node.kind === ts.SyntaxKind.NullKeyword)
      return true;
    if (ts.isIdentifier(node))
      return (
        node.text === 'undefined' ||
        this.literals.has(node.text) ||
        (CONSTANT_NAME.test(node.text) && !this.computed(module, node.text))
      );
    if (ts.isArrayLiteralExpression(node))
      return node.elements.every((each) => this.constant(module, each));
    if (ts.isObjectLiteralExpression(node))
      return node.properties.every(
        (p) => ts.isPropertyAssignment(p) && this.constant(module, p.initializer),
      );
    if (ts.isPropertyAccessExpression(node)) {
      let owner = node.expression;
      while (ts.isPropertyAccessExpression(owner)) owner = owner.expression;
      return ts.isIdentifier(owner) && CONSTANT_NAME.test(node.name.text);
    }
    if (ts.isElementAccessExpression(node))
      return (
        this.constant(module, node.expression) && this.constant(module, node.argumentExpression)
      );
    if (
      ts.isAsExpression(node) ||
      ts.isParenthesizedExpression(node) ||
      ts.isPrefixUnaryExpression(node)
    )
      return this.constant(module, node.expression ?? node.operand);
    return false;
  }

  /** `expect(actual).not.toX(wanted)`: what kind of check the whole chain is. */
  matcher(module, call) {
    const names = [];
    let node = call.expression;
    while (ts.isPropertyAccessExpression(node)) {
      names.unshift(node.name.text);
      node = node.expression;
    }
    if (!ts.isCallExpression(node)) return false;
    // `expect`, `expect.soft` and `expect.poll`.
    const head = node.expression.getText();
    if (!['expect', 'expect.soft', 'expect.poll'].includes(head)) return false;
    const actual = node.arguments[0];
    const matcher = names.at(-1);
    const negated = names.includes('not');
    // "Nothing was called" is a fact about the absence, which is worth checking.
    if (BARE_MOCK.has(matcher)) this.checks.add(negated ? REAL : MOCK);
    else if (
      this.calledFlag(actual) &&
      (matcher === 'toBeTruthy' || call.arguments[0]?.kind === ts.SyntaxKind.TrueKeyword)
    )
      this.checks.add(negated ? REAL : MOCK);
    else this.checks.add(this.compared(module, actual, [...call.arguments]));
    for (const each of [actual, ...call.arguments]) if (each) this.walk(module, each);
    return true;
  }

  compared(module, actual, wanted) {
    const both = [actual, ...wanted];
    if (!both.every((each) => this.constant(module, each))) return REAL;
    const names = both.flatMap(mentioned);
    // Written out in the test itself, which nothing it calls can change.
    if (names.every((name) => name === 'undefined' || this.literals.has(name))) return LITERAL;
    // Two named constants held against each other is a cross-check between two tables.
    return new Set(both.flatMap(named)).size < 2 ? CONSTANT : REAL;
  }

  calledFlag(node) {
    return Boolean(node && ts.isPropertyAccessExpression(node) && node.name.text === 'called');
  }

  call(module, node) {
    if (this.matcher(module, node)) return true;
    const callee = node.expression;
    if (ts.isIdentifier(callee)) this.named(module, callee.text);
    else if (ts.isPropertyAccessExpression(callee)) this.method(module, callee);
    else this.opaque = true;
    return false;
  }

  named(module, name) {
    // The bare `expect(x)` of a chain `matcher` already read.
    if (name === 'expect') return;
    this.acts = true;
    const found = find(module, name, this.root);
    if (found) {
      for (const fn of found[1]) this.follow(found[0], fn);
      return;
    }
    if (CHECKS.test(name) || QUERIES.test(name)) {
      this.checks.add(REAL);
      return;
    }
    const [path, , specifier] = module.imports.get(name) ?? [];
    if (specifier !== undefined) {
      if (path ? !isProduct(this.root, path) : !PACKAGES.test(specifier)) this.opaque = true;
      return;
    }
    const value = module.values.get(name);
    const made = value && ts.isCallExpression(value) && value.expression.getText();
    if (!(PLAIN_CALLS.has(name) && !value) && made !== 'vi.fn' && made !== 'fn') this.opaque = true;
  }

  method(module, callee) {
    const name = callee.name.text;
    let owner = callee.expression;
    while (ts.isPropertyAccessExpression(owner) || ts.isCallExpression(owner))
      owner = owner.expression;
    const root = ts.isIdentifier(owner) ? owner.text : '';
    this.acts = true;
    const [path, exported, specifier] = module.imports.get(root) ?? [];
    if (path && exported === '*') {
      const found = find(load(path, this.root), name, this.root);
      if (found) {
        for (const fn of found[1]) this.follow(found[0], fn);
        return;
      }
    }
    if (CHECKS.test(name) || QUERIES.test(name) || root === 'assert') {
      this.checks.add(REAL);
      return;
    }
    // `Story.play` is read by `borrowed`.
    if (
      name === 'play' ||
      (specifier && (path ? isProduct(this.root, path) : PACKAGES.test(specifier)))
    )
      return;
    const bodies = reachable(module, name, this.root);
    const shared =
      PLAIN_OWNERS.has(root) || PLAIN_METHODS.has(name) || productNames(this.root).has(name);
    for (const [place, fn] of bodies) {
      if (!shared) this.follow(place, fn);
      // It may be the shipped one, so this only says the test is not surely empty.
      else if (this.asserts(place, fn)) this.opaque = true;
    }
    if (!bodies.length && !shared) this.opaque = true;
  }

  asserts(module, fn) {
    // Set before reading, so a helper that calls itself adds nothing.
    if (!couldAssert.has(fn)) {
      couldAssert.set(fn, false);
      const apart = new Reading(this.root);
      apart.follow(module, fn);
      couldAssert.set(fn, apart.checks.size > 0 || apart.opaque);
    }
    return couldAssert.get(fn);
  }

  /** `Other.play`, whether handed on or called. */
  borrowed(module, node) {
    if (
      !(
        ts.isPropertyAccessExpression(node) &&
        node.name.text === 'play' &&
        ts.isIdentifier(node.expression)
      )
    )
      return;
    const found = storedValue(module, node.expression.text, this.root);
    this.play(module, found && playOf(found[0], found[1], this.root));
  }

  /** A story's `play`, as `playOf` found it. */
  play(module, found) {
    if (found === undefined) return;
    const [owner, play] = found ?? [module, null];
    if (play && (ts.isMethodDeclaration(play) || isFunction(play))) this.follow(owner, play);
    else if (play && ts.isPropertyAccessExpression(play) && play.name.text === 'play')
      this.borrowed(owner, play);
    else {
      const named = play && ts.isIdentifier(play) ? find(owner, play.text, this.root) : null;
      if (named) for (const fn of named[1]) this.follow(named[0], fn);
      else this.checks.add(REAL);
    }
  }

  literal(node) {
    const flags = ts.getCombinedNodeFlags(node);
    const value = node.initializer;
    if (flags & ts.NodeFlags.Const && value && ts.isIdentifier(node.name))
      if (ts.isStringLiteralLike(value) || ts.isNumericLiteral(value))
        this.literals.add(node.name.text);
  }

  walk(module, node) {
    if (ts.isThrowStatement(node)) this.checks.add(REAL);
    if (ts.isVariableDeclaration(node)) this.literal(node);
    this.borrowed(module, node);
    if (ts.isCallExpression(node)) {
      if (this.call(module, node)) return;
    } else if (ts.isIdentifier(node) && !isNameOfSomething(node)) {
      // A helper handed on without being called, such as to `forEach`.
      const found = find(module, node.text, this.root);
      if (found) for (const fn of found[1]) this.follow(found[0], fn);
    }
    ts.forEachChild(node, (child) => this.walk(module, child));
  }

  pattern() {
    if (!this.checks.size) return this.opaque ? null : 'no-assertion';
    if (this.checks.has(REAL)) return null;
    if (this.checks.has(MOCK)) return 'mock-only';
    // An action may change what a named constant holds, and never what is written out.
    return this.checks.has(CONSTANT) && this.acts ? null : 'constants-only';
  }
}

const isNameOfSomething = (node) => {
  const parent = node.parent;
  if (!parent) return false;
  if (ts.isCallExpression(parent) && parent.expression === node) return true;
  return parent.name === node;
};

/** Every name a test mentions, for telling which tests are about the same thing. */
function mentioned(node) {
  const found = new Set();
  const visit = (child) => {
    if (ts.isIdentifier(child) && !['it', 'test', 'expect'].includes(child.text))
      found.add(child.text);
    ts.forEachChild(child, visit);
  };
  visit(node);
  return [...found];
}

const text = (node) => (node && ts.isStringLiteralLike(node) ? node.text : (node?.getText() ?? ''));

/** `it`, `test.only`, `it.each(table)`: the word the chain starts with, and its other words. */
function chain(expression) {
  const words = [];
  let node = expression;
  for (;;) {
    if (ts.isCallExpression(node) || ts.isTaggedTemplateExpression(node))
      node = node.expression ?? node.tag;
    else if (ts.isPropertyAccessExpression(node)) {
      words.push(node.name.text);
      node = node.expression;
    } else return [ts.isIdentifier(node) ? node.text : '', words];
  }
}

const HOOKS = { beforeEach: false, beforeAll: false, afterEach: true, afterAll: true };

/** The hooks written directly in one block. A teardown that checks is checking every test; a setup
    that can only clears them of having no assertion. */
function hooksIn(block) {
  const found = [];
  const visit = (node) => {
    if (ts.isCallExpression(node)) {
      const [head] = chain(node.expression);
      if (head === 'describe') return;
      if (Object.hasOwn(HOOKS, head) && node.arguments[0])
        found.push([HOOKS[head], node.arguments[0]]);
    }
    ts.forEachChild(node, visit);
  };
  ts.forEachChild(block, visit);
  return found;
}

function runHooks(reading, module, hooks) {
  for (const [after, fn] of hooks) {
    const into = after ? reading : new Reading(reading.root);
    if (isFunction(fn)) into.follow(module, fn);
    else into.walk(module, fn);
    if (!after && (into.checks.size || into.opaque)) reading.opaque = true;
  }
}

function vitestRows(module, file, root) {
  const rows = [];
  const judge = (node, suites, hooks) => {
    const reading = new Reading(root);
    const rest = node.arguments.slice(1);
    // The body may be followed by a timeout.
    const body = rest.find(isFunction) ?? rest.find(ts.isIdentifier);
    const found = isFunction(body) ? [module, [body]] : body && find(module, body.text, root);
    if (found) for (const fn of found[1]) reading.follow(found[0], fn);
    else reading.checks.add(REAL);
    runHooks(reading, module, hooks);
    const name = [...suites, text(node.arguments[0])].join(' > ');
    const row = { id: `${file}::${name}`, file, title: name };
    rows.push({ ...row, pattern: reading.pattern(), uses: mentioned(node) });
  };
  const visit = (node, suites, hooks) => {
    if (ts.isCallExpression(node)) {
      const [head, words] = chain(node.expression);
      const title = node.arguments[0];
      // `it.each(table)` and its tagged form are the inner part of the call that holds the title.
      const inner = node.expression;
      const table =
        ['each', 'for'].some((w) => words.includes(w)) &&
        !(ts.isCallExpression(inner) || ts.isTaggedTemplateExpression(inner));
      // A skipped test does not run, and `vitest list` leaves it out.
      const skipped = words.includes('skip') || words.includes('todo');
      if ((head === 'describe' || TESTS.has(head)) && skipped) return;
      if (head === 'describe' && !table && title) {
        const block = node.arguments.find(isFunction);
        const more = block ? [...hooks, ...hooksIn(block)] : hooks;
        ts.forEachChild(node, (child) => visit(child, [...suites, text(title)], more));
        return;
      }
      if (TESTS.has(head) && !table && node.arguments.length > 1) {
        judge(node, suites, hooks);
        return;
      }
    }
    ts.forEachChild(node, (child) => visit(child, suites, hooks));
  };
  visit(module.source, [], hooksIn(module.source));
  return rows;
}

/** A story's `play` with the module it is written in, following `...Other` and `Other.play`;
    undefined when it has none, null when that cannot be told. */
function playOf(module, object, root, seen = new Set()) {
  if (!object) return null;
  if (seen.has(object)) return undefined;
  seen.add(object);
  if (
    ts.isAsExpression(object) ||
    ts.isSatisfiesExpression(object) ||
    ts.isParenthesizedExpression(object)
  )
    return playOf(module, object.expression, root, seen);
  if (ts.isIdentifier(object)) {
    const found = storedValue(module, object.text, root);
    return found ? playOf(found[0], found[1], root, seen) : null;
  }
  if (ts.isPropertyAccessExpression(object) && ts.isIdentifier(object.expression)) {
    const [path, exported] = module.imports.get(object.expression.text) ?? [];
    if (!path || exported !== '*') return null;
    const other = load(path, root);
    return playOf(other, other.values.get(object.name.text), root, seen);
  }
  // A story a function builds may well have one.
  if (!ts.isObjectLiteralExpression(object)) return null;
  let found;
  for (const property of object.properties) {
    if (ts.isSpreadAssignment(property)) {
      const spread = playOf(module, property.expression, root, seen);
      found = spread === undefined ? found : spread;
    } else if (property.name?.getText() === 'play') {
      const method = ts.isMethodDeclaration(property);
      found = [module, method ? property : (property.initializer ?? property.name)];
    }
  }
  return found;
}

const exportedHere = (statement) =>
  ts.getModifiers(statement)?.some((m) => m.kind === ts.SyntaxKind.ExportKeyword);

/** Each named export of a story file as [name, value, the module the value is in]. */
function storyExports(module, root) {
  const found = [];
  for (const statement of module.source.statements) {
    if (ts.isExportDeclaration(statement) && !statement.isTypeOnly) {
      const from = statement.moduleSpecifier?.text;
      const other = from ? locate(module.path, from, root) : null;
      for (const each of statement.exportClause?.elements ?? []) {
        if (each.isTypeOnly) continue;
        const local = (each.propertyName ?? each.name).text;
        const here = other ? load(other, root) : module;
        const stored = storedValue(here, local, root);
        found.push([each.name.text, stored?.[1], stored?.[0] ?? module]);
      }
    }
    if (!exportedHere(statement)) continue;
    if (ts.isVariableStatement(statement))
      for (const each of statement.declarationList.declarations)
        found.push([each.name.getText(), each.initializer, module]);
    if (ts.isFunctionDeclaration(statement) && statement.name)
      found.push([statement.name.text, statement, module]);
  }
  return found;
}

/** What the default export says about which exports are stories. */
function metaOf(module, root) {
  const assignment = module.source.statements.find(ts.isExportAssignment);
  let node = assignment?.expression;
  while (node && (ts.isAsExpression(node) || ts.isSatisfiesExpression(node)))
    node = node.expression;
  if (node && ts.isIdentifier(node)) node = storedValue(module, node.text, root)?.[1];
  while (node && (ts.isAsExpression(node) || ts.isSatisfiesExpression(node)))
    node = node.expression;
  const field = (name) =>
    node && ts.isObjectLiteralExpression(node)
      ? node.properties.find((p) => p.name?.getText() === name)?.initializer
      : undefined;
  const matches = (name, story) => {
    const value = field(name);
    if (!value) return undefined;
    if (value.kind === ts.SyntaxKind.RegularExpressionLiteral) {
      const end = value.text.lastIndexOf('/');
      return new RegExp(value.text.slice(1, end), value.text.slice(end + 1)).test(story);
    }
    return value.elements?.some((each) => each.text === story);
  };
  return {
    expression: assignment?.expression,
    skipped: /['"]!test['"]/.test(field('tags')?.getText() ?? ''),
    holds: (story) =>
      matches('includeStories', story) !== false && matches('excludeStories', story) !== true,
  };
}

function storyRows(module, file, root) {
  const meta = metaOf(module, root);
  const shared = meta.expression && playOf(module, meta.expression, root);
  // `tags: ['!test']` keeps a story out of the run, so it is no test.
  const run = storyExports(module, root).filter(([name, value]) => {
    const own = value?.getText() ?? '';
    if (!meta.holds(name) || /['"]!test['"]/.test(own)) return false;
    return !meta.skipped || /tags:\s*\[[^\]]*['"]test['"]/.test(own);
  });
  return run.map(([name, value, home]) => {
    let play = value && isFunction(value) ? null : playOf(home, value, root);
    if (play === undefined || (play === null && shared)) play = shared;
    const reading = new Reading(root);
    // No play: nothing is asserted about what a reader sees.
    reading.play(home, play);
    return {
      id: `${file}::${name}`,
      file,
      title: name,
      pattern: reading.pattern(),
      uses: value ? mentioned(value) : [],
    };
  });
}

export function rows(root, files) {
  return files.flatMap(([file, source]) => {
    const path = resolve(root, file);
    const module = read(path, root, source);
    return file.endsWith('.stories.tsx')
      ? storyRows(module, file, root)
      : vitestRows(module, file, root);
  });
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const chunks = [];
  for await (const chunk of process.stdin) chunks.push(chunk);
  process.stdout.write(
    JSON.stringify(rows(resolve(process.argv[2]), JSON.parse(Buffer.concat(chunks)))),
  );
}
