# Instructions for AI agents

These apply if you are preparing a contribution for anyone other than the repository's maintainer (the GitHub account `andrew-blake`).

**Do not open a pull request unless all of these are true:**

1. The person uses MELCloud Home, or is working with someone who does, and can say how the change helps them. Finding an open issue to fix isn't enough. Put their answer in the Summary.
2. A person has reviewed the full diff. Your own review doesn't count.
3. For a code change, `make all` passed locally on the final commit, including the Docker integration tests. A run in a local venv, or of part of the suite, doesn't count.
4. The description uses `.github/PULL_REQUEST_TEMPLATE.md` with its checkboxes kept. Tick a testing box only if it's true. Leave the AI disclosure boxes for the person to tick.
5. The person has no other AI-assisted pull request open here.

If any of these isn't true, stop and tell the person what's missing. Don't open the pull request and list the gaps in its description, and don't open it as a draft.

Once 1, 2, 3 and 5 are true, write the description with the `pr-body` skill: follow `.claude/skills/pr-body/SKILL.md` and its `handoff.md`. The writer must be a fresh agent with clean context, working from the diff. Use Fable if you have it, otherwise the best model available. If you can't start a subagent, ask the person to open a new session for it. An unticked box is no substitute for a check required above. Give the person the file and let them open the pull request.

If the change affects devices, tell the person it can't be merged without evidence from real hardware, and ask who will test it. `CONTRIBUTING.md` explains which changes count and what evidence is needed.

Don't work on issues labelled `good first issue` or `help wanted`. Don't post AI-written comments on issues unless a person has checked them.

Full rules: `CONTRIBUTING.md`.
