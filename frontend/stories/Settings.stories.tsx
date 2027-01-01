import type { Meta, StoryObj } from '@storybook/react-vite';
import { useEffect, useState } from 'react';
import { expect, userEvent, waitFor, within } from 'storybook/test';
import { ControlsProvider } from '../src/controls';
import { notifyOwnerFor } from '../src/notify';
import { SettingsView } from '../src/settings';
import { ShellContext } from '../src/shell/context';
import { createShell } from '../src/shell/createShell';
import { useBoardRuntime } from '../src/transport/hooks';
import { createFakeClock, createFakeEnvironment } from '../src/transport/testing';
import { STORAGE_KEYS } from '../src/storage';
import { fakeBackend, readOnlyBackend } from '../test/storage_backends';
import { atPageWidth } from './PageFit';
import { settledLayout, settledRect } from './settled-layout';
import { inTurn } from './inTurn';

const LIMITS = [
  { key: 'analyze_prompt_bytes', default: 524288, minimum: 16384, maximum: 2097152 },
  { key: 'analyze_record_events', default: 2000, minimum: 100, maximum: 20000 },
  { key: 'analyze_listed_checks', default: 1000, minimum: 12, maximum: 5000 },
  { key: 'analyze_scan_megabytes', default: 512, minimum: 8, maximum: 1024 },
];

interface Scenario {
  readonly pause: 'on' | 'paused' | 'search' | 'check' | 'summary' | 'unknown' | 'refused';
  readonly summaries: 'on' | 'off' | 'unreadable' | 'partial' | 'daily-cap' | 'refused';
  readonly ci: 'on' | 'off' | 'flag-off' | 'unknown' | 'refused' | 'withheld';
  readonly notifications: 'granted' | 'denied' | 'default' | 'unsupported' | 'native';
  readonly update:
    | 'on'
    | 'off'
    | 'flag-off'
    | 'build-off'
    | 'unreadable'
    | 'damaged'
    | 'refused'
    | 'holds-off';
  readonly usage: 'allowed' | 'declined' | 'unavailable';
  readonly harness: 'claude' | 'codex';
  readonly annotations: boolean;
  readonly port: 'known' | 'missing' | 'loading';
  readonly copy: 'ok' | 'refused';
  readonly board: 'ready' | 'loading' | 'initial-failure';
  readonly hold: 'none' | 'post' | 'permission';
  readonly permissionAnswer: 'granted' | 'default';
  readonly usageStorage: 'writable' | 'read-only';
  readonly pauseRefresh: 'ready' | 'stale';
}

const posted: { readonly url: string; readonly body: unknown }[] = [];
const copied: string[] = [];
let permissionPrompts = 0;
let finishPost: (() => void) | undefined;
let finishPermission: (() => void) | undefined;
const dataRequests: string[] = [];
let publishBoard: (state: 'stale' | 'withdrawn') => void;

const summaryDisclosure =
  "Sends to Anthropic through your Claude Code, at most 16 KB at a time: your messages and the agent's replies.";

function SettingsExample(props: Scenario) {
  const [shell] = useState(() => {
    posted.length = 0;
    copied.length = 0;
    permissionPrompts = 0;
    finishPost = undefined;
    finishPermission = undefined;
    dataRequests.length = 0;
    let generation = 0;
    let withdrawn = false;
    let stalled = false;
    let permission = props.notifications === 'native' ? 'granted' : props.notifications;
    let ci = props.ci === 'refused' || props.ci === 'withheld' ? 'on' : props.ci;
    let paused = props.pause === 'paused' || (!props.annotations && props.pause === 'check');
    let summariesOff = props.summaries === 'off';
    let updateOff = ['off', 'holds-off', 'damaged'].includes(props.update);
    const values = Object.fromEntries(LIMITS.map((limit) => [limit.key, limit.default]));
    const reading = () => ({
      ...(paused && ['search', 'check', 'summary'].includes(props.pause)
        ? { pause_pending: props.pause }
        : {}),
      off: paused,
      consent: !paused,
      reason: paused ? 'model-calls-paused' : '',
    });
    const summaries = () =>
      props.summaries === 'partial'
        ? { consent: false }
        : {
            ...(!props.annotations && paused && props.pause === 'check'
              ? { pause_pending: 'check' }
              : {}),
            off: summariesOff,
            consent: !summariesOff && !paused,
            reason: paused
              ? 'model-calls-paused'
              : props.summaries === 'unreadable'
                ? 'store-unavailable'
                : props.summaries === 'daily-cap'
                  ? 'daily-cap'
                  : summariesOff
                    ? 'summaries-off'
                    : '',
            disclosure: summaryDisclosure,
          };
    const settings = () => ({
      store_readable: props.update !== 'damaged',
      values,
      limits: LIMITS,
      update_check: {
        disabled: updateOff,
        default_enabled: props.update !== 'build-off',
        cli_disabled: props.update === 'flag-off',
      },
    });

    const backend =
      props.usageStorage === 'read-only'
        ? readOnlyBackend({ [STORAGE_KEYS.usageConsent]: 'granted' })
        : fakeBackend();
    const next = createShell({
      env: createFakeEnvironment({ clock: createFakeClock() }),
      provider: () => backend,
      events: { addEventListener: () => undefined, removeEventListener: () => undefined },
      search: '',
      doc: null,
      reducedMotion: () => true,
      clipboard: () => ({
        writeText: async (text) => {
          if (props.copy === 'refused') throw new Error('Clipboard refused');
          copied.push(text);
        },
      }),
      fetch: async (url, init) => {
        if (url === '/api/health' && props.port === 'loading')
          return new Promise<Response>(() => undefined);
        if (url === '/api/health')
          return Response.json(props.port === 'known' ? { port: 6226 } : {});
        if (url.startsWith('/api/data')) {
          dataRequests.push(url);
          if (props.board === 'loading') return new Promise<Response>(() => undefined);
          if (stalled || props.board === 'initial-failure')
            return new Response('', { status: 503 });
          generation += 1;
          return Response.json(
            {
              generated: generation,
              sessions:
                props.harness === 'codex'
                  ? [{ id: 'sample-codex', harness: 'codex', sid: 'sample-codex', state: 'idle' }]
                  : [],
              annotate: props.annotations,
              ...(!withdrawn && ci !== 'unknown' ? { ci_read: ci } : {}),
              usage_fetch: props.usage !== 'unavailable',
              browser_lane: true,
              native_notify: props.notifications === 'native' ? 'osascript' : '',
              ...(!withdrawn && props.pause !== 'unknown' ? { summaries: summaries() } : {}),
              ...(!withdrawn && props.annotations && props.pause !== 'unknown'
                ? { reading: reading() }
                : {}),
              ...(!withdrawn && props.annotations && props.harness === 'codex'
                ? {
                    reading_routes: {
                      [props.harness]: {
                        ci_read: ci,
                        words_destination: props.harness === 'codex' ? 'OpenAI' : 'Anthropic',
                      },
                    },
                  }
                : {}),
            },
            { headers: { 'X-Compass-Revision': `7.${generation}` } },
          );
        }
        if (url === '/api/settings' && props.update === 'unreadable')
          return new Response('', { status: 500 });
        if (init?.method !== 'POST')
          return Response.json(url === '/api/settings' ? settings() : {});
        const body = JSON.parse(String(init.body)) as {
          readonly ci_read?: 'on' | 'off';
          readonly consent?: 'on' | 'off';
          readonly values?: Record<string, number | boolean | null>;
        };
        posted.push({ url, body });
        if (props.hold === 'post')
          await new Promise<void>((resolve) => {
            finishPost = resolve;
          });
        if (url === '/api/reading' && body.ci_read) {
          if (props.ci === 'refused') return new Response('', { status: 503 });
          if (props.ci !== 'withheld') ci = body.ci_read;
          return Response.json({ ok: true, ci_read: ci });
        }
        if (url === '/api/reading' && body.consent) {
          if (props.pause === 'refused') return new Response('', { status: 503 });
          paused = body.consent === 'off';
          stalled = props.pauseRefresh === 'stale';
          return Response.json({ ok: true, reading: reading() });
        }
        if (url === '/api/summary' && body.consent) {
          if (props.summaries === 'refused') return new Response('', { status: 503 });
          summariesOff = body.consent === 'off';
          return Response.json({ ok: true, summaries: summaries() });
        }
        if (url === '/api/settings') {
          if (props.update === 'refused') return new Response('', { status: 503 });
          for (const limit of LIMITS) {
            const value = body.values?.[limit.key];
            if (value === null || typeof value === 'number')
              values[limit.key] = value ?? limit.default;
          }
          if (typeof body.values?.['no_update_check'] === 'boolean' && props.update !== 'holds-off')
            updateOff = body.values['no_update_check'];
          return Response.json(settings());
        }
        return Response.json({ ok: true });
      },
    });
    publishBoard = (state) => {
      stalled = state === 'stale';
      withdrawn = state === 'withdrawn';
      void next.runtime.refresh({ manual: true });
    };
    if (props.usage === 'declined') next.runtime.storage.usageConsent.set('declined');
    notifyOwnerFor(next.runtime, {
      host: {
        supported: () => permission !== 'unsupported',
        permission: () => permission,
        request: (done) => {
          permissionPrompts += 1;
          const finish = () => {
            permission = props.permissionAnswer;
            done();
          };
          if (props.hold === 'permission') finishPermission = finish;
          else finish();
        },
        create: () => undefined,
      },
    });
    return next;
  });

  useBoardRuntime(shell.runtime);
  useEffect(() => {
    return () => {
      shell.runtime.dispose();
      shell.display.dispose();
    };
  }, [shell]);

  return (
    <ShellContext.Provider value={shell}>
      <ControlsProvider controls={shell.controls}>
        <SettingsView />
      </ControlsProvider>
    </ShellContext.Provider>
  );
}

