import { checkoutAge, checkoutEntries } from '../observed/checkout';
import type { BoardSnapshot } from '../store/board';
import { observedFor } from '../observed/select';
import { sessionKey, sessionState, sessionStop, type ObservedSession } from '../observed';
import { asPayload, payloadSessionRows, type Row } from '../observed/values';
import { stopRecord } from '../observed/landing';
import { measuredLocation } from '../observed/location';
import { attentionModel, type AttentionModel, type Signal, type Subject } from './model';
import { SHARED_LABEL, sessionReason, type SessionReason } from './reasons';
import { kindLabel } from './text';

const byBody = new WeakMap<object, AttentionModel>();

/* The model of the accepted body, computed once per body: a subscriber that selects it gets the same
   object back until the data is replaced, which `useSyncExternalStore` needs, and a poll that changed
   nothing costs nothing. Null before the first board, so "nothing has arrived" is never read as an empty
   queue. */
export function attentionFor(body: object | null): AttentionModel | null {
  if (!body) return null;
  let cached = byBody.get(body);
  if (!cached) {
    cached = attentionModel(body);
    byBody.set(body, cached);
  }
  return cached;
}

export function selectAttention(snapshot: BoardSnapshot): AttentionModel | null {
  return attentionFor(snapshot.data);
}

export interface AttentionSelection {
  readonly waitingOnYou: readonly ObservedSession[];
  readonly worthALook: ReadonlyMap<ObservedSession, string>;
  /** Why each session in `worthALook` is there, by `sessionKey`. The first is the one that lists it. */
  readonly reasons: ReadonlyMap<string, readonly SessionReason[]>;
  readonly worthALookNotices: readonly Subject[];
  readonly readyToWrapUp: readonly ObservedSession[];
  readonly working: readonly ObservedSession[];
  readonly quiet: readonly ObservedSession[];
  readonly ended: readonly ObservedSession[];
  readonly sessionCount: number;
  readonly limitedStateCount: number;
  readonly offCountRisks: readonly Subject[];
  /** A published collection can have independently measured notices even if every session read fails. */
  readonly counts: {
    readonly waitingOnYou: number;
    readonly worthALook: number;
    readonly readyToWrapUp: number;
    readonly working: number;
    readonly badge: number;
  } | null;
}

const selectionByBody = new WeakMap<object, AttentionSelection>();

export function dirtyEndReason(source: Row, generated: number | null): string {
  const entries = checkoutEntries(source);
  const count = entries ? ` (${entries})` : '';
  return `Ended with uncommitted work${count}${checkoutAge(source, generated)}`;
}

function sessionRiskReason(signal: Signal, source: Row, ended: boolean): string | undefined {
  switch (signal.kind) {
    case 'loop':
    case 'quiet-launch':
      return kindLabel(signal.kind);
    case 'long-turn':
      return ended ? undefined : kindLabel(signal.kind);
    case 'attribution': {
      if (ended) return undefined;
      const stop = sessionStop(source);
      if (stop?.kind === 'hook')
        return 'A stop was recorded while the session still reported activity';
      if (stop?.kind === 'transcript')
        return `Git state was reported without a stop hook. A turn stop appears in ${stopRecord(source)}`;
      return 'Git state was reported without a recorded stop';
    }
  }
}

