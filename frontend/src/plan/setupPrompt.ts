/* The prompt a reader pastes into their coding agent to set up the plan board. It is the fence under
   "Let your agent set it up" in docs/how-to/05-plan-board.md, held equal by setupPrompt.test.ts, so
   the guide stays the prose and the page never drifts from it. */
export const PLAN_SETUP_PROMPT = `Please set up the Compass plan board for me.

1. Read https://raw.githubusercontent.com/spacedock-dev/compass/main/docs/how-to/05-plan-board.md
   and follow the steps for plan files, GitHub or Linear.
2. Ask which sources I use. For GitHub, ask which milestone, parent issue or project to read.
   For Linear, ask for its workspace, project and any project milestone. Check which
   settings the installed Compass version supports for that tracker. For files, ask where they live
   and read them to learn their formats. Ask about anything you cannot tell from the sources I gave you.
3. Show me the compass-plan.json you plan to write before saving it. It is the only file you may
   create or change. Don't edit, move or commit my plan files or anything in my repositories.
4. Run --diagnose to check the declarations and whether Compass can find the CLI.
   Open Plan and check Sources to see whether the tracker read succeeded.
5. Ask me to open Plan on the dashboard and tell you whether it looks right.
6. Explain the optional session summary, including what it sends. Turn it on only if I say yes.

When you're done, tell me what you set up and anything Compass refused.`;

/* The public copy of the same guide, for the reader who would rather set it up by hand. */
export const PLAN_GUIDE_URL =
  'https://github.com/spacedock-dev/compass/blob/main/docs/how-to/05-plan-board.md';