const meta = {
  title: 'Views/Settings',
  component: SettingsExample,
  args: {
    pause: 'on',
    summaries: 'on',
    ci: 'on',
    notifications: 'default',
    update: 'on',
    usage: 'allowed',
    harness: 'claude',
    annotations: true,
    port: 'known',
    copy: 'ok',
    board: 'ready',
    hold: 'none',
    permissionAnswer: 'granted',
    usageStorage: 'writable',
    pauseRefresh: 'ready',
  },
} satisfies Meta<typeof SettingsExample>;
export default meta;
type Story = StoryObj<typeof meta>;

const UPDATE = 'Look for new versions once a day';
const UPDATE_ON = 'Asks spacedock.md at most once a day.';
const UPDATE_OFF = 'Update checks are off.';
const CI = 'Read pull request status';
const CI_ON = 'Uses your GitHub or GitLab login when a progress check names a pull request.';
const CI_OFF = 'Pull request reads are off.';
const CI_FLAG = 'Pull request reads are off for this run (--no-ci-read).';
const SUMMARY_PAUSED = 'Paused while AI use is paused.';
const SUMMARY_ON = 'Summaries are on.';
const SUMMARY_OFF = 'Summaries are off.';
const SUMMARY_UNKNOWN = 'The Summaries setting is unavailable.';
const NOT_ASKED = 'No notification permission decision yet.';
const ALLOWED = 'Allowed in this browser.';
const BLOCKED =
  'Blocked in this browser. To allow notifications, change this site’s permissions in your browser.';
const NOT_SUPPORTED = 'This browser does not support desktop notifications.';

export const SavesChangesWithoutSave: Story = {
  play: async ({ canvas }) => {
    const updates = await canvas.findByRole('switch', { name: UPDATE });
    await expect(updates).toHaveAttribute('aria-checked', 'true');
    for (const name of ['Summaries', 'Pause all AI use', CI])
      await expect(await canvas.findByRole('switch', { name })).toBeVisible();
    await expect(canvas.getByText('Desktop notifications')).toBeVisible();
    await expect(canvas.getByText('Show my AI allowance')).toBeVisible();
    await expect(canvas.getByText(/Kept in this browser/)).toBeVisible();
    await expect(
      canvas.getByText(/technical details of an eligible Claude Code session/),
    ).toBeVisible();
    await expect(canvas.queryByRole('switch', { name: 'Live monitor' })).toBeNull();
    await expect(canvas.queryByRole('button', { name: 'Save' })).toBeNull();
    await expect(canvas.queryByRole('button', { name: 'Restore all defaults' })).toBeNull();
    await expect(canvas.queryByRole('button', { name: 'Show technical details' })).toBeNull();
    await userEvent.click(updates);
    await expect(await canvas.findByText(UPDATE_OFF)).toBeVisible();
    await expect(updates).toHaveAttribute('aria-checked', 'false');
    await expect(canvas.queryByText(UPDATE_ON)).toBeNull();
    await expect(posted).toEqual([
      { url: '/api/settings', body: { values: { no_update_check: true } } },
    ]);
  },
};

