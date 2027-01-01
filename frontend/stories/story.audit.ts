import budget from '../first-layer-budget.json';
import { auditContrast, formatFailures, settled, unexpectedlyUnmeasured } from './a11y.audit';
import { auditCalm } from './calm.audit';

/* What every story is held to in the state it ends in, and what a story that moves from one variant's
   state to the next calls at the end of each step: 4.5:1 for text, 3:1 for large text and glyphs, no
   text that could not be measured, and the calm check unless the budget exempts the story. */
export async function auditState(storyId: string): Promise<void> {
  await settled();
  const report = auditContrast(document.body);
  const problems: string[] = [];
  if (report.failures.length) problems.push(formatFailures(report));
  const unmeasured = unexpectedlyUnmeasured(report);
  if (unmeasured.length)
    problems.push(
      'Text the audit cannot measure (add it to UNMEASURED_ALLOWED with the reason, or fix it)',
      ...unmeasured,
    );
  if (!budget.stories.some((legacy) => legacy === storyId))
    problems.push(...auditCalm(document.body));
  if (problems.length) throw new Error(`${storyId}\n${problems.join('\n')}`);
}
