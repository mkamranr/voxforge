/**
 * A small parser for CSS custom-property declarations.
 *
 * Exists so the token contrast test can read the same file the browser reads,
 * rather than a TypeScript mirror of it that could drift. It understands only
 * what `tokens.css` and `themes.css` actually contain: flat rule blocks, one
 * level of `@media` nesting, and `var()` references. It is not a CSS parser and
 * should not be pointed at arbitrary stylesheets.
 */

export interface StyleBlock {
  /** Selector text, e.g. `:root` or `[data-theme="light"]`. */
  readonly selector: string;
  /** Enclosing media query, or `null` at top level. */
  readonly media: string | null;
  /** Custom properties declared in this block, without the leading `--`. */
  readonly declarations: ReadonlyMap<string, string>;
}

function stripComments(css: string): string {
  return css.replace(/\/\*[\s\S]*?\*\//g, "");
}

function parseDeclarations(body: string): Map<string, string> {
  const declarations = new Map<string, string>();

  for (const statement of body.split(";")) {
    const separator = statement.indexOf(":");
    if (separator === -1) continue;

    const name = statement.slice(0, separator).trim();
    if (!name.startsWith("--")) continue;

    declarations.set(name.slice(2), statement.slice(separator + 1).trim());
  }

  return declarations;
}

/** Index of the `}` matching the `{` at `open`. */
function findMatchingBrace(css: string, open: number): number {
  let depth = 0;
  for (let index = open; index < css.length; index += 1) {
    if (css[index] === "{") depth += 1;
    else if (css[index] === "}") {
      depth -= 1;
      if (depth === 0) return index;
    }
  }
  throw new Error(`unbalanced braces starting at offset ${String(open)}`);
}

function parseRules(css: string, media: string | null): StyleBlock[] {
  const blocks: StyleBlock[] = [];
  let cursor = 0;

  while (cursor < css.length) {
    const open = css.indexOf("{", cursor);
    if (open === -1) break;

    const prelude = css.slice(cursor, open).trim();
    const close = findMatchingBrace(css, open);
    const body = css.slice(open + 1, close);

    if (prelude.startsWith("@media")) {
      // One level of nesting is all these files use, and all this supports.
      blocks.push(...parseRules(body, prelude.replace(/^@media\s*/, "")));
    } else if (prelude.length > 0) {
      blocks.push({
        selector: prelude,
        media,
        declarations: parseDeclarations(body),
      });
    }

    cursor = close + 1;
  }

  return blocks;
}

/** Parse every rule block that declares custom properties. */
export function parseStyleBlocks(css: string): StyleBlock[] {
  return parseRules(stripComments(css), null);
}

/** Find one block by selector and media query. */
export function findBlock(
  blocks: readonly StyleBlock[],
  selector: string,
  media: string | null = null,
): StyleBlock {
  const found = blocks.find(
    (block) => block.selector === selector && block.media === media,
  );
  if (found === undefined) {
    const available = blocks
      .map((block) => `${block.media ?? "-"} | ${block.selector}`)
      .join("\n  ");
    throw new Error(
      `no block for selector ${selector} (media: ${media ?? "none"}). Found:\n  ${available}`,
    );
  }
  return found;
}

const VAR_PATTERN = /^var\(\s*--([\w-]+)\s*\)$/;

/**
 * Resolve a token to a literal value, following `var()` references.
 *
 * `scopes` are searched in order, so a semantic scope layered over a primitive
 * scope resolves the way the cascade would. Throws on a cycle or a dangling
 * reference; both are token-file bugs that should stop the build rather than
 * produce a confusing downstream failure.
 */
export function resolveToken(
  name: string,
  scopes: readonly ReadonlyMap<string, string>[],
): string {
  const seen = new Set<string>();
  let current = name;

  for (;;) {
    if (seen.has(current)) {
      throw new Error(`cyclic token reference: ${[...seen, current].join(" -> ")}`);
    }
    seen.add(current);

    const scope = scopes.find((candidate) => candidate.has(current));
    if (scope === undefined) {
      throw new Error(`undefined token: --${current}`);
    }

    const value = scope.get(current) ?? "";
    const reference = VAR_PATTERN.exec(value);
    if (reference?.[1] === undefined) return value;

    current = reference[1];
  }
}