export const ReaderWhoLowersThePromptLimitGetsFreshBoardData: Story = {
  args: { hold: 'post' },
  play: async ({ canvas }) => {
    const limits = within(
      await canvas.findByRole('region', { name: 'How much a progress check reads' }),
    );
    await userEvent.click(limits.getByRole('button', { name: 'Customize' }));
    const prompt = limits.getByRole('slider', { name: 'Prompt size' });
    await expect(prompt).toHaveAttribute('aria-valuetext', '512 KB');
    await waitFor(() => expect(dataRequests.length).toBeGreaterThan(0));
    const before = dataRequests.length;
    prompt.focus();
    await userEvent.keyboard('{Home}');
    await waitFor(() => expect(limits.getByText('Saving prompt size…')).toBeVisible());
    await expect(dataRequests).toHaveLength(before);
    finishPost?.();
    await expect(await limits.findByText('Limits saved.')).toBeVisible();
    await expect(prompt).toHaveAttribute('aria-valuetext', '16 KB');
    await waitFor(() => expect(dataRequests).toHaveLength(before + 1));
  },
};

const UpdateChecksOff: Story = {
  args: { update: 'off' },
  play: async ({ canvas }) => {
    const control = await canvas.findByRole('switch', { name: UPDATE });
    await expect(control).toHaveAttribute('aria-checked', 'false');
    await expect(canvas.getByText(UPDATE_OFF)).toBeVisible();
    await expect(canvas.queryByText(UPDATE_ON)).toBeNull();
    await userEvent.click(control);
    await expect(await canvas.findByText(UPDATE_ON)).toBeVisible();
    await expect(control).toHaveAttribute('aria-checked', 'true');
    await expect(posted).toEqual([
      { url: '/api/settings', body: { values: { no_update_check: false } } },
    ]);
  },
};

const UpdateAnswerDoesNotConfirmTheChange: Story = {
  args: { update: 'holds-off' },
  play: async ({ canvas }) => {
    const control = await canvas.findByRole('switch', { name: UPDATE });
    await userEvent.click(control);
    await expect(
      await canvas.findByText(
        'Compass could not confirm the change. Reload to see the settings in force.',
      ),
    ).toBeVisible();
    await expect(control).toHaveAttribute('aria-checked', 'false');
    await expect(canvas.getByText(UPDATE_OFF)).toBeVisible();
    await expect(canvas.queryByText(UPDATE_ON)).toBeNull();
    await expect(canvas.queryByText('Update check preference saved.')).toBeNull();
    await expect(posted).toHaveLength(1);
  },
};

const UpdateChecksDisabledForThisRun: Story = {
  args: { update: 'flag-off' },
  play: async ({ canvas }) => {
    await expect(
      await canvas.findByText('Update checks are off for this run (--no-update-check).'),
    ).toBeVisible();
    await expect(canvas.queryByRole('switch', { name: UPDATE })).toBeNull();
    await expect(canvas.queryByText(UPDATE_ON)).toBeNull();
    await expect(canvas.queryByText(UPDATE_OFF)).toBeNull();
  },
};
const UpdateChecksDisabledInThisBuild: Story = {
  args: { update: 'build-off' },
  play: async ({ canvas }) => {
    await expect(await canvas.findByText('Update checks are off in this build.')).toBeVisible();
    await expect(canvas.queryByRole('switch', { name: UPDATE })).toBeNull();
    await expect(canvas.queryByText(UPDATE_ON)).toBeNull();
    await expect(canvas.queryByText(UPDATE_OFF)).toBeNull();
  },
};
const UpdateStoreRefuses: Story = {
  args: { update: 'refused' },
  play: async ({ canvas }) => {
    const control = await canvas.findByRole('switch', { name: UPDATE });
    await userEvent.click(control);
    await expect(
      await canvas.findByText('The settings could not be written. Try again.'),
    ).toBeVisible();
    await expect(control).toHaveAttribute('aria-checked', 'true');
    await expect(canvas.getByText(UPDATE_ON)).toBeVisible();
    await expect(canvas.queryByText(UPDATE_OFF)).toBeNull();
  },
};

const PullRequestReadOn: Story = {
  play: async ({ canvas }) => {
    const control = await canvas.findByRole('switch', { name: CI });
    await expect(control).toHaveAttribute('aria-checked', 'true');
    await expect(canvas.getByText(CI_ON)).toBeVisible();
    await expect(canvas.queryByText(CI_OFF)).toBeNull();
    await userEvent.click(control);
    await expect(await canvas.findByText(CI_OFF)).toBeVisible();
    await expect(control).toHaveAttribute('aria-checked', 'false');
    await expect(posted).toEqual([
      { url: '/api/reading', body: { ci_read: 'off', press: true, observer_model: 1 } },
    ]);
  },
};

const PullRequestReadOff: Story = {
  args: { ci: 'off' },
  play: async ({ canvas }) => {
    const control = await canvas.findByRole('switch', { name: CI });
    await expect(control).toHaveAttribute('aria-checked', 'false');
    await expect(canvas.getByText(CI_OFF)).toBeVisible();
    await expect(canvas.queryByText(CI_ON)).toBeNull();
    await expect(canvas.queryByText(CI_FLAG)).toBeNull();
    await userEvent.click(control);
    await expect(await canvas.findByText(CI_ON)).toBeVisible();
    await expect(posted).toEqual([
      { url: '/api/reading', body: { ci_read: 'on', press: true, observer_model: 1 } },
    ]);
  },
};

const PullRequestReadFlagOff: Story = {
  args: { ci: 'flag-off', annotations: false },
  play: async ({ canvas }) => {
    await expect(await canvas.findByText(CI_FLAG)).toBeVisible();
    await expect(canvas.queryByRole('switch', { name: CI })).toBeNull();
    await expect(canvas.queryByText(CI_OFF)).toBeNull();
    await expect(canvas.queryByText(CI_ON)).toBeNull();
  },
};

const PullRequestReadUnavailable: Story = {
  args: { ci: 'unknown' },
  play: async ({ canvas }) => {
    await expect(canvas.getByText('The pull request read setting is unavailable.')).toBeVisible();
    await expect(canvas.queryByRole('switch', { name: CI })).toBeNull();
    for (const alternative of [CI_ON, CI_OFF, CI_FLAG])
      await expect(canvas.queryByText(alternative)).toBeNull();
  },
};

