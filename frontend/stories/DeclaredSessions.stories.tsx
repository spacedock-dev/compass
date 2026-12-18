import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, userEvent, waitFor, within } from 'storybook/test';
import { useEffect, useState } from 'react';
import { App } from '../src/App';
import { createRouter } from '../src/router/router';
import { fakeRouterEnvironment } from '../src/router/testing';
import { createShell } from '../src/shell/createShell';
import { createFakeClock, createFakeEnvironment } from '../src/transport/testing';
import { fakeBackend } from '../test/storage_backends';
import fixture from '../test/fixtures/declared-sessions.json';
import { projectStatusBoard } from '../test/project_boards';
import { auditCalm } from './calm.audit';

function Example({
  hash = '#n=sessions',
  childQuestion = false,
  parentQuestion = false,
  childTitle = 'Check build',
  plan = false,
  board,
}: {
  readonly hash?: string;
  readonly childQuestion?: boolean;
  readonly parentQuestion?: boolean;
  readonly childTitle?: string;
  readonly plan?: boolean;
  readonly board?: Record<string, unknown>;
}) {
  const [shell] = useState(() =>
    createShell({
      env: createFakeEnvironment({ clock: createFakeClock() }),
      router: createRouter(fakeRouterEnvironment(hash).env),
      provider: () => fakeBackend(),
      events: { addEventListener: () => undefined, removeEventListener: () => undefined },
      search: '',
      doc: null,
      reducedMotion: () => true,
      fetch: (url) =>
        Promise.resolve(
          new Response(
            JSON.stringify(
              url.startsWith('/api/data')
                ? {
                    ...fixture.payload,
                    ask: childQuestion || parentQuestion,
                    asks: childQuestion
                      ? [{ id: 'q', harness: 'codex', session_id: 'child', question: 'Continue?' }]
                      : parentQuestion
                        ? [
                            {
                              id: 'parent-q',
                              harness: 'claude',
                              session_id: 'parent',
                              question: 'Ship now?',
                            },
                          ]
                        : [],
                    sessions: [
                      ...fixture.payload.sessions.map((one) =>
                        one.sid === 'child'
                          ? {
                              ...one,
                              title: childTitle,
                              ...(plan
                                ? {
                                    spacedock: {
                                      workflows: [
                                        {
                                          workflow: 'Release',
                                          entities: [
                                            { slug: 'alpha', stage: 'build', live: true },
                                            { slug: 'beta', stage: 'plan', live: false },
                                          ],
                                        },
                                      ],
                                    },
                                  }
                                : {}),
                            }
                          : one,
                      ),
                      {
                        harness: 'codex',
                        sid: 'bare',
                        project: 'demo',
                        title: 'No label assigned',
                        state: 'idle',
                      },
                      {
                        harness: 'codex',
                        sid: 'literal',
                        project: 'demo',
                        title: 'Named label',
                        state: 'idle',
                        group: 'No group',
                      },
                      {
                        ...fixture.payload.sessions[0],
                        sid: 'second',
                        title: 'Check docs',
                        ended_at: 1899999999,
                        state: 'idle',
                      },
                    ],
                    ...board,
                  }
                : {},
            ),
            { status: 200 },
          ),
        ),
    }),
  );
  useEffect(
    () => () => {
      shell.runtime.dispose();
      shell.display.dispose();
    },
    [shell],
  );
  return <App shell={shell} />;
}
const meta = { title: 'Sessions/Declared children and groups', component: Example } satisfies Meta<
  typeof Example
>;
export default meta;
type Story = StoryObj<typeof meta>;
const row = (root: HTMLElement, sid: string) =>
  root.querySelector(`[data-next-session="${sid}"]`) as HTMLElement;

