import { existsSync, readFileSync } from 'node:fs';
import { expect, it } from 'vitest';
import { HELP_DOCS, docUrl } from './docUrl';

it('pins a guide to the release the server reports', () => {
  expect(docUrl('docs/how-to/17-work-map.md', '3.6.0')).toBe(
    'https://github.com/spacedock-dev/compass/blob/v3.6.0/docs/how-to/17-work-map.md',
  );
});

it('falls back to main when the server reports no release or something else', () => {
  for (const version of [undefined, null, '', 'dev', '3.6', '3.6.0-rc1'])
    expect(docUrl('example/page.md', version)).toBe(
      'https://github.com/spacedock-dev/compass/blob/main/example/page.md',
    );
});

it('links only files and headings that exist, never SKILL.md', () => {
  for (const { path } of Object.values(HELP_DOCS)) {
    const [file, anchor] = path.split('#');
    expect(existsSync(file ?? ''), path).toBe(true);
    expect(path).not.toContain('SKILL.md');
    if (anchor === undefined) continue;
    const slugs = readFileSync(file ?? '', 'utf8')
      .split('\n')
      .filter((line) => /^#{1,6} /.test(line))
      .map((line) =>
        line
          .replace(/^#+ /, '')
          .toLowerCase()
          .replace(/[^\w\- ]/g, '')
          .replace(/ /g, '-'),
      );
    expect(slugs, path).toContain(anchor);
  }
});