const PullRequestReadRefusal: Story = {
  args: { ci: 'refused' },
  play: async ({ canvas }) => {
    const control = await canvas.findByRole('switch', { name: CI });
    await userEvent.click(control);
    await expect(await canvas.findByText('Could not save that. Try again.')).toBeVisible();
    await expect(control).toHaveAttribute('aria-checked', 'true');
    await expect(canvas.getByText(CI_ON)).toBeVisible();
    await expect(canvas.queryByText(CI_OFF)).toBeNull();
  },
};

const PullRequestReadShowsTheReply: Story = {
  args: { ci: 'withheld' },
  play: async ({ canvas }) => {
    const control = await canvas.findByRole('switch', { name: CI });
    await userEvent.click(control);
    await waitFor(() => expect(posted).toHaveLength(1));
    await waitFor(() => expect(control).not.toHaveAttribute('aria-busy'));
    await expect(control).toHaveAttribute('aria-checked', 'true');
    await expect(canvas.queryByText(CI_OFF)).toBeNull();
  },
};

const AiUseOn: Story = {
  play: async ({ canvas }) => {
    const pause = await canvas.findByRole('switch', { name: 'Pause all AI use' });
    const summaries = canvas.getByRole('switch', { name: 'Summaries' });
    await expect(pause).toHaveAttribute('aria-checked', 'false');
    await expect(
      canvas.getByText('Summarize an ended Claude Code session when you open it.', { exact: true }),
    ).toBeVisible();
    await expect(summaries).toHaveAttribute('aria-checked', 'true');
    await expect(canvas.getByText(SUMMARY_ON)).toBeVisible();
    await expect(canvas.queryByText(SUMMARY_PAUSED)).toBeNull();
    await expect(canvas.queryByRole('switch', { name: 'Resume AI use' })).toBeNull();
    await userEvent.click(pause);
    await expect(await canvas.findByRole('switch', { name: 'Resume AI use' })).toHaveAttribute(
      'aria-checked',
      'true',
    );
    await expect(summaries).toHaveAttribute('aria-disabled', 'true');
    await expect(canvas.queryByText(/cannot yet confirm/)).toBeNull();
    await expect(canvas.getByText(SUMMARY_PAUSED)).toBeVisible();
    await expect(posted).toEqual([
      { url: '/api/reading', body: { consent: 'off', press: true, observer_model: 1 } },
    ]);
  },
};

function pendingStop(pause: 'search' | 'check' | 'summary', subject: string): Story {
  return {
    args: { pause },
    play: async ({ canvas }) => {
      await userEvent.click(await canvas.findByRole('switch', { name: 'Pause all AI use' }));
      await expect(
        await canvas.findByText(
          `AI use is paused. Compass cannot yet confirm that a ${subject} has stopped. Wait for the warning on the board to clear before you resume. If the warning stays, leave AI use paused. On the computer running Compass, check whether the command is still running. If you can't tell, ask the person who runs Compass to check before you resume.`,
        ),
      ).toBeVisible();
      await expect(canvas.getByRole('switch', { name: 'Resume AI use' })).toHaveAttribute(
        'aria-checked',
        'true',
      );
    },
  };
}
const SearchStillStarting = pendingStop('search', 'goal search');
const CheckStillStarting = pendingStop('check', 'progress check');
const SummaryStillStarting = pendingStop('summary', 'summary');

const PendingCheckWithoutAnnotations: Story = {
  args: { annotations: false, pause: 'check' },
  play: async ({ canvas }) => {
    await expect(await canvas.findByRole('switch', { name: 'Resume AI use' })).toBeVisible();
    await expect(
      await canvas.findByText(/cannot yet confirm that a progress check has stopped/),
    ).toBeVisible();
  },
};

const AiUsePaused: Story = {
  args: { pause: 'paused' },
  play: async ({ canvas }) => {
    const pause = await canvas.findByRole('switch', { name: 'Resume AI use' });
    const summaries = canvas.getByRole('switch', { name: 'Summaries' });
    await expect(pause).toHaveAttribute('aria-checked', 'true');
    await expect(summaries).toHaveAttribute('aria-disabled', 'true');
    await expect(summaries).toHaveAttribute('aria-checked', 'false');
    await expect(canvas.getByText(SUMMARY_PAUSED)).toBeVisible();
    await expect(canvas.queryByText(SUMMARY_ON)).toBeNull();
    await expect(canvas.queryByText(SUMMARY_OFF)).toBeNull();
    await expect(canvas.queryByRole('switch', { name: 'Pause all AI use' })).toBeNull();
    const parent = pause.parentElement?.parentElement;
    await expect(parent).toContainElement(summaries);
    await userEvent.click(pause);
    await expect(await canvas.findByRole('switch', { name: 'Pause all AI use' })).toHaveAttribute(
      'aria-checked',
      'false',
    );
    await expect(posted).toEqual([
      { url: '/api/reading', body: { consent: 'on', press: true, observer_model: 1 } },
    ]);
  },
};

const AiSettingsUnreadable: Story = {
  args: { pause: 'unknown' },
  play: async ({ canvas }) => {
    await expect(canvas.getByText('The AI pause setting is unavailable.')).toBeVisible();
    await expect(canvas.getByText(SUMMARY_UNKNOWN)).toBeVisible();
    await expect(
      canvas.queryByRole('switch', { name: /Pause all AI use|Resume AI use|Summaries/ }),
    ).toBeNull();
  },
};

const BoardSettingsAreStale: Story = {
  play: async ({ canvas }) => {
    await canvas.findByRole('switch', { name: CI });
    await canvas.findByRole('switch', { name: 'Pause all AI use' });
    publishBoard('stale');
    await expect(
      await canvas.findByText('Compass could not refresh the AI pause setting.'),
    ).toBeVisible();
    await expect(
      canvas.getByText('Compass could not refresh the pull request read setting.'),
    ).toBeVisible();
    await expect(
      canvas.getByText('Compass could not refresh the Summaries setting.'),
    ).toBeVisible();
    await expect(
      canvas.queryByRole('switch', {
        name: /Pause all AI use|Resume AI use|Summaries|Read pull request status/,
      }),
    ).toBeNull();
    await expect(
      canvas.getByText('Compass could not refresh the plan usage setting.'),
    ).toBeVisible();
    await expect(
      canvas.getByText('Compass could not refresh the desktop notification setting.'),
    ).toBeVisible();
    await expect(
      canvas.queryByRole('button', { name: /^(Allow|Turn off plan usage)$/ }),
    ).toBeNull();
    await expect(canvas.queryByText(CI_ON)).toBeNull();
    await expect(canvas.queryByText(SUMMARY_ON)).toBeNull();
  },
};

