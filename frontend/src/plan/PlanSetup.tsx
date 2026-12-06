import { useId } from 'react';
import { useKeyedValue, useControls } from '../controls/kit';
import { PLAN_WORDS, SHOWN } from '../language/glossary';
import { cn } from '../lib/utils';
import { Button } from '../ui/button';
import { Icon } from '../ui/icons';
import { PLAN_GUIDE_URL, PLAN_SETUP_PROMPT } from './setupPrompt';

const COPY_CUE = 'plan-setup-copy';

/* What Plan shows before a settings file exists: what the page is for, and the prompt that has the
   reader's coding agent write the file. It never reports on a plan, so it carries no count and no
   word that reads as "your plan is empty". The "Copied" cue lives with the other copy cues, so a
   refresh that repaints the page does not take it back. */
/* The Work map prototype passes its own words; the Plan page keeps today's. */
export function PlanSetup({
  heading = SHOWN.plan,
  intro = 'The plan board shows your goals, the lanes of work serving each one, and the questions waiting on you. It reads plan files, GitHub through gh and Linear through linear.',
  setUp = PLAN_WORDS.setUpPlanBoard,
}: {
  readonly heading?: string;
  readonly intro?: string;
  readonly setUp?: string;
} = {}) {
  const headingId = useId();
  const setupId = useId();
  const controls = useControls();
  const cue = useKeyedValue(controls.cues, COPY_CUE);
  const label = cue === 'copied' ? 'Copied' : cue === 'failed' ? 'Copy unavailable' : 'Copy';

  const copy = async () => {
    const announceKey = `plan-setup-copy#${String(controls.press())}`;
    try {
      const clipboard = controls.clipboard();
      if (!clipboard) throw new Error('clipboard unavailable');
      await clipboard.writeText(PLAN_SETUP_PROMPT);
    } catch {
      controls.cues.remember(COPY_CUE, 'failed');
      controls.announce(announceKey, 'The setup prompt could not be copied');
      return;
    }
    controls.cues.remember(COPY_CUE, 'copied');
    controls.announce(announceKey, 'Copied the setup prompt');
  };

  return (
    <section
      aria-labelledby={headingId}
      data-next-view-body="plan"
      className={cn(
        'mx-auto grid max-w-5xl gap-4 px-4 py-6 leading-relaxed [overflow-wrap:anywhere] sm:px-8 sm:py-8',
      )}
    >
      <h1 id={headingId} className="m-0 text-hero leading-tight font-extrabold">
        {heading}
      </h1>
      <p className="m-0 max-w-[var(--measure)] text-muted-foreground">{intro}</p>
      <h2 id={setupId} className="m-0 mt-2 text-title font-bold">
        {setUp}
      </h2>
      <p className="m-0 max-w-[var(--measure)] text-muted-foreground">
        Paste this into a Claude Code or Codex session and your agent will write the settings file
        with you.
      </p>
      <div
        role="group"
        aria-labelledby={setupId}
        className="grid gap-2 rounded-card border border-[var(--rule)] bg-[var(--status-ended-bg)] p-4"
      >
        <pre className="m-0 overflow-x-auto font-[family-name:var(--sans)] text-label leading-relaxed whitespace-pre-wrap">
          {PLAN_SETUP_PROMPT}
        </pre>
        <div>
          <Button type="button" emphasis="primary" className="gap-2" onClick={() => void copy()}>
            <Icon name="copy" />
            {label}
          </Button>
        </div>
      </div>
      <p className="m-0">
        <a
          href={PLAN_GUIDE_URL}
          target="_blank"
          rel="noopener noreferrer"
          className="text-foreground underline underline-offset-[3px]"
        >
          {PLAN_WORDS.readTheGuide}
        </a>
      </p>
    </section>
  );
}
