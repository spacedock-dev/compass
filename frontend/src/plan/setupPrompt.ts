/* The prompt a reader pastes into their coding agent to set up Work map. It is the fence under
   "Let your agent set it up" in docs/how-to/05-plan-board.md, held equal by setupPrompt.test.ts, so
   the guide stays the prose and the page never drifts from it. */
export const PLAN_SETUP_PROMPT = `Please set up Work map in Compass for me.

1. Find the Compass launcher I use and run it with --version. Read the guide for that version at
   https://raw.githubusercontent.com/spacedock-dev/compass/v<version>/docs/how-to/05-plan-board.md
   and use main in place of v<version> only if that address fails. Follow its steps for plan
   files (under Set it up yourself), GitHub or Linear. Use only the settings that guide lists.
2. Ask which sources I use. For GitHub, ask which milestone, parent issue or project to read.
   For Linear, ask for its workspace, project and any project milestone. Tell me how each lays
   out: a milestone lists its items under the goal, while a project's milestones or a parent
   issue's sub-issues with children become steps. For files, ask where they live and read them
   to learn their formats. Ask about anything you cannot tell from the sources I gave you.
3. For a GitHub project or a Linear source, map my status names in words. Map the status for
   work that is built but not shown yet to done.
4. Tell me each item shows its issue's first paragraph and Done when checklist. Set
   "issue_text": false on any source where I don't want that.
5. Show me the compass-plan.json you plan to write before saving it. It is the only file you may
   create or change. Don't edit, move or commit my plan files or anything in my repositories.
6. Run --diagnose and fix anything Plan settings refuses.
   Open Work map and check Sources to see whether each read finished, or ask me what it says.
   Then run --diagnose again and map any status it lists as not in your words map.
7. Ask me to open Work map on the dashboard and tell you whether it looks right.
8. If I use plan files, explain the optional session summary, including what it sends. Turn it
   on only if I say yes.

When you're done, tell me what you set up and anything Compass refused.`;

/* The public copy of the same guide, for the reader who would rather set it up by hand. */
export const PLAN_GUIDE_URL =
  'https://github.com/spacedock-dev/compass/blob/main/docs/how-to/05-plan-board.md';