const BoardSettingsAreWithdrawn: Story = {
  play: async ({ canvas }) => {
    await canvas.findByRole('switch', { name: CI });
    await canvas.findByRole('switch', { name: 'Pause all AI use' });
    publishBoard('withdrawn');
    await expect(await canvas.findByText('The AI pause setting is unavailable.')).toBeVisible();
    await expect(canvas.getByText('The pull request read setting is unavailable.')).toBeVisible();
    await expect(canvas.getByText(SUMMARY_UNKNOWN)).toBeVisible();
    await expect(
      canvas.queryByRole('switch', {
        name: /Pause all AI use|Resume AI use|Summaries|Read pull request status/,
      }),
    ).toBeNull();
    await expect(canvas.queryByText(CI_ON)).toBeNull();
    await expect(canvas.queryByText(SUMMARY_ON)).toBeNull();
  },
};

export const SettingsOverview: Story = {
  play: async ({ canvas }) => {
    await expect(await canvas.findByRole('switch', { name: 'Pause all AI use' })).toBeVisible();
    await expect(canvas.getByRole('heading', { level: 1, name: 'Settings' })).toBeVisible();
    await expect(canvas.getByRole('region', { name: 'AI use' })).toBeVisible();
    await expect(canvas.getByRole('region', { name: 'Connections' })).toBeVisible();
    await expect(
      await canvas.findByRole('region', { name: 'How much a progress check reads' }),
    ).toBeVisible();
    await expect(canvas.getByRole('region', { name: 'Your data' })).toBeVisible();
  },
};

const AiPauseRefused: Story = {
  args: { pause: 'refused' },
  play: async ({ canvas }) => {
    const pause = await canvas.findByRole('switch', { name: 'Pause all AI use' });
    await userEvent.click(pause);
    await expect(await canvas.findByText('Could not confirm AI use is paused.')).toBeVisible();
    await expect(pause).toHaveAttribute('aria-checked', 'false');
    await expect(canvas.getByText(SUMMARY_ON)).toBeVisible();
    await expect(canvas.queryByText(SUMMARY_PAUSED)).toBeNull();
  },
};

const SummariesOff: Story = {
  args: { summaries: 'off' },
  play: async ({ canvas }) => {
    const control = await canvas.findByRole('switch', { name: 'Summaries' });
    await expect(control).toHaveAttribute('aria-checked', 'false');
    await expect(canvas.getByText(SUMMARY_OFF)).toBeVisible();
    await expect(canvas.queryByText(SUMMARY_PAUSED)).toBeNull();
    await expect(canvas.queryByText(SUMMARY_ON)).toBeNull();
    await userEvent.click(control);
    await expect(await canvas.findByText(SUMMARY_ON)).toBeVisible();
    await expect(posted).toEqual([{ url: '/api/summary', body: { consent: 'on' } }]);
  },
};

const SummariesUnreadable: Story = {
  args: { summaries: 'unreadable' },
  play: async ({ canvas }) => {
    await canvas.findByRole('switch', { name: 'Pause all AI use' });
    await expect(canvas.getByText(SUMMARY_UNKNOWN)).toBeVisible();
    await expect(canvas.queryByRole('switch', { name: 'Summaries' })).toBeNull();
    for (const alternative of [SUMMARY_ON, SUMMARY_OFF, SUMMARY_PAUSED])
      await expect(canvas.queryByText(alternative)).toBeNull();
  },
};

const SummariesAtTheDailyLimit: Story = {
  args: { summaries: 'daily-cap' },
  play: async ({ canvas }) => {
    const control = await canvas.findByRole('switch', { name: 'Summaries' });
    await expect(control).toHaveAttribute('aria-checked', 'true');
    await expect(
      canvas.getByText('Summaries are on. Today’s limit has been reached.'),
    ).toBeVisible();
    for (const alternative of [SUMMARY_ON, SUMMARY_OFF, SUMMARY_PAUSED])
      await expect(canvas.queryByText(alternative)).toBeNull();
  },
};

const SummariesRefused: Story = {
  args: { summaries: 'refused' },
  play: async ({ canvas }) => {
    const control = await canvas.findByRole('switch', { name: 'Summaries' });
    await userEvent.click(control);
    await expect(
      await canvas.findByText('Could not confirm summaries are off. Try turning them off again.'),
    ).toBeVisible();
    await expect(canvas.getByText(SUMMARY_ON)).toBeVisible();
    await expect(canvas.queryByText(SUMMARY_OFF)).toBeNull();
    await expect(control).toHaveAttribute('aria-checked', 'true');
  },
};

const PromptSettingsFailButAiPauseIsAvailable: Story = {
  args: { update: 'unreadable', annotations: false },
  play: async ({ canvas }) => {
    await expect(
      await canvas.findByText('The prompt limits and update preference could not be read.'),
    ).toBeVisible();
    await expect(canvas.getByText('The update check setting is unavailable.')).toBeVisible();
    await expect(await canvas.findByRole('switch', { name: 'Pause all AI use' })).toHaveAttribute(
      'aria-checked',
      'false',
    );
    await expect(canvas.queryByRole('switch', { name: UPDATE })).toBeNull();
    await expect(canvas.queryByText(UPDATE_ON)).toBeNull();
    await expect(canvas.queryByText(UPDATE_OFF)).toBeNull();
  },
};

function notifications(permission: Scenario['notifications'], words: string): Story {
  return {
    args: { notifications: permission },
    play: async ({ canvas }) => {
      await expect(await canvas.findByText(words)).toBeVisible();
      for (const alternative of [NOT_ASKED, ALLOWED, BLOCKED, NOT_SUPPORTED])
        if (words !== alternative) await expect(canvas.queryByText(alternative)).toBeNull();
      await expect(canvas.queryByRole('button', { name: 'Allow' })).toBeNull();
      await expect(permissionPrompts).toBe(0);
    },
  };
}