function buildSelection(body: object, payload: Row, model: AttentionModel): AttentionSelection {
  const observed = observedFor(body);
  const sources = payloadSessionRows(payload);
  const sourceByRow = new Map(observed.sessions.map((row, index) => [row, sources[index]]));
  const byIdentity = new Map<string, ObservedSession[]>();
  for (const row of [...observed.active, ...observed.history]) {
    const key = sessionKey(row);
    const copies = byIdentity.get(key);
    if (copies) copies.push(row);
    else byIdentity.set(key, [row]);
  }
  const sessionSignals = new Map<ObservedSession, { label: string; signal: Signal }[]>();
  // The legacy queue can move a signal onto a waiting subject. Its source index still names the row
  // that carried the evidence. Use that occurrence before applying this selector's waiting rule.
  for (const subject of [...model.risk, ...model.needs]) {
    if (subject.kind !== 'session') continue;
    const ended = byIdentity.get(subject.key)?.some((row) => row.isEnded) ?? false;
    for (const signal of subject.signals) {
      const row = observed.sessions[signal.sourceIndex];
      const source = sources[signal.sourceIndex];
      if (!row || !source) continue;
      const label = sessionRiskReason(signal, source, ended);
      if (!label) continue;
      const held = sessionSignals.get(row);
      if (held) held.push({ label, signal });
      else sessionSignals.set(row, [{ label, signal }]);
    }
  }

  const sharedLabelMembers = new Set<Row>();
  const sharedWarnings = new Map<Row, string>();
  const worthALookNotices: Subject[] = [];
  const offCountRisks =
    payload['ask'] === true ? model.needs.filter((subject) => !subject.session) : [];
  for (const subject of model.risk) {
    if (subject.kind === 'quota') {
      // Quota windows have harness/scope evidence and no exact session owner.
      worthALookNotices.push(subject);
      continue;
    }
    if (subject.primaryKind === 'checkout') {
      offCountRisks.push(subject);
      continue;
    }
    if (subject.primaryKind === 'collision') {
      const members = subject.sessions.filter(measuredLocation);
      const locations = members.map(measuredLocation);
      if (new Set(locations).size < 2) {
        offCountRisks.push(subject);
        continue;
      }
      for (const member of members) {
        sharedLabelMembers.add(member);
        sharedWarnings.set(member, String(subject.signals[0]?.detail.text ?? ''));
      }
    }
  }

  const waitingOnYou: ObservedSession[] = [];
  const worthALook = new Map<ObservedSession, string>();
  const readyToWrapUp: ObservedSession[] = [];
  const working: ObservedSession[] = [];
  const quiet: ObservedSession[] = [];
  const ended: ObservedSession[] = [];
  const reasons = new Map<string, readonly SessionReason[]>();
  let limitedStateCount = 0;
  /* Every reason the session carries, led by the one that lists it, so its page can say them all. */
  const listed = (row: ObservedSession, label: string, copies: readonly ObservedSession[]) => {
    worthALook.set(row, label);
    const found: SessionReason[] = [];
    const add = (reason: SessionReason) => {
      if (!found.some(({ kind }) => kind === reason.kind)) found.push(reason);
    };
    const reasonFor = (
      kind: string,
      from: ObservedSession,
      risk?: { label: string; signal: Signal },
    ) => {
      const source = sourceByRow.get(from) ?? {};
      return sessionReason(kind, {
        row: from,
        source,
        label: risk?.label ?? '',
        signal: risk?.signal,
        warning: sharedWarnings.get(source) ?? '',
        generated: model.generated,
      });
    };
    for (const copy of copies) {
      if (copy.isEnded && sourceByRow.get(copy)?.['dirty'] === true)
        add(reasonFor('end-dirty', copy));
    }
    for (const copy of copies) {
      for (const risk of sessionSignals.get(copy) ?? [])
        add(reasonFor(risk.signal.kind, copy, risk));
    }
    for (const copy of copies) {
      if (sharedWarnings.has(sourceByRow.get(copy) ?? {})) add(reasonFor('collision', copy));
    }
    // A stop with uncommitted work lists nothing by itself; a listed row still says what is left there.
    for (const copy of copies) {
      if (!copy.isEnded && copy.outcomeKnown && sourceByRow.get(copy)?.['dirty'] === true)
        add(reasonFor('stop-dirty', copy));
    }
    reasons.set(sessionKey(row), found);
  };
  for (const copies of byIdentity.values()) {
    const wait = copies.find((row) => row.isNeeds || row.askKnown);
    const row = wait ?? copies[0];
    if (!row) continue;
    const state = sessionState(row);
    if (state === 'Working') working.push(row);
    if (state === 'Quiet') quiet.push(row);
    if (state === 'Ended') ended.push(row);
    if (state === 'Waiting on child' || state === 'State not published') limitedStateCount += 1;
    if (wait) {
      waitingOnYou.push(wait);
      continue;
    }

    const dirty = copies.find((row) => row.isEnded && sourceByRow.get(row)?.['dirty'] === true);
    const dirtySource = dirty && sourceByRow.get(dirty);
    if (dirty && dirtySource) {
      listed(dirty, dirtyEndReason(dirtySource, model.generated), copies);
      continue;
    }
    const risky = copies.find((row) => sessionSignals.has(row));
    const reason = risky && sessionSignals.get(risky)?.[0]?.label;
    if (risky && reason) {
      listed(risky, reason, copies);
      continue;
    }
    const shared = copies.find((row) => {
      const source = sourceByRow.get(row);
      return source && sharedLabelMembers.has(source);
    });
    if (shared) {
      listed(shared, SHARED_LABEL, copies);
      continue;
    }
    const clean = copies.find((row) => row.isEnded && sourceByRow.get(row)?.['dirty'] === false);
    if (clean) readyToWrapUp.push(clean);
  }
  const { discovered, failed } = model.coverage.gates;
  const unavailable = model.sessionCount === 0 && failed > 0 && failed === discovered;
  return {
    waitingOnYou,
    worthALook,
    reasons,
    worthALookNotices,
    readyToWrapUp,
    working,
    quiet,
    ended,
    sessionCount: byIdentity.size,
    limitedStateCount,
    offCountRisks,
    counts: unavailable
      ? null
      : {
          waitingOnYou: waitingOnYou.length,
          worthALook: worthALook.size,
          readyToWrapUp: readyToWrapUp.length,
          working: working.length,
          badge: waitingOnYou.length + worthALook.size,
        },
  };
}

export function attentionSelectionFor(body: object | null): AttentionSelection | null {
  if (!body) return null;
  const cached = selectionByBody.get(body);
  if (cached) return cached;
  const payload = asPayload(body);
  if (!Array.isArray(payload['sessions'])) return null;
  const model = attentionFor(body);
  if (!model) return null;
  const selection = buildSelection(body, payload, model);
  selectionByBody.set(body, selection);
  return selection;
}

export function selectAttentionSelection(snapshot: BoardSnapshot): AttentionSelection | null {
  return attentionSelectionFor(snapshot.data);
}