export const LinkedChildrenAndWait: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('link', { name: 'Waiting on child "Check build"' });
    const parentStatus = row(canvasElement, 'parent').querySelector('[data-next-row-state]');
    await expect(parentStatus).toHaveTextContent('Waiting on child');
    await expect(parentStatus?.querySelector('svg')).toBeNull();
    await expect(row(canvasElement, 'child')).toHaveAttribute('data-declared-depth', '1');
    const active = [
      ...canvasElement.querySelectorAll('[data-next-operation-group="active"] article'),
    ];
    await expect(active.map((node) => node.getAttribute('data-next-session'))).toEqual([
      'parent',
      'child',
    ]);
    await expect(
      within(row(canvasElement, 'child')).getByRole('link', {
        name: 'Child of Coordinate release',
      }),
    ).toBeVisible();
    await expect(row(canvasElement, 'child')).toHaveTextContent(fixture.expected.child[0] ?? '');
    await userEvent.click(canvas.getByRole('button', { name: 'Filters' }));
    await userEvent.click(canvas.getByRole('button', { name: 'More filters for power users' }));
    const popup = document.querySelector('[data-filter-facet="headless"]') as HTMLElement;
    await userEvent.click(within(popup).getByRole('checkbox', { name: /Interactive or unknown/ }));
    await userEvent.keyboard('{Escape}');
    await waitFor(() => expect(row(canvasElement, 'child')).toBeNull());
    await expect(
      canvas.getByRole('link', { name: 'Waiting on child "Check build"' }),
    ).toBeVisible();
  },
};
export const UnmatchedParentAndOwnGroup: Story = {
  play: async ({ canvasElement }) => {
    await within(canvasElement).findByText('Independent check');
    await expect(row(canvasElement, 'unlinked')).toHaveTextContent(
      'Declared parent is not on the board; not linked.',
    );
    await expect(row(canvasElement, 'unlinked')).not.toHaveAttribute('data-declared-depth');
    await expect(row(canvasElement, 'unlinked')).toHaveTextContent(
      fixture.expected.unlinked[0] ?? '',
    );
    await expect(row(canvasElement, 'unlinked').querySelectorAll('script')).toHaveLength(0);
    await expect(
      within(row(canvasElement, 'unlinked')).queryByRole('link', { name: /Child of/ }),
    ).toBeNull();
  },
};
export const GroupFilterAndGrouping: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByText('Independent check');
    await userEvent.click(canvas.getByRole('button', { name: 'Filters' }));
    await userEvent.click(canvas.getByRole('button', { name: 'More filters for power users' }));
    await userEvent.click(canvas.getByRole('button', { name: 'Group by group' }));
    await expect(canvas.getByRole('heading', { name: 'No group' })).toBeVisible();
    await expect(
      canvas.getAllByRole('heading', {
        name: JSON.stringify(fixture.payload.sessions[0]?.group ?? ''),
      }),
    ).toHaveLength(2);

    const popup = document.querySelector('[data-filter-facet="group"]') as HTMLElement;
    await userEvent.click(within(popup).getByRole('checkbox', { name: /release/ }));
    await userEvent.keyboard('{Escape}');
    await waitFor(() => expect(row(canvasElement, 'unlinked')).toBeNull());
    await expect(row(canvasElement, 'child')).toHaveTextContent('(from parent)');
    await expect(row(canvasElement, 'bare')).toBeNull();
    await expect(canvas.getByRole('button', { name: /Group: "release/ })).toBeVisible();
  },
};
export const ParentPageShowsHelpersApartFromChildren: Story = {
  args: {
    hash: '#n=session:demo:claude:parent',
    board: {
      sessions: fixture.payload.sessions.map((one) =>
        one.sid === 'parent'
          ? { ...one, subagents: [{ name: 'Read release notes', active: true }] }
          : one,
      ),
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const right = within(await canvas.findByRole('region', { name: 'Right now' }));
    const helpers = right.getByRole('list', { name: 'Helpers (1)' });
    await expect(helpers).toHaveTextContent('Read release notes');
    // The helper's tile says Working; the row keeps only its elapsed time beside it.
    await expect(within(helpers).getByRole('img', { name: 'Working' })).toBeVisible();
    await expect(helpers).not.toHaveTextContent('Check build');
    await expect(canvas.getByRole('region', { name: 'Linked children' })).toHaveTextContent(
      'Check build',
    );
  },
};

export const ParentPageNamesChildrenAndTheirState: Story = {
  args: { hash: '#n=session:demo:claude:parent' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const children = await canvas.findByRole('region', { name: 'Linked children' });
    await expect(children).toHaveTextContent('Check build · Working');
    await expect(children).toHaveTextContent('Check docs · Ended');
    await expect(canvasElement.querySelector('[data-next-session-status]')).toBeNull();
    await expect(
      canvas.getByRole('link', { name: 'Waiting on child "Check build"' }),
    ).toBeVisible();
  },
};
export const ChildPageNamesParent: Story = {
  args: { hash: '#n=session:demo:codex:child' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(
      await canvas.findByRole('link', { name: 'Child of Coordinate release' }),
    ).toBeVisible();
    await expect(
      canvas.getByText((_text, node) => node?.textContent === fixture.expected.child[0]),
    ).toBeVisible();
  },
};
export const UnmatchedChildPage: Story = {
  args: { hash: '#n=session:demo:codex:unlinked' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(
      await canvas.findByText('Declared parent is not on the board; not linked.'),
    ).toBeVisible();
    await expect(canvas.queryByRole('link', { name: /Child of/ })).toBeNull();
  },
};

export const FamilyLinksNavigateToTheirNamedSession: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const waiting = await canvas.findByRole('link', { name: 'Waiting on child "Check build"' });
    const browser =
      '__vitest_browser_runner__' in window ? (await import('vitest/browser')).page : null;
    if (browser)
      await browser.getByRole('link', { name: 'Waiting on child "Check build"' }).click();
    else await userEvent.click(waiting);
    await waitFor(() =>
      expect(canvasElement.querySelector('[data-next-session-detail]')).toHaveAttribute(
        'data-next-session-detail',
        'child',
      ),
    );
    await userEvent.click(canvas.getByRole('link', { name: 'Child of Coordinate release' }));
    await waitFor(() =>
      expect(canvasElement.querySelector('[data-next-session-detail]')).toHaveAttribute(
        'data-next-session-detail',
        'parent',
      ),
    );
  },
};