const NotificationsGranted = notifications('granted', ALLOWED);
const NotificationsDenied = notifications('denied', BLOCKED);
const NotificationsUnavailable = notifications('unsupported', NOT_SUPPORTED);
const NativeNotifications = notifications(
  'native',
  'Compass sends desktop notifications directly on this computer.',
);
const NotificationsNotYetAsked: Story = {
  play: async ({ canvas }) => {
    await expect(await canvas.findByText(NOT_ASKED)).toBeVisible();
    await expect(canvas.queryByText(ALLOWED)).toBeNull();
    await expect(canvas.queryByText(BLOCKED)).toBeNull();
    await expect(permissionPrompts).toBe(0);
    const button = canvas.getByRole('button', { name: 'Allow' });
    await userEvent.click(button);
    await expect(canvas.getByText(ALLOWED)).toHaveFocus();
    await expect(canvas.queryByText(NOT_ASKED)).toBeNull();
    await expect(permissionPrompts).toBe(1);
  },
};

const PlanUsageAllowed: Story = {
  play: async ({ canvas }) => {
    await expect(await canvas.findByText('Plan usage is allowed in this browser.')).toBeVisible();
    await expect(canvas.queryByText('Plan usage is turned off in this browser.')).toBeNull();
    await userEvent.click(canvas.getByRole('button', { name: 'Turn off plan usage' }));
    await expect(canvas.getByText('Plan usage is turned off in this browser.')).toBeVisible();
    await expect(canvas.queryByText('Plan usage is allowed in this browser.')).toBeNull();
  },
};
const PlanUsageDeclined: Story = {
  args: { usage: 'declined' },
  play: async ({ canvas }) => {
    await expect(
      await canvas.findByText('Plan usage is turned off in this browser.'),
    ).toBeVisible();
    await expect(canvas.getByRole('button', { name: 'Allow plan usage' })).toBeVisible();
    await expect(canvas.queryByText('Plan usage is allowed in this browser.')).toBeNull();
  },
};
const PlanUsageUnavailable: Story = {
  args: { usage: 'unavailable' },
  play: async ({ canvas }) => {
    await canvas.findByRole('switch', { name: 'Pause all AI use' });
    await expect(canvas.getByText('Plan usage is unavailable on this dashboard.')).toBeVisible();
    await expect(canvas.queryByText('Plan usage is allowed in this browser.')).toBeNull();
    await expect(canvas.queryByRole('button', { name: /plan usage/i })).toBeNull();
  },
};

function savingSwitch(name: string, sentence: string, outcome: string): Story {
  return {
    args: { hold: 'post' },
    play: async ({ canvas }) => {
      const control = await canvas.findByRole('switch', { name });
      const before = control.getAttribute('aria-checked');
      await userEvent.click(control);
      await expect(await canvas.findByText(sentence, { exact: true })).toBeVisible();
      await expect(control).toHaveAttribute('aria-busy', 'true');
      await expect(control).toHaveAttribute('aria-disabled', 'true');
      await expect(control).toHaveAttribute('aria-checked', before);
      await expect(canvas.queryByText(outcome, { exact: true })).toBeNull();
      await userEvent.click(control);
      await expect(posted).toHaveLength(1);
      finishPost?.();
      await expect(await canvas.findByText(outcome, { exact: true })).toBeVisible();
      await waitFor(() => expect(control).not.toHaveAttribute('aria-busy'));
      await expect(canvas.queryByText(sentence, { exact: true })).toBeNull();
    },
  };
}

const SavingAiPause = savingSwitch(
  'Pause all AI use',
  'Saving the AI pause preference…',
  SUMMARY_PAUSED,
);
const SavingSummaries = savingSwitch('Summaries', 'Saving the Summaries preference…', SUMMARY_OFF);
const SavingPullRequestRead = savingSwitch(CI, 'Saving the pull request read preference…', CI_OFF);
const SavingUpdateChecks = savingSwitch(
  UPDATE,
  'Saving the update check preference…',
  'Update check preference saved.',
);

const BrowserSettingsLoading: Story = {
  args: { board: 'loading' },
  play: async ({ canvas }) => {
    await expect(canvas.getByText('Reading the desktop notification setting.')).toBeVisible();
    await expect(canvas.getByText('Reading the plan usage setting.')).toBeVisible();
    await expect(canvas.queryByText(NOT_ASKED)).toBeNull();
    await expect(canvas.queryByText('Plan usage is unavailable on this dashboard.')).toBeNull();
    await expect(
      canvas.queryByRole('button', { name: /^(Allow|Turn off plan usage)$/ }),
    ).toBeNull();
  },
};

const BrowserSettingsInitialFailure: Story = {
  args: { board: 'initial-failure' },
  play: async ({ canvas }) => {
    await expect(
      await canvas.findByText('Compass could not refresh the desktop notification setting.'),
    ).toBeVisible();
    await expect(
      canvas.getByText('Compass could not refresh the plan usage setting.'),
    ).toBeVisible();
    await expect(canvas.queryByText(NOT_ASKED)).toBeNull();
    await expect(canvas.queryByText('Plan usage is unavailable on this dashboard.')).toBeNull();
    await expect(
      canvas.queryByRole('button', { name: /^(Allow|Turn off plan usage)$/ }),
    ).toBeNull();
  },
};

const NotificationPermissionPending: Story = {
  args: { hold: 'permission' },
  play: async ({ canvas }) => {
    const allow = await canvas.findByRole('button', { name: /^Allow$/ });
    await userEvent.click(allow);
    await expect(canvas.getByText('Waiting for your browser’s permission.')).toBeVisible();
    await expect(allow).toHaveAttribute('aria-busy', 'true');
    await expect(canvas.queryByText(NOT_ASKED)).toBeNull();
    await expect(canvas.queryByText(ALLOWED)).toBeNull();
    await userEvent.click(allow);
    await expect(permissionPrompts).toBe(1);
    finishPermission?.();
    await expect(await canvas.findByText(ALLOWED)).toBeVisible();
  },
};

const NotificationPermissionDismissed: Story = {
  args: { permissionAnswer: 'default' },
  play: async ({ canvas }) => {
    const allow = await canvas.findByRole('button', { name: /^Allow$/ });
    await userEvent.click(allow);
    await expect(permissionPrompts).toBe(1);
    await expect(canvas.getByText(NOT_ASKED)).toBeVisible();
    await expect(
      canvas.queryByText('Permission has not been requested in this browser.'),
    ).toBeNull();
    await expect(canvas.queryByText(ALLOWED)).toBeNull();
    await expect(allow).not.toHaveAttribute('aria-busy');
  },
};

