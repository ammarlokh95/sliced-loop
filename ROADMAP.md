# Roadmap

Planned changes not yet built. When one ships, move it to `CHANGELOG.md` under its
version and delete it here.

Nothing is planned right now. The heurel-ai lessons (Phases 4–5b, Dec 2026) shipped in
1.4.0; see `CHANGELOG.md`.

## What worked in heurel-ai (keep it)

- **Supervisor review against written acceptance criteria.** Rigour on core work came from
  separating the agent that builds from the agent that accepts. Unprompted, the review produced:
  - a 20,000-case differential test against the old implementation, with every difference
    explained;
  - a byte-identical check that nothing changed with the feature flag off;
  - an enforced 95% coverage threshold.

  A single agent working fast tends to stop at "tests pass".
- **Self-splitting (1.3.0).** Oversized tasks were handed in as tested parts. Every criterion
  not reached moved to a follow-up task, and the supervisor checked that none was dropped.
  Scope never got lost.
- **State lives in files.** Both agents hit the 5-hour usage limit mid-phase. A
  `SendMessage` to the same supervisor resumed it with nothing redone.
- **The contract keeps the trees in step.** Frontend tasks built only from
  `capabilities/<service>/`, and the backend and frontend never disagreed about an API.
- **Parallel phases.** An 11-task phase finished in one overnight run.
