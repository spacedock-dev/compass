import { useEffect, useState } from 'react';
import { App } from '../src/App';
import { createRouter } from '../src/router/router';
import { fakeRouterEnvironment } from '../src/router/testing';
import { createShell } from '../src/shell/createShell';
import { createFakeClock, createFakeEnvironment } from '../src/transport/testing';
import { fakeBackend } from '../test/storage_backends';
import { arcadeBoard } from '../test/workmap-fixtures';

export function PlanBoard({
  plan,
  board = arcadeBoard,
  onPlanRead,
}: {
  readonly plan: unknown;
  readonly board?: typeof arcadeBoard;
  readonly onPlanRead?: () => void;
}) {
  const [shell] = useState(() => {
    const history = fakeRouterEnvironment('#n=plan');
    return createShell({
      env: createFakeEnvironment({ clock: createFakeClock() }),
      router: createRouter(history.env),
      provider: () => fakeBackend(),
      events: { addEventListener: () => undefined, removeEventListener: () => undefined },
      search: '',
      doc: null,
      reducedMotion: () => true,
      fetch: async (url) => {
        if (url === '/api/plan') {
          onPlanRead?.();
          return Response.json(plan);
        }
        if (url.startsWith('/api/data')) return Response.json(board);
        return new Response(null, { status: 404 });
      },
    });
  });
  useEffect(
    () => () => {
      shell.runtime.dispose();
      shell.display.dispose();
    },
    [shell],
  );
  return <App shell={shell} />;
}