const PlanUsageDeclineForThisTab: Story = {
  args: { usageStorage: 'read-only' },
  play: async ({ canvas }) => {
    const off = await canvas.findByRole('button', { name: 'Turn off plan usage' });
    await expect(dataRequests.at(-1)).toContain('usage=1');
    await userEvent.click(off);
    await expect(canvas.getByText('The browser kept this choice for this tab only.')).toBeVisible();
    await expect(canvas.getByText('Plan usage is turned off in this browser.')).toBeVisible();
    await expect(canvas.queryByText('Plan usage is allowed in this browser.')).toBeNull();
    await waitFor(() => expect(dataRequests.at(-1)).not.toContain('usage=1'));
  },
};

const SummariesPartialPreference: Story = {
  args: { summaries: 'partial' },
  play: async (context) => SummariesUnreadable.play?.(context),
};

const SummariesRefreshFailedAfterResume: Story = {
  args: { pause: 'paused', pauseRefresh: 'stale' },
  play: async ({ canvas }) => {
    const resume = await canvas.findByRole('switch', { name: 'Resume AI use' });
    await userEvent.click(resume);
    await expect(await canvas.findByRole('switch', { name: 'Pause all AI use' })).toBeVisible();
    await expect(
      await canvas.findByText('Compass could not refresh the Summaries setting.'),
    ).toBeVisible();
    await expect(canvas.queryByRole('switch', { name: 'Summaries' })).toBeNull();
    for (const other of [SUMMARY_PAUSED, SUMMARY_ON, SUMMARY_OFF])
      await expect(canvas.queryByText(other)).toBeNull();
  },
};

export const UnreadableSettingsStoreUsesRecommendedLimits: Story = {
  args: { update: 'damaged' },
  play: async ({ canvas }) => {
    await expect(
      await canvas.findByText('The update check setting could not be read. Update checks are off.'),
    ).toBeVisible();
    await expect(canvas.queryByRole('switch', { name: UPDATE })).toBeNull();
    await expect(
      canvas.getByText(
        /Compass could not read the saved limits. Progress checks use the recommended limits./,
      ),
    ).toBeVisible();
    await userEvent.click(canvas.getByRole('button', { name: 'What is sent, and where' }));
    await waitFor(() =>
      expect(
        canvas.getByText(
          'Using the recommended prompt size limit: 512 KB. Compass could not read the saved limit.',
        ),
      ).toBeVisible(),
    );
    await expect(
      canvas.getByText('There are no sessions with a progress check destination yet.'),
    ).toBeVisible();
    await expect(canvas.queryByText('Saved prompt size limit: 512 KB.')).toBeNull();
  },
};

export const WhatIsSentForCodex: Story = {
  args: { harness: 'codex' },
  play: async ({ canvas }) => {
    const aiUse = within(canvas.getByRole('region', { name: 'AI use' }));
    const trigger = aiUse.getByRole('button', { name: 'What is sent, and where' });
    await expect(trigger).toHaveAttribute('aria-expanded', 'false');
    await userEvent.click(trigger);
    await waitFor(() => expect(aiUse.getByText('OpenAI', { exact: true })).toBeVisible());
    await expect(aiUse.getByText('Saved prompt size limit: 512 KB.')).toBeVisible();
    await expect(aiUse.getByText(summaryDisclosure)).toBeVisible();
    await expect(aiUse.queryByText('The progress check destination is unavailable.')).toBeNull();
    await expect(aiUse.queryByText(/524,288 bytes/)).toBeNull();
  },
};

export const WhatIsSentWithoutPublishedDetails: Story = {
  args: { pause: 'unknown', annotations: false, update: 'unreadable' },
  play: async ({ canvas }) => {
    const aiUse = within(canvas.getByRole('region', { name: 'AI use' }));
    await userEvent.click(aiUse.getByRole('button', { name: 'What is sent, and where' }));
    await waitFor(() =>
      expect(aiUse.getByText('The saved prompt size limit is unavailable.')).toBeVisible(),
    );
    await expect(aiUse.getByText('The progress check destination is unavailable.')).toBeVisible();
    await expect(aiUse.getByText('Summary details are unavailable.')).toBeVisible();
    await expect(aiUse.queryByText(/Saved prompt size limit:|Published destinations:/)).toBeNull();
  },
};

function fit(width: number): Story {
  return {
    play: async ({ canvas, canvasElement }) => {
      await atPageWidth(width, async () => {
        await canvas.findByRole('switch', { name: CI });
        await expect(await settledLayout(() => document.documentElement.scrollWidth)).toBe(
          window.innerWidth,
        );
        for (const target of canvasElement.querySelectorAll('button, a[href]')) {
          if (target.closest('[hidden]')) continue;
          const box = await settledRect(target);
          if (box.width === 0 && box.height === 0) continue;
          await expect(
            Math.min(box.width, box.height),
            target.textContent ?? '',
          ).toBeGreaterThanOrEqual(44);
          await expect(box.left).toBeGreaterThanOrEqual(0);
          await expect(box.right).toBeLessThanOrEqual(window.innerWidth);
        }
      });
    },
  };
}

export const SettingsAt390 = fit(390);
export const SettingsAt375 = fit(375);
export const SettingsAt320 = fit(320);

