import { expect, it } from 'vitest';
import matrix from '../../test/fixtures/paseo-steps.json';
import { openSessionTechnicalTab } from '../../test/sessionTechnical';
import { STEPS, type StepName } from './nextStep';
import { contextRoute, mountDrift } from './testing';
import { eachCase } from '../../test/cases';

// test_paseo derives the panel and terminal from these same saved words, facts and work rows.
const { base } = matrix;
it(
  'a reader sees the same card and evidence actions in Paseo',
  eachCase(matrix.cases, async (item) => {
    const row = {
      ...base.row,
      ...item.row,
      annotation_assessment: item.unchecked ? null : { ...base.assessment, ...item.assessment },
    };
    const page = mountDrift({
      hash: `#n=session:alpha%2Fapp:${row.harness}:s1`,
      payload: {
        sessions: [row],
        reading: item.reading ?? base.reading,
        reading_routes: item.routes ?? base.routes,
      },
      routes: {
        '/api/project-context': contextRoute(item.facts ?? base.facts, item.work ?? base.work),
      },
    });
    await page.settle();
    await page.settle();
    const card = document.querySelector('[data-next-progress-answer] [data-next-step-line]');
    expect(card?.querySelector('p')?.textContent).toBe(
      `Next step · ${STEPS[item.step as StepName].sentence}`,
    );
    expect(card?.getAttribute('data-next-step-control')).toBe(item.control);
    if (item.unchecked) return;
    await openSessionTechnicalTab('Evidence');
    const lines = [...document.querySelectorAll('[data-next-result-row]')].filter((line) =>
      line.querySelector('[data-next-step-line]'),
    );
    expect(lines.map((line) => line.getAttribute('data-next-result-row'))).toEqual(
      Object.keys(item.lines),
    );
    for (const [index, line] of lines.entries()) {
      const lineStep = Object.values(item.lines)[index] as StepName;
      const action = line.querySelector('[data-next-step-line]');
      expect(action?.getAttribute('data-next-step-control')).toBe(
        lineStep === 'excerptGoal' ? 'goal-editor' : 'none',
      );
      expect(action?.querySelector('p')?.textContent).toBe(
        `Next step · ${STEPS[lineStep].sentence}`,
      );
    }
  }),
);
