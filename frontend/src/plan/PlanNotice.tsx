import { type ReactNode, useId } from 'react';
import { PLAN_WORDS, SHOWN } from '../language/glossary';
import { cn } from '../lib/utils';
import { PLAN_GUIDE_URL } from './setupPrompt';

const pageLayout =
  'mx-auto max-w-5xl px-4 py-6 leading-relaxed [overflow-wrap:anywhere] sm:px-8 sm:py-8';

export function RefusedPlanPage({ reason }: { readonly reason: string }) {
  const detail: Readonly<Record<string, string>> = {
    'malformed settings': 'The Plan settings did not have the expected format.',
    'could not identify a private root':
      'Compass could not identify a private root in the Plan settings.',
    'settings are inside a repository': 'Keep the Plan settings outside a Git repository.',
    'symbolic link': 'The Plan settings file is a symbolic link.',
    'hard link': 'The Plan settings file has another name.',
    private: 'The Plan settings file is marked private.',
    'not an owned regular file': 'Use a regular Plan settings file you own.',
    'over the byte cap': 'The Plan settings file exceeds the size limit.',
    'file changed before it could be read': 'The Plan settings file changed during the read.',
    'guarded plan reads are unavailable on this platform':
      'Compass cannot read Plan settings on this platform.',
  };
  const known = Object.hasOwn(detail, reason);
  // Only the platform refusal is one no edit to the file can fix, so it gets no next step.
  const fixable = reason !== 'guarded plan reads are unavailable on this platform';
  return (
    <PlanNotice
      next={
        fixable ? (
          <>
            <p className="m-0 text-muted-foreground">
              Compass reads compass-plan.json from your Compass home, which is ~/.compass unless you
              set COMPASS_HOME. Plan updates once the file is fixed.
            </p>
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
          </>
        ) : undefined
      }
    >
      {known ? detail[reason] : 'The Plan settings could not be read.'}
    </PlanNotice>
  );
}

/* A Plan page that has no plan to draw: the heading and one sentence, as a region named Plan. */
function PlanNotice({
  children,
  next,
}: {
  readonly children: ReactNode;
  readonly next?: ReactNode;
}) {
  const headingId = useId();
  return (
    <section
      aria-labelledby={headingId}
      data-next-view-body="plan"
      className={cn(pageLayout, 'grid gap-3')}
    >
      <h1 id={headingId} className="m-0 text-hero leading-tight font-extrabold">
        {SHOWN.plan}
      </h1>
      <p className="m-0 text-muted-foreground">{children}</p>
      {next}
    </section>
  );
}

export function PlanReadFailed() {
  return (
    <PlanNotice>Compass could not read the plan. It tries again on the next refresh.</PlanNotice>
  );
}