export const ForgetEverythingInline: Story = {
  play: async ({ canvasElement, step }) => {
    const canvas = within(canvasElement);
    const card = within(canvas.getByRole('region', { name: 'Your data' }));
    await expect(
      canvas.getByRole('region', { name: 'Your data' }).querySelector('svg[data-icon="forget"]'),
    ).not.toBeNull();
    const trigger = card.getByRole('button', { name: 'Forget everything' });
    await expect(trigger).toHaveAttribute('aria-expanded', 'false');
    await userEvent.click(trigger);
    await expect(trigger).toHaveAttribute('aria-expanded', 'true');
    await waitFor(() => expect(card.getByText('This cannot be undone.')).toBeVisible());
    const stop = await card.findByText('spacedock-compass --port 6226 --stop');
    const forget = card.getByText('spacedock-compass --port 6226 --forget');
    await expect(
      stop.compareDocumentPosition(forget) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    const deletes = within(card.getByRole('list', { name: 'Deletes' }));
    await expect(deletes.getByText('Learned context limits')).toBeVisible();
    await step('The reader sees which progress check history Forget deletes', async () => {
      await expect(
        deletes.getByText('Discard records and progress check history on matched annotations'),
      ).toBeVisible();
    });
    await step('The reader sees that Forget deletes saved Work map item states', async () => {
      await expect(
        deletes.getByText('Saved Work map item states used in the session summary'),
      ).toBeVisible();
    });
    await step('The reader sees that Forget deletes saved tracker status names', async () => {
      await expect(deletes.getByText('Saved Work map tracker status names')).toBeVisible();
    });
    await expect(card.getByRole('list', { name: 'Deletes' })).toBeVisible();
    await expect(card.getByRole('list', { name: 'Keeps' })).toBeVisible();
    await expect(
      canvasElement.querySelector('[role="dialog"], [role="alertdialog"], [aria-modal]'),
    ).toBeNull();
    await expect(card.queryByRole('button', { name: 'Done' })).toBeNull();
  },
};

const ForgetCommandsCopied: Story = {
  play: async ({ canvas }) => {
    const card = within(canvas.getByRole('region', { name: 'Your data' }));
    await userEvent.click(card.getByRole('button', { name: 'Forget everything' }));
    await userEvent.click(await card.findByRole('button', { name: 'Copy' }));
    await waitFor(() => expect(card.getByText('Commands copied.')).toBeVisible());
    await expect(card.queryByText(/Could not copy/)).toBeNull();
    await expect(copied).toEqual([
      'spacedock-compass --port 6226 --stop\nspacedock-compass --port 6226 --forget',
    ]);
    await expect(posted).toHaveLength(0);
  },
};

const ForgetClipboardRefused: Story = {
  args: { copy: 'refused' },
  play: async ({ canvas }) => {
    const card = within(canvas.getByRole('region', { name: 'Your data' }));
    await userEvent.click(card.getByRole('button', { name: 'Forget everything' }));
    await userEvent.click(await card.findByRole('button', { name: 'Copy' }));
    await waitFor(() =>
      expect(
        card.getByText('Could not copy. Select the commands above to copy them.'),
      ).toBeVisible(),
    );
    await expect(card.queryByText('Commands copied.')).toBeNull();
    await expect(copied).toEqual([]);
  },
};

const ForgetPortUnavailable: Story = {
  args: { port: 'missing' },
  play: async ({ canvas }) => {
    const card = within(canvas.getByRole('region', { name: 'Your data' }));
    await userEvent.click(card.getByRole('button', { name: 'Forget everything' }));
    await waitFor(() =>
      expect(
        card.getByText(
          'Compass could not read the dashboard port. Use the port you started it with.',
        ),
      ).toBeVisible(),
    );
    await expect(card.queryByRole('button', { name: 'Copy' })).toBeNull();
    await expect(card.queryByText(/spacedock-compass --port/)).toBeNull();
  },
};

const ForgetPortLoading: Story = {
  args: { port: 'loading' },
  play: async ({ canvas }) => {
    const card = within(canvas.getByRole('region', { name: 'Your data' }));
    await userEvent.click(card.getByRole('button', { name: 'Forget everything' }));
    await waitFor(() => expect(card.getByText('Reading the dashboard port.')).toBeVisible());
    await expect(card.queryByRole('button', { name: 'Copy' })).toBeNull();
    await expect(card.queryByText(/could not read the dashboard port/i)).toBeNull();
  },
};

export const AiUseAndPause: Story = inTurn(meta, {
  'ai use on': AiUseOn,
  'ai use paused': AiUsePaused,
  'ai pause refused': AiPauseRefused,
});

export const PauseStillStarting: Story = inTurn(meta, {
  'search still starting': SearchStillStarting,
  'check still starting': CheckStillStarting,
  'summary still starting': SummaryStillStarting,
  'pending check without annotations': PendingCheckWithoutAnnotations,
});

export const UpdateCheckStates: Story = inTurn(meta, {
  'update checks off': UpdateChecksOff,
  'update answer does not confirm the change': UpdateAnswerDoesNotConfirmTheChange,
  'update checks disabled for this run': UpdateChecksDisabledForThisRun,
  'update checks disabled in this build': UpdateChecksDisabledInThisBuild,
  'update store refuses': UpdateStoreRefuses,
});

export const PullRequestReadStates: Story = inTurn(meta, {
  'pull request read on': PullRequestReadOn,
  'pull request read off': PullRequestReadOff,
  'pull request read flag off': PullRequestReadFlagOff,
  'pull request read unavailable': PullRequestReadUnavailable,
  'pull request read refusal': PullRequestReadRefusal,
  'pull request read shows the reply': PullRequestReadShowsTheReply,
});

export const SettingsCompassCannotRead: Story = inTurn(meta, {
  'ai settings unreadable': AiSettingsUnreadable,
  'board settings are stale': BoardSettingsAreStale,
  'board settings are withdrawn': BoardSettingsAreWithdrawn,
  'prompt settings fail but ai pause is available': PromptSettingsFailButAiPauseIsAvailable,
});

export const SummaryStates: Story = inTurn(meta, {
  'summaries off': SummariesOff,
  'summaries unreadable': SummariesUnreadable,
  'summaries at the daily limit': SummariesAtTheDailyLimit,
  'summaries refused': SummariesRefused,
  'summaries partial preference': SummariesPartialPreference,
  'summaries refresh failed after resume': SummariesRefreshFailedAfterResume,
});

export const NotificationStates: Story = inTurn(meta, {
  'notifications granted': NotificationsGranted,
  'notifications denied': NotificationsDenied,
  'notifications unavailable': NotificationsUnavailable,
  'native notifications': NativeNotifications,
  'notifications not yet asked': NotificationsNotYetAsked,
  'notification permission pending': NotificationPermissionPending,
  'notification permission dismissed': NotificationPermissionDismissed,
});

export const PlanUsageStates: Story = inTurn(meta, {
  'plan usage allowed': PlanUsageAllowed,
  'plan usage declined': PlanUsageDeclined,
  'plan usage unavailable': PlanUsageUnavailable,
  'plan usage decline for this tab': PlanUsageDeclineForThisTab,
});

export const SavingASwitch: Story = inTurn(meta, {
  'saving ai pause': SavingAiPause,
  'saving summaries': SavingSummaries,
  'saving pull request read': SavingPullRequestRead,
  'saving update checks': SavingUpdateChecks,
});

export const BeforeTheBoardAnswers: Story = inTurn(meta, {
  'browser settings loading': BrowserSettingsLoading,
  'browser settings initial failure': BrowserSettingsInitialFailure,
});

export const ForgetCommands: Story = inTurn(meta, {
  'forget commands copied': ForgetCommandsCopied,
  'forget clipboard refused': ForgetClipboardRefused,
  'forget port unavailable': ForgetPortUnavailable,
  'forget port loading': ForgetPortLoading,
});
