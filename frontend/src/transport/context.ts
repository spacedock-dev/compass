import { nextFiniteNumber } from '../api/bootstrap';
import type { ApiClient } from '../api/client';
import { compatSessKey, contextKey } from '../api/identity';
import type { ApiFailure, SessionIdentity } from '../api/types';
import type { BoardStore, DataFailure } from '../store/board';
import { isRecord } from '../observed';
import { contextHoldProofs } from '../store/codexHolds';
import { selectObserverOff } from '../store/selectors';
import type { TransportStorage } from './ports';

export interface ContextScope {
  /** The stable project key, never a label assumed unique. */
  readonly projectKey: string;
  /** The exact focused session, or null for the project-wide read. */
  readonly focus: SessionIdentity | null;
}

export interface ContextLoaderDeps {
  readonly client: Pick<ApiClient, 'getProjectContext'>;
  readonly store: BoardStore;
  /** Read only for a stored decline, which the upgrade keeps: see `requestObserverSummary`. */
  readonly storage: Pick<TransportStorage, 'observerConsent'>;
}

function failureOf(result: ApiFailure): DataFailure | null {
  switch (result.kind) {
    case 'http-error':
      return { kind: 'http-error', status: result.status };
    case 'malformed':
      return { kind: 'malformed', status: result.status };
    case 'network-error':
      return { kind: 'network-error' };
    case 'aborted':
      return null;
  }
}

/* Passive reads are source reading and spend nothing. The summary request is
   the one explicit action here: it needs an enabled offer and
   a published disclosure, and it never runs from a load, a reconnect or a
   disposal. A failed read keeps the previous data beside the new error rather
   than replacing it, which is why an entry carries both. */
export function createContextLoader(deps: ContextLoaderDeps) {
  const { client, store, storage } = deps;
  const passive = new Map<string, object>();
  const observerRequests = new Set<string>();
  const controllers = new Set<AbortController>();
  let disposed = false;

  function controller(): AbortController {
    const owned = new AbortController();
    controllers.add(owned);
    return owned;
  }

  return {
    load(scope: ContextScope): void {
      const data = store.getSnapshot().data;
      if (disposed || !data) return;
      const key = contextKey(scope.projectKey, scope.focus);
      if (observerRequests.has(key)) return;
      const revision = nextFiniteNumber(data.generated);
      const settled = store.getSnapshot().contexts.get(key);
      if (passive.has(key) || (settled && settled.revision >= revision)) return;
      const token = {};
      passive.set(key, token);
      const owned = controller();
      void client
        .getProjectContext({
          project: scope.projectKey,
          ...(scope.focus ? { session: compatSessKey(scope.focus) } : {}),
          signal: owned.signal,
        })
        .then((result) => {
          controllers.delete(owned);
          if (disposed || passive.get(key) !== token) return;
          passive.delete(key);
          if (result.kind === 'ok') {
            const versions = contextHoldProofs(data, result.body);
            store.setContext(key, {
              data: result.body,
              revision,
              error: null,
              ...(versions.size ? { holdVersions: versions } : {}),
            });
            return;
          }
          const error = failureOf(result);
          if (error)
            store.setContext(key, { ...settled, data: settled?.data ?? null, revision, error });
        });
    },

    async requestObserverSummary(scope: ContextScope): Promise<void> {
      const { focus } = scope;
      const key = contextKey(scope.projectKey, focus);
      const model = store.getSnapshot().contexts.get(key)?.data?.observer_model;
      if (
        disposed ||
        !focus ||
        selectObserverOff(store.getSnapshot(), key, focus) ||
        /* A summary off this browser stored before the widening is kept: the upgrade opts nobody back in.
           [The widening](../../../docs/design-session-summary.md#the-widening-opt-out-with-a-notice-for-every-call-a-reader-starts) */
        storage.observerConsent() === 'declined' ||
        model?.enabled !== true ||
        !model.disclosure ||
        observerRequests.has(key)
      ) {
        return;
      }
      observerRequests.add(key);
      store.setObserverRequest(key, true);
      // A passive read started before this explicit refresh must not replace its result.
      passive.delete(key);
      const owned = controller();
      const data = store.getSnapshot().data;
      try {
        const pauseId =
          data?.reading?.pause_id ??
          (isRecord(data?.summaries) ? data.summaries['pause_id'] : null);
        const result = await client.getProjectContext({
          project: scope.projectKey,
          session: compatSessKey(focus),
          refresh: true,
          ...(typeof pauseId === 'string' ? { pauseId } : {}),
          observerModel: true,
          signal: owned.signal,
        });
        if (disposed || result.kind === 'aborted') return;
        if (result.kind === 'ok') {
          const versions = contextHoldProofs(data, result.body);
          store.setContext(key, {
            data: result.body,
            revision: nextFiniteNumber(data?.generated),
            error: null,
            ...(versions.size ? { holdVersions: versions } : {}),
          });
          store.setObserverNotice(key, result.body.observer_model?.notice ?? null);
          store.setObserverState(key, 'ready');
        } else if (
          result.kind === 'http-error' &&
          isRecord(result.body) &&
          ((result.status === 503 && result.body['reason'] === 'store-unavailable') ||
            (result.status === 409 &&
              (result.body['reason'] === 'stopped-by-pause' ||
                result.body['reason'] === 'unstopped-after-pause')))
        ) {
          store.setObserverNotice(key, null);
          store.setObserverState(key, result.body['reason']);
        } else {
          store.setObserverState(key, 'error');
        }
      } finally {
        controllers.delete(owned);
        observerRequests.delete(key);
        store.setObserverRequest(key, false);
      }
    },

    dispose(): void {
      disposed = true;
      for (const owned of controllers) owned.abort();
      controllers.clear();
      passive.clear();
    },
  };
}

export type ContextLoader = ReturnType<typeof createContextLoader>;