export const ParentPageKeepsAChildsExactQuestion: Story = {
  args: { hash: '#n=session:demo:claude:parent', childQuestion: true },
  play: async ({ canvasElement }) => {
    const children = await within(canvasElement).findByRole('region', { name: 'Linked children' });
    await expect(children).toHaveTextContent('Check build · Waiting on you');
  },
};

export const ParentQuestionOutranksChildWait: Story = {
  args: { parentQuestion: true },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const sessions = within(await canvas.findByRole('region', { name: 'All sessions' }));
    await expect(await sessions.findByText('Ship now?')).toBeVisible();
    const state = row(canvasElement, 'parent').querySelector('[data-next-row-state]');
    await expect(state).toHaveAccessibleName('Waiting on you');
    await expect(state).not.toHaveTextContent('Waiting on child "Check build"');
    await userEvent.click(
      within(row(canvasElement, 'parent')).getByRole('link', {
        name: 'Open session Coordinate release',
      }),
    );
    await waitFor(() =>
      expect(canvasElement.querySelector('[data-next-session-status]')).toHaveTextContent(
        'State: Waiting on you',
      ),
    );
    await expect(canvasElement.querySelector('[data-next-session-status]')).not.toHaveTextContent(
      'Waiting on child',
    );
    await expect(canvas.getAllByText('Ship now?')[0]).toBeVisible();
  },
};

function containedChild(width: number): Story {
  return {
    play: async ({ canvasElement }) => {
      const driver =
        '__vitest_browser_runner__' in window ? (await import('vitest/browser')).page : null;
      const before = { width: window.innerWidth, height: window.innerHeight };
      if (driver) await driver.viewport(width, 800);
      try {
        await within(canvasElement).findAllByRole('link', { name: 'Child of Coordinate release' });
        if (driver) await expect(window.innerWidth).toBe(width);
        const child = row(canvasElement, 'child');
        const list = child.closest('.next-operation-rows') as HTMLElement;
        const bounds = list.getBoundingClientRect();
        const parent = row(canvasElement, 'parent').getBoundingClientRect();
        const nested = child.getBoundingClientRect();
        // Rows span the list card; a child is indented inside its row rather than striped or shifted.
        const start = (sid: string) =>
          (
            row(canvasElement, sid).querySelector('.next-operation-identity') as HTMLElement
          ).getBoundingClientRect().left;
        await expect(start('child')).toBeGreaterThan(start('parent') + 8);
        await expect(nested.left).toBeGreaterThanOrEqual(parent.left);
        await expect(nested.left).toBeGreaterThanOrEqual(bounds.left);
        await expect(nested.right).toBeLessThanOrEqual(bounds.right + 1);
      } finally {
        if (driver) await driver.viewport(before.width, before.height);
      }
    },
  };
}
export const ContainedChildAtDesktop = containedChild(1280);
export const ContainedChildAtMobile = containedChild(400);

export const LiteralNoGroupIsDistinct: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByText('Named label');
    await userEvent.click(canvas.getByRole('button', { name: 'Filters' }));
    await userEvent.click(canvas.getByRole('button', { name: 'More filters for power users' }));
    await userEvent.click(canvas.getByRole('button', { name: 'Group by group' }));
    await expect(canvas.getByRole('heading', { name: '"No group"' })).toBeVisible();
    await expect(canvas.getByRole('heading', { name: 'No group' })).toBeVisible();

    const popup = document.querySelector('[data-filter-facet="group"]') as HTMLElement;
    await userEvent.click(within(popup).getByRole('checkbox', { name: /^"No group"\s*1$/ }));
    await userEvent.keyboard('{Escape}');
    await waitFor(() => expect(row(canvasElement, 'bare')).toBeNull());
    await expect(row(canvasElement, 'literal')).toBeVisible();
    await expect(canvas.getByRole('button', { name: /Group: "No group"/ })).toBeVisible();
  },
};

