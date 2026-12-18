import { GLOSSARY } from '../language/glossary';
import { useLayoutEffect, useRef, useState } from 'react';
import { Popover as PopoverPrimitive } from '@base-ui/react/popover';
import { compatSessKey } from '../api/identity';
import { buttonVariants } from '../ui/button';
import { Icon } from '../ui/icons';
import { Popover, PopoverContent } from '../ui/popover';
import { useFocusKey } from '../controls';
import { holdsUnclassifiable } from '../store/codexHolds';
import { sessionGoalCandidate } from '../sessions/intent';
import {
  goalKey,
  promptClip,
  promptMenu,
  promptChoices,
  SESSION_GOAL,
  supportsPromptChoices,
} from './derive';
import { choosePrompt } from './edit';
import { closePromptMenu, loadPromptChoices } from './prompts';
import { usePanel } from './useIntent';

/* Two different absences, said apart. A long session's focused record holds only its newest events, so
   the reader's own prompts can all lie outside it; that is a limit of what is read, not a claim that
   none were written. */
const EMPTY_NONE = 'No usable prompts were found in the parts of this session Compass read.';
const EMPTY_FAILED =
  'Compass could not read your prompts from this session. Type a goal or press Refresh.';
/* Enough of a prompt to tell two apart, as the designer's item shows it; the whole prompt stays in its title. */
const PROMPT_SHOWN = 140;

/* A button that opens a list, as the design draws it, and not a select: nothing here holds a value, because
   the chosen prompt shows in the goal and its source line. The popup opens before the async read, because a
   request made after that read loses the click's user activation, and stays the same popup while the
   prompts load and across board revisions. */
export function PromptSelect({
  compact = false,
  offerWithoutCandidates = false,
}: {
  readonly compact?: boolean;
  readonly offerWithoutCandidates?: boolean;
}) {
  const { ctx, input, session, projectKey } = usePanel();
  const menu = promptMenu(input);
  const stated = sessionGoalCandidate(session);
  const texts = new Map([
    ...(stated ? [[SESSION_GOAL, stated.text] as const] : []),
    ...promptChoices(ctx.held, input.contexts, session).map(
      (choice) => [choice.factId, choice.text] as const,
    ),
  ]);
  const supported = supportsPromptChoices(session);
  const read = ctx.held.prompts.get(compatSessKey(session));
  const unclassifiable = holdsUnclassifiable(session, read?.holdVersion);
  const bounded = !unclassifiable && read?.bounded;
  const ambiguous = !unclassifiable && read?.ambiguous;
  /* One label whatever the box holds: the face used to change to "Replace with your prompt", which made the
     control read as two. */
  const face = GLOSSARY.useYourPrompt.plain;
  const [open, setOpen] = useState(false);
  const focusKey = `${goalKey(session)}:prompt`;
  const ref = useFocusKey<HTMLButtonElement>(ctx.shell.controls.focusLane, focusKey);
  const list = useRef<HTMLDivElement>(null);
  const lastFocusedOption = useRef<HTMLElement | null>(null);
  useLayoutEffect(() => {
    const option = lastFocusedOption.current;
    if (
      open &&
      option &&
      !option.isConnected &&
      option.ownerDocument.activeElement === option.ownerDocument.body
    ) {
      list.current?.focus();
      lastFocusedOption.current = null;
    }
  });

  // A last offer disappearing must state the absence in the popup the reader already opened.
  if (!menu.visible && !open && !offerWithoutCandidates) return null;
  const absent = (value: string, text: string) => (
    <div
      role="option"
      aria-selected={false}
      aria-disabled="true"
      data-value={value}
      className="px-3.5 py-2 text-body text-muted-foreground"
    >
      {text}
    </div>
  );
  return (
    <div
      className={`next-intent-prompt-pick flex min-w-0 max-w-full ${compact ? '' : 'ms-auto w-[18rem] max-[760px]:w-full'}`}
    >
      <Popover
        open={open}
        onOpenChange={(next) => {
          setOpen(next);
          if (next && supported) void loadPromptChoices(ctx, input, projectKey);
          if (!next) closePromptMenu(ctx, session);
        }}
      >
        <PopoverPrimitive.Trigger
          ref={ref}
          data-slot="prompt-trigger"
          className={`${buttonVariants({ variant: 'default' })} next-intent-prompt-select w-full justify-between gap-2 font-medium`}
          data-next-cockpit-prompt-select
          data-next-focus={focusKey}
          aria-label={face}
          aria-haspopup="listbox"
          aria-busy={menu.pending}
          title={face}
        >
          {face}
          <Icon
            name="caret-down"
            size={10}
            className="pointer-events-none shrink-0 text-muted-foreground"
          />
        </PopoverPrimitive.Trigger>
        <PopoverContent align="end" className="p-0 px-0 py-1 w-[min(24rem,calc(100vw-32px))]">
          <div className="px-3.5 pt-2.5 pb-1 text-label text-muted-foreground">
            Your prompts in this session
          </div>
          <div
            ref={list}
            role="listbox"
            tabIndex={-1}
            aria-label="Your prompts in this session"
            aria-busy={menu.pending}
          >
            {!menu.pending && bounded
              ? absent(
                  '__bound',
                  'The prompt search reached its limit. Older prompts may be outside this read.',
                )
              : null}
            {!menu.pending && ambiguous
              ? absent('__ambiguous', GLOSSARY.ambiguousPrompts.plain)
              : null}
            {menu.pending
              ? absent('__loading', 'Loading your prompts')
              : menu.options.length
                ? menu.options.map((option) => {
                    /* The option's `label` is pinned by the recorded answers, so the menu splits its name and
                   time off it and takes the longer text from the choice it names, rather than widening the
                   option shape those answers compare. */
                    const sep = option.label.indexOf(' — ');
                    const head = sep >= 0 ? option.label.slice(0, sep) : '';
                    const whole = texts.get(option.value);
                    const body =
                      whole !== undefined
                        ? promptClip(whole, PROMPT_SHOWN)
                        : sep >= 0
                          ? option.label.slice(sep + 3)
                          : option.label;
                    return (
                      <button
                        type="button"
                        role="option"
                        aria-selected={false}
                        key={option.value}
                        data-value={option.value}
                        onFocus={(event) => {
                          lastFocusedOption.current = event.currentTarget;
                        }}
                        className="box-border block w-full min-h-[44px] cursor-pointer border-0 bg-transparent px-3.5 py-2 text-start text-body text-foreground hover:bg-accent hover:text-accent-foreground focus-visible:bg-accent focus-visible:outline-none"
                        onClick={() => {
                          choosePrompt(
                            ctx,
                            input,
                            option.value,
                            promptChoices(ctx.held, input.contexts, session),
                          );
                          setOpen(false);
                          closePromptMenu(ctx, session);
                        }}
                      >
                        {head ? (
                          <>
                            <span className="block text-label text-muted-foreground">
                              {head}
                            </span>{' '}
                          </>
                        ) : null}
                        <span
                          className="line-clamp-3 [overflow-wrap:anywhere]"
                          data-authored
                          title={whole ?? body}
                        >
                          {body}
                        </span>
                      </button>
                    );
                  })
                : !ambiguous
                  ? absent(
                      '__empty',
                      menu.failed || !supported || unclassifiable ? EMPTY_FAILED : EMPTY_NONE,
                    )
                  : null}
          </div>
        </PopoverContent>
      </Popover>
    </div>
  );
}
