/* What the board publishes for one session's goal check, with one answered check. Not a story file. */
export const goalCheckState = (over: Record<string, unknown> = {}): Record<string, unknown> => ({
  on: true,
  setting: 'finish',
  words_changed: false,
  paused: false,
  stopped: false,
  limit: '',
  automatic_limit: 6,
  machine_full_until: null,
  press: null,
  stepped_from: null,
  goal: { text: 'Ship the queue', lines: ['Tests pass'], words: 'digest-1' },
  message: 'Please go through these goal lines one by one.\n\n1. Tests pass',
  draft: null,
  notes: [
    {
      id: '482913',
      at: 1000,
      text: 'The words Compass sent',
      pressed: false,
      not_useful: false,
      state: 'received',
      reply: 'Goal check 482913\n1. Still open - the tests were not run',
      agent_says: [{ text: 'Tests pass', says: 'open' }],
    },
  ],
  ...over,
});