export const GroupingRemainsVisiblyPressed: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await userEvent.click(await canvas.findByRole('button', { name: 'Filters' }));
    await userEvent.click(canvas.getByRole('button', { name: 'More filters for power users' }));
    const toggle = canvas.getByRole('button', { name: 'Group by group' });
    const driver =
      '__vitest_browser_runner__' in window ? (await import('vitest/browser')).page : null;
    const leave = async () => {
      if (driver) await driver.getByRole('heading', { name: /^Good / }).hover();
      else await userEvent.unhover(toggle);
    };
    const colors = () => {
      const style = getComputedStyle(toggle);
      return [style.borderTopColor, style.backgroundColor, style.color];
    };
    await leave();
    const off = colors();
    await userEvent.click(toggle);
    await leave();
    await expect(toggle).toHaveAttribute('aria-pressed', 'true');
    await waitFor(() => {
      const on = colors();
      for (let i = 0; i < off.length; i++) expect(on[i]).not.toBe(off[i]);
    });
    await userEvent.click(toggle);
    await leave();
    await expect(toggle).toHaveAttribute('aria-pressed', 'false');
    await waitFor(() => expect(colors()).toEqual(off));
  },
};

export const ParentLinkFromSessionsRowUsesPointer: Story = {
  play: async ({ canvasElement }) => {
    await within(canvasElement).findByRole('link', { name: 'Open session Check build' });
    const child = row(canvasElement, 'child');
    const link = within(child).getByRole('link', { name: 'Child of Coordinate release' });
    const driver =
      '__vitest_browser_runner__' in window ? (await import('vitest/browser')).page : null;
    if (driver) await driver.elementLocator(link).click();
    else await userEvent.click(link);
    await waitFor(() =>
      expect(canvasElement.querySelector('[data-next-session-detail]')).toHaveAttribute(
        'data-next-session-detail',
        'parent',
      ),
    );
    await expect(
      within(canvasElement).getByRole('heading', { name: 'Coordinate release' }),
    ).toBeVisible();
  },
};

export const PromptFirstTitleIsAChildWait: Story = {
  args: { childTitle: 'You are verifying a fix round' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const link = await canvas.findByRole('link', {
      name: 'Waiting on child "You are verifying a fix round"',
    });
    const state = row(canvasElement, 'parent').querySelector('[data-next-row-state]');
    await expect(state?.textContent).toBe('Waiting on child "You are verifying a fix round"');
    await expect(state).not.toHaveTextContent(/Waiting on you/i);
    await expect(link).toBeVisible();
    await userEvent.click(
      within(row(canvasElement, 'parent')).getByRole('link', {
        name: 'Open session Coordinate release',
      }),
    );
    await waitFor(() =>
      expect(canvasElement.querySelector('[data-next-session-status]')).toBeNull(),
    );
    await expect(
      canvas.getByRole('link', { name: 'Waiting on child "You are verifying a fix round"' }),
    ).toBeVisible();
  },
};

export const ProjectChildWait: Story = {
  args: { hash: '#n=project:demo' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const sessions = within(await canvas.findByRole('region', { name: 'Sessions' }));
    const parent = within(sessions.getByRole('link', { name: /Coordinate release/ }));
    await expect(parent.getByText('Waiting on child "Check build"')).toBeVisible();
    // The parent is itself working, so its tile is the Working one (owner, 2026-11-24).
    await expect(parent.getByRole('img', { name: 'Working' })).toBeVisible();
  },
};

export const ProjectsQuietRollup: Story = {
  args: { hash: '#n=projects', board: projectStatusBoard },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(await canvas.findByRole('img', { name: '1 quiet' })).toBeVisible();
    await expect(canvas.queryByRole('img', { name: '2 quiet' })).toBeNull();
    await expect(canvas.getByText('3 sessions')).toBeVisible();
  },
};

export const AttentionQuietCoverage: Story = {
  args: { hash: '#n=attention', board: projectStatusBoard },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await userEvent.click(await canvas.findByRole('button', { name: "What Compass can't see" }));
    await waitFor(() => expect(canvas.getByText('1 with limited state evidence.')).toBeVisible());
    await expect(canvas.getByRole('status', { name: 'Working sessions' })).toHaveTextContent(
      '1 session working',
    );
    await expect(canvas.queryByRole('heading', { name: /^Ready to wrap up/ })).toBeNull();
  },
};

