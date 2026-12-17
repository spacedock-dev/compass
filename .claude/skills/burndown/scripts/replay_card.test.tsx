/* The burndown replay's card renderer. replay.py copies it into an archived Compass tree at
   frontend/src/sessions/ and runs it under the Vitest dom project, once per session. It mounts the
   board's own App on the session's page with a fetch that serves only answers captured to disk:
   every request but a GET is refused here, so the page can never start a summary or a check, and
   an unknown route answers 404. Nothing reaches a server. CARD_NOW pins the clock. */
import { act, render } from '@testing-library/react';
import { StrictMode } from 'react';
import { readFileSync, writeFileSync } from 'node:fs';
import { it } from 'vitest';
import type { FetchLike } from '../api/client';
import { fakeBackend } from '../../test/storage_backends';
import { createRouter } from '../router/router';
import { fakeRouterEnvironment } from '../router/testing';
import { App } from '../App';
import { createShell } from '../shell/createShell';
import { flush } from '../shell/testing';
import { createFakeClock, createFakeEnvironment } from '../transport/testing';

const DIR = process.env['CARD_DIR'] ?? '';
const SID = process.env['CARD_SID'] ?? '';
const OUT = process.env['CARD_OUT'] ?? '';
const index: Record<string, string> = JSON.parse(readFileSync(`${DIR}/index.json`, 'utf8'));

// CARD_NOW pins the board's own `generated` time too, so relative words ("Checked 1 minute ago") compare across
// re-renders of the same stored readings. Only the board's clock moves; no reading or fact changes.
function pinned(url: string, body: string): string {
  const now = Number(process.env['CARD_NOW'] || 0);
  if (!now || (url.split('?')[0] ?? url) !== '/api/data') return body;
  const parsed = JSON.parse(body);
  parsed.generated = now;
  return JSON.stringify(parsed);
}

function answer(url: string): string | null {
  const raw = rawAnswer(url);
  return raw === null ? null : pinned(url, raw);
}

function rawAnswer(url: string): string | null {
  if (index[url]) return readFileSync(`${DIR}/${index[url]}`, 'utf8');
  const path = url.split('?')[0] ?? url;
  const key = Object.keys(index).find((k) => k === path || (k.endsWith('*') && url.startsWith(k.slice(0, -1))));
  return key ? readFileSync(`${DIR}/${index[key]}`, 'utf8') : null;
}

function text(el: Element | null): string {
  if (!el) return '';
  const blocks: string[] = [];
  const walk = (node: Node) => {
    if (node.nodeType === 3) { blocks.push(node.textContent ?? ''); return; }
    if (!(node instanceof Element)) return;
    if (node.getAttribute('hidden') !== null || node.getAttribute('aria-hidden') === 'true') return;
    const block = /^(P|DIV|LI|H[1-6]|SECTION|HEADER|FOOTER|DT|DD|TR|UL|OL|BUTTON|SUMMARY)$/.test(node.tagName);
    if (block) blocks.push('\n');
    node.childNodes.forEach(walk);
    if (block) blocks.push('\n');
  };
  walk(el);
  return blocks.join('').replace(/[ \t]+/g, ' ').replace(/\n\s*\n+/g, '\n').trim();
}

it(`renders the board card for ${SID}`, async () => {
  const requests: string[] = [];
  const data = JSON.parse(answer('/api/data') ?? 'null');
  const row = (data?.sessions ?? []).find((s: { sid: string }) => s.sid === SID || s.sid.startsWith(SID));
  if (!row) throw new Error(`session ${SID} not in captured /api/data`);
  const project = encodeURIComponent(String(row.project_key ?? row.project ?? ''));
  const history = fakeRouterEnvironment(`#n=session:${encodeURIComponent(String(row.project ?? ''))}:${row.harness}:${row.sid}`);
  const router = createRouter(history.env);
  // The page's clock reads the capture's own time, so "ago" and freshness read as they did on the board.
  const clock = createFakeClock(Math.round(Number(process.env['CARD_NOW'] || data?.generated || 0) * 1000));
  const env = createFakeEnvironment({ clock, streamSupported: true });
  let revision = 1;
  const fetch: FetchLike = (url, init) => {
    const method = init?.method ?? 'GET';
    const body = answer(url);
    requests.push(`${method} ${url} -> ${method !== 'GET' ? 'refused' : body === null ? '404' : '200'}`);
    if (method !== 'GET' || body === null) return Promise.resolve(new Response('not captured', { status: 404 }));
    revision += 1;
    return Promise.resolve(new Response(body, { status: 200, headers: { 'X-Compass-Revision': `7.${String(revision)}` } }));
  };
  const shell = createShell({
    env, router, fetch,
    provider: () => fakeBackend(),
    events: { addEventListener: () => undefined, removeEventListener: () => undefined },
    search: '', doc: null,
    host: { reload: () => undefined, streamSupported: true },
    reducedMotion: () => false,
    clipboard: () => ({ writeText: () => Promise.resolve() }),
  });
  render(<StrictMode><App shell={shell} /></StrictMode>);
  for (let i = 0; i < 8; i += 1) await act(async () => void (await flush()));
  // The card is the first block of the session page's left column: the DriftSlot holding "Is it on track?".
  const column = document.querySelector('.next-session-column');
  const heading = Array.from(document.querySelectorAll('h2, h3, h4')).find((h) => h.textContent?.includes('Is it on track?'));
  const progress = heading?.closest('section') ?? column?.firstElementChild ?? null;
  const result = {
    sid: row.sid, project,
    pill: text(document.querySelector('[data-next-drift-pill]')),
    card: text(progress),
    // Everything under the card, collapsed disclosures included (what a reader sees after expanding them).
    cardRaw: (progress?.textContent ?? '').replace(/\s+/g, ' ').trim(),
    word: text(document.querySelector('[data-next-session-progress]')),
    header: text(document.querySelector('.next-session-detail-header')),
    requests,
  };
  if (OUT) writeFileSync(OUT, JSON.stringify(result, null, 1));
  console.log(JSON.stringify(result, null, 1));
});
