/* Reads Vitest and story files for `scripts/test_guard.py`, which owns what is refused.

   Input: `[[repository path, source], ...]` on stdin, and the repository root as the argument. Output: one row
   for each test or story: `{id, file, title, pattern, uses}`, where `pattern` is null, `no-assertion`,
   `constants-only` or `mock-only`. Whatever cannot be followed counts as a real assertion. */
import { existsSync, readFileSync, statSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ts = createRequire(import.meta.url)('@typescript/typescript6');

const REAL = 'real';
const CONSTANT = 'constant';
const MOCK = 'mock';
const BARE_MOCK = new Set([
  'toHaveBeenCalled',
  'toHaveBeenCalledOnce',
  'toBeCalled',
  'toBeCalledOnce',
]);
const TESTS = new Set(['it', 'test']);
const CHECKS = /^_*(assert|expect|check|verify|must|require|prove|fail)/i;
// Testing Library's queries that throw are the assertion of many a test.
const QUERIES = /^(get|find)(All)?By/;
const CONSTANT_NAME = /^_?[A-Z][A-Z0-9_]+$/;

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

/** A file's functions by name, and where each imported name comes from. */
function read(path, root, text) {
  const source = parse(path, text ?? readFileSync(path, 'utf8'));
  const functions = new Map();
  const values = new Map();
  const imports = new Map();
  const note = (name, value) => {
    values.set(name, value);
    if (isFunction(value)) functions.set(name, value);
  };
  const visit = (node) => {
    if (ts.isFunctionDeclaration(node) && node.name) note(node.name.text, node);
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer)
      note(node.name.text, node.initializer);
    if (ts.isImportDeclaration(node) && node.importClause) {
      const from = locate(path, node.moduleSpecifier.text, root);
      const { name, namedBindings } = node.importClause;
      if (name) imports.set(name.text, [from, 'default']);
      if (namedBindings && ts.isNamespaceImport(namedBindings))
        imports.set(namedBindings.name.text, [from, '*']);
      else
        for (const each of namedBindings?.elements ?? [])
          imports.set(each.name.text, [from, (each.propertyName ?? each.name).text]);
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  return { source, functions, values, imports, path };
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

/** The module and function a name stands for, here or behind an import. */
function find(module, name, root, seen = new Set()) {
  if (module.functions.has(name)) return [module, module.functions.get(name)];
  const [path, exported] = module.imports.get(name) ?? [];
  if (!path || seen.has(path)) return null;
  seen.add(path);
  return find(load(path, root), exported, root, seen);
}

/** The constants an expression names. */
const named = (node) => mentioned(node).filter((name) => CONSTANT_NAME.test(name));

class Reading {
  checks = new Set();
  acts = false;
  seen = new Set();
  constructor(root) {
    this.root = root;
  }

  follow(module, fn) {
    if (this.seen.has(fn)) return;
    this.seen.add(fn);
    if (fn.body) this.walk(module, fn.body);
  }

  constant(module, node) {
    if (!node) return false;
    if (ts.isLiteralExpression(node) || node.kind === ts.SyntaxKind.TrueKeyword) return true;
    if (node.kind === ts.SyntaxKind.FalseKeyword || node.kind === ts.SyntaxKind.NullKeyword)
      return true;
    if (ts.isIdentifier(node)) return node.text === 'undefined' || CONSTANT_NAME.test(node.text);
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
    if (
      !(
        ts.isCallExpression(node) &&
        ts.isIdentifier(node.expression) &&
        node.expression.text === 'expect'
      )
    )
      return false;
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
    else {
      const wanted = [...call.arguments];
      const both =
        this.constant(module, actual) && wanted.every((each) => this.constant(module, each));
      // Two named constants held against each other is a cross-check between two tables.
      const fixed = both && new Set([actual, ...wanted].flatMap(named)).size < 2;
      this.checks.add(fixed ? CONSTANT : REAL);
    }
    for (const each of [actual, ...call.arguments]) if (each) this.walk(module, each);
    return true;
  }

  calledFlag(node) {
    return Boolean(node && ts.isPropertyAccessExpression(node) && node.name.text === 'called');
  }

  call(module, node) {
    if (this.matcher(module, node)) return true;
    const callee = node.expression;
    const name = ts.isIdentifier(callee)
      ? callee.text
      : ts.isPropertyAccessExpression(callee)
        ? callee.name.text
        : '';
    // The bare `expect(x)` of a chain `matcher` already read.
    if (ts.isIdentifier(callee) && name === 'expect') return false;
    const found = ts.isIdentifier(callee)
      ? find(module, name, this.root)
      : this.member(module, callee);
    if (found) {
      this.acts = true;
      this.follow(...found);
      return false;
    }
    this.acts = true;
    if (CHECKS.test(name) || QUERIES.test(name)) this.checks.add(REAL);
    if (ts.isPropertyAccessExpression(callee) && ts.isIdentifier(callee.expression)) {
      if (callee.expression.text === 'assert') this.checks.add(REAL);
    }
    return false;
  }

  /** `support.helper()` through a namespace import; any other object's method is not followed. */
  member(module, callee) {
    if (!ts.isPropertyAccessExpression(callee) || !ts.isIdentifier(callee.expression)) return null;
    const [path, exported] = module.imports.get(callee.expression.text) ?? [];
    return path && exported === '*'
      ? find(load(path, this.root), callee.name.text, this.root)
      : null;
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
    const play = found && playOf(found[0], found[1], this.root);
    if (play && (ts.isMethodDeclaration(play) || isFunction(play))) this.follow(found[0], play);
    else this.checks.add(REAL);
  }

  walk(module, node) {
    if (ts.isThrowStatement(node)) this.checks.add(REAL);
    this.borrowed(module, node);
    if (ts.isCallExpression(node)) {
      if (this.call(module, node)) return;
    } else if (ts.isIdentifier(node) && !isNameOfSomething(node)) {
      // A helper handed on without being called, such as to `forEach`.
      const found = find(module, node.text, this.root);
      if (found) this.follow(...found);
    }
    ts.forEachChild(node, (child) => this.walk(module, child));
  }

  pattern() {
    if (!this.checks.size) return 'no-assertion';
    if (this.checks.has(REAL)) return null;
    if (this.checks.has(MOCK)) return 'mock-only';
    return this.acts ? null : 'constants-only';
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

function vitestRows(module, file, root) {
  const rows = [];
  const visit = (node, suites) => {
    if (ts.isCallExpression(node)) {
      const [head, words] = chain(node.expression);
      const [title, body] = [node.arguments[0], node.arguments.at(-1)];
      // `it.each(table)` is the inner call of the one that holds the title.
      const table =
        ['each', 'for'].some((w) => words.includes(w)) && !ts.isCallExpression(node.expression);
      if (head === 'describe' && !table && title) {
        ts.forEachChild(node, (child) => visit(child, [...suites, text(title)]));
        return;
      }
      if (TESTS.has(head) && !table && node.arguments.length > 1 && !words.includes('todo')) {
        const reading = new Reading(root);
        const found = isFunction(body) ? [module, body] : find(module, text(body), root);
        if (found) reading.follow(...found);
        else reading.checks.add(REAL);
        const name = [...suites, text(title)].join(' > ');
        rows.push({
          id: `${file}::${name}`,
          file,
          title: name,
          pattern: reading.pattern(),
          uses: mentioned(node),
        });
        return;
      }
    }
    ts.forEachChild(node, (child) => visit(child, suites));
  };
  visit(module.source, []);
  return rows;
}

/** A story's `play`, following `...Other` and `Other.play`; undefined when it has none. */
function playOf(module, object, root, seen = new Set()) {
  if (!object || seen.has(object)) return undefined;
  seen.add(object);
  if (
    ts.isAsExpression(object) ||
    ts.isSatisfiesExpression(object) ||
    ts.isParenthesizedExpression(object)
  )
    return playOf(module, object.expression, root, seen);
  if (ts.isIdentifier(object)) return playOf(module, module.values.get(object.text), root, seen);
  // A story a function builds may well have one.
  if (!ts.isObjectLiteralExpression(object)) return null;
  let found;
  for (const property of object.properties) {
    if (ts.isSpreadAssignment(property)) {
      const spread = playOf(module, property.expression, root, seen);
      found = spread === undefined ? found : spread;
    } else if (property.name?.getText() === 'play') {
      found = ts.isMethodDeclaration(property) ? property : (property.initializer ?? property.name);
    }
  }
  return found;
}

function storyRows(module, file, root) {
  const exported = [];
  let meta;
  for (const statement of module.source.statements) {
    if (ts.isExportAssignment(statement)) meta = statement.expression;
    if (!ts.getModifiers(statement)?.some((m) => m.kind === ts.SyntaxKind.ExportKeyword)) continue;
    if (ts.isVariableStatement(statement))
      for (const each of statement.declarationList.declarations)
        exported.push([each.name.getText(), each.initializer]);
    if (ts.isFunctionDeclaration(statement) && statement.name)
      exported.push([statement.name.text, statement]);
  }
  const shared = playOf(module, meta, root);
  // `tags: ['!test']` keeps a story out of the run, so it is no test.
  const run = exported.filter(([, value]) => !value?.getText().includes("'!test'"));
  return run.map(([name, value]) => {
    let play = playOf(module, value, root);
    if (play === undefined || (play === null && shared)) play = shared;
    const reading = new Reading(root);
    if (play === undefined) {
      // No play: nothing is asserted about what a reader sees.
    } else if (play === null) reading.checks.add(REAL);
    else if (ts.isMethodDeclaration(play) || isFunction(play)) reading.follow(module, play);
    else if (ts.isPropertyAccessExpression(play) && play.name.text === 'play')
      reading.borrowed(module, play);
    else {
      const found = ts.isIdentifier(play) ? find(module, play.text, root) : null;
      if (found) reading.follow(...found);
      else reading.checks.add(REAL);
    }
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
