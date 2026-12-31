/* The observed model: what the board says about its sessions, as facts that each know whether they were
   measured. The legacy page's `next-observed.js`, ported and held to it by the differential test. Views
   read it; nothing here fetches, reads the clock or touches the DOM. */
export {
  observeCapacity,
  type BoardRisk,
  type CapacitySublimit,
  type CapacityWindow,
} from './capacity';
export {
  delegatedWork,
  finishedRunAt,
  goalOf,
  landingOf,
  readHint,
  READING_TURN_STOP_HARNESSES,
  RECORDED_STOP_HARNESSES,
  sessionStop,
  type DelegatedWork,
  type EndKind,
  type Goal,
  type Landing,
  type SessionStop,
} from './landing';
export {
  observe,
  type Coverage,
  type Observed,
  type ObservedCounter,
  type ObservedTotals,
} from './model';
export { type ObservedProject } from './project';
export {
  labelOf,
  noTitleText,
  observeSession,
  pageTitleOf,
  SESSION_TEXT_ORIGIN,
  sessionState,
  sessionStateLimit,
  sessionTile,
  type ObservedSession,
} from './session';
export { selectObserved } from './select';
export {
  ageSeconds,
  clock,
  durationSince,
  endedAt,
  exactAskOwner,
  gapNames,
  isRecord,
  isScanOnly,
  pair,
  payloadAskRows,
  payloadSessionRows,
  promptCopied,
  promptHeld,
  records,
  sessionKey,
  trimmed,
  type Pair,
  type Row,
} from './values';

export { nativeSession } from './native';
