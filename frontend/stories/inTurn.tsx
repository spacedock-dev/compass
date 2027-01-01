/* One story that shows several states of a page one at a time. Each state is a story object that is not
   exported: its own render and `play` run unchanged, and the audits `.storybook/vitest.setup.ts` makes
   after a story run after every state, which would otherwise see only the last. The buttons under the page
   let a person look at any state in the explorer. */
import type { StoryContext, StoryObj } from '@storybook/react-vite';
import { useLayoutEffect, useState, type ComponentType, type ReactNode } from 'react';
import { flushSync } from 'react-dom';
import { expect, userEvent, within } from 'storybook/test';
import budget from '../first-layer-budget.json';
import { Button } from '../src/ui/button';
import { boardCopyViolations } from '../test/firstLayer';
import { auditContrast, formatFailures, settled, unexpectedlyUnmeasured } from './a11y.audit';
import { auditCalm } from './calm.audit';

// biome-ignore lint/suspicious/noExplicitAny: the files joined here have different args and story types
type Any = any;

const SURFACES =
  '[data-next-view-body="sessions"], [data-next-session-detail], [data-next-view-body="help"], [data-next-view-body="projects"], [data-next-view-body="project"], [data-next-view-body="plan"], [data-sample-invite]';

async function audit(id: string) {
  await settled();
  const report = auditContrast(document.body);
  await expect(report.failures, formatFailures(report)).toEqual([]);
  await expect(unexpectedlyUnmeasured(report)).toEqual([]);
  if (!budget.stories.includes(id)) await expect(auditCalm(document.body)).toEqual([]);
  for (const surface of document.querySelectorAll(SURFACES))
    await expect(boardCopyViolations(surface)).toEqual([]);
}

/* A state whose `play` mounts its own page draws nothing until it does, as Storybook does for a story. */
const mountsItself = (story: StoryObj<Any> | undefined) => /\bmount\b/.test(String(story?.play));
let mountShown: (page: ReactNode) => void = () => undefined;

function Turns({
  names,
  show,
}: {
  readonly names: readonly string[];
  readonly show: (name: string) => ReactNode;
}) {
  const [[name, turn], setShown] = useState<readonly [string, number]>([names[0] ?? '', 0]);
  const [mounted, setMounted] = useState<readonly [number, ReactNode]>([-1, null]);
  useLayoutEffect(() => {
    mountShown = (page) => flushSync(() => setMounted([turn, page]));
  }, [turn]);
  return (
    <>
      <div key={`${name} ${String(turn)}`} data-turn={name}>
        {mounted[0] === turn ? mounted[1] : show(name)}
      </div>
      <nav
        aria-label="States in this story"
        data-turns
        style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginTop: 24 }}
      >
        {names.map((each) => (
          <Button
            key={each}
            emphasis="secondary"
            aria-pressed={each === name}
            onClick={() => setShown(([, before]) => [each, before + 1])}
          >
            {`Show ${each}`}
          </Button>
        ))}
      </nav>
    </>
  );
}

export function inTurn(meta: object, states: Readonly<Record<string, object>>): Any {
  const page = meta as { readonly component?: ComponentType<Any>; readonly render?: Any };
  const cases = states as Readonly<Record<string, StoryObj<Any>>>;
  const argsOf = (name: string, args: Any) => ({ ...args, ...cases[name]?.args });
  return {
    render: (args: Any, context: Any) => (
      <Turns
        names={Object.keys(cases)}
        show={(name) => {
          if (mountsItself(cases[name])) return null;
          const own = argsOf(name, args);
          const render = cases[name]?.render ?? page.render;
          if (render) return render(own as Any, { ...context, args: own } as Any);
          const Component = page.component as ComponentType<Any>;
          return <Component {...own} />;
        }}
      />
    ),
    play: async (context: StoryContext<Any>) => {
      const whole = within(context.canvasElement);
      for (const [name, story] of Object.entries(cases)) {
        await context.step(name, async () => {
          const args = argsOf(name, context.args);
          // A spy shared through the meta's args must not carry the calls of the state before.
          for (const value of Object.values(args))
            (value as { mockClear?: () => void } | undefined)?.mockClear?.();
          await userEvent.click(whole.getByRole('button', { name: `Show ${name}` }));
          const shown = context.canvasElement.querySelector<HTMLElement>(`[data-turn="${name}"]`);
          if (!shown) throw new Error(`The state "${name}" is not shown`);
          const mount = async (page: ReactNode) => mountShown(page);
          await story.play?.({
            ...context,
            args,
            canvasElement: shown,
            canvas: within(shown),
            mount: mount as Any,
          });
          await audit(context.id);
        });
      }
    },
  };
}