export const ProjectDisplayedStateRollup: Story = {
  args: {
    hash: '#n=projects',
    board: {
      ...fixture.payload,
      ask: true,
      asks: [{ id: 'q', harness: 'claude', session_id: 'stopped', question: 'Review the result?' }],
      sessions: [
        ...fixture.payload.sessions,
        {
          sid: 'stopped',
          title: 'Review the result',
          project: 'demo',
          harness: 'claude',
          state: 'idle',
          finished_at: fixture.payload.generated - 10,
        },
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const project = await canvas.findByRole('link', { name: /demo/ });
    await expect(within(project).getByRole('img', { name: '1 waiting on you' })).toBeVisible();
    await expect(within(project).getByRole('img', { name: '1 working' })).toBeVisible();
    await expect(within(project).getByText('4 sessions')).toBeVisible();
    await userEvent.click(project);
    const sessions = within(await canvas.findByRole('region', { name: 'Sessions' }));
    const parent = within(sessions.getByRole('link', { name: /Coordinate release/ }));
    await expect(parent.getByText('Waiting on child "Check build"')).toBeVisible();
    await expect(parent.getAllByRole('img').map((tile) => tile.getAttribute('aria-label'))).toEqual(
      ['Working'],
    );
  },
};

export const PlanEntityStatus: Story = {
  args: { hash: '#n=project:demo', plan: true },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await userEvent.click(await canvas.findByRole('button', { name: 'Show technical details' }));
    const plan = canvas.getByRole('button', { name: 'Show project plan' });
    await waitFor(() => expect(plan).toBeVisible());
    await userEvent.click(plan);
    for (const [slug, state] of [
      ['alpha', 'Live'],
      ['beta', 'Pending'],
    ]) {
      const entity = canvasElement.querySelector(`[data-next-plan-entity="${slug}"]`);
      await waitFor(() => expect(entity).toBeVisible());
      await expect(entity).toHaveTextContent(state ?? '');
      await expect(entity?.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
    }
  },
};

export const PublishedGroupAndRelationshipNames: Story = {
  args: {
    board: {
      sessions: fixture.payload.sessions.map((one) => {
        if (one.sid === 'parent')
          return { ...one, title: 'Coordinate release [8]', group: 'release [9]' };
        if (one.sid === 'child') return { ...one, title: 'Check build [10]', group: 'release [9]' };
        return one;
      }),
    },
  },
  play: async ({ canvas, canvasElement }) => {
    const parent = await canvas.findByRole('link', { name: 'Child of Coordinate release [8]' });
    await expect(parent).toBeVisible();
    await expect(
      canvas.getByRole('link', { name: 'Waiting on child "Check build [10]"' }),
    ).toBeVisible();
    await userEvent.click(canvas.getByRole('button', { name: 'Filters' }));
    await userEvent.click(canvas.getByRole('button', { name: 'More filters for power users' }));
    await userEvent.click(canvas.getByRole('button', { name: 'Group by group' }));
    await expect(canvas.getAllByRole('heading', { name: '"release [9]"' })[0]).toBeVisible();
    const group = canvas.getByRole('checkbox', { name: /^"release \[9\]"/ });
    await waitFor(() => expect(auditCalm(canvasElement)).toEqual([]));
    await userEvent.click(group);
    await expect(
      canvas.getByRole('button', { name: /Remove Group: "release \[9\]"/ }),
    ).toBeVisible();
    await waitFor(() => expect(auditCalm(canvasElement)).toEqual([]));

    const currentParent = canvas.getByRole('link', { name: 'Child of Coordinate release [8]' });
    const prefix = currentParent.firstChild;
    if (!(prefix instanceof Text)) throw new Error('The relationship has no Compass prefix');
    const words = prefix.data;
    prefix.data = 'Child of [12] ';
    try {
      await expect(currentParent).toHaveTextContent('Child of [12] Coordinate release [8]');
      await expect(auditCalm(canvasElement)).toContainEqual(
        expect.stringMatching(/citation.*Child of \[12\]/),
      );
    } finally {
      prefix.data = words;
    }
  },
};

export const ReaderSeesAnIdleChildWithoutAFinishedTurn: Story = {
  args: {
    hash: '#n=session:demo:claude:parent',
    board: {
      sessions: fixture.payload.sessions.map((one) =>
        one.sid === 'child' ? { ...one, state: 'idle', active: false, finished_at: null } : one,
      ),
    },
  },
  play: async ({ canvasElement }) => {
    const children = await within(canvasElement).findByRole('region', { name: 'Linked children' });
    await expect(children).toHaveTextContent('Check build · Idle, no finished turn seen');
  },
};
