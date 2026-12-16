# `spy inspect` development workflow

Unlike the rest of the SPy repository, this subproject is mostly vibecoded and follows
spec-driven development.

These instructions apply only to `spy/inspect/`. The repository-level `AGENTS.md` still
applies unless explicitly overridden here.

## Living specification

`spy/inspect/SPEC.md` is the authoritative specification of the intended behavior of this tool.

- Always read the specification before working on this subproject.
- When a user request introduces or changes behavior, update the specification first, then implement the change.
- Keep the specification, implementation and tests consistent.
- Bug fixes that restore specified behavior and refactorings that preserve behavior do not require specification changes.
- Never silently change the specification to justify existing implementation behavior.
- Ask for clarification before making significant unspecified product decisions.

## Specification style

- Describe what the tool does, not how it is implemented.
- Keep the specification concise, structured and unambiguous.
- Integrate new requirements into the appropriate existing sections.
- Remove or revise obsolete requirements.
- Describe the current intended behavior, not the history of changes.
- Do not use the specification as a changelog, TODO list or scratchpad.

## Definition of done

A change is complete when the specification, implementation and tests are consistent with each other.


## Incremental development

`SPEC.md` contains both active and planned requirements.

- Requirements prefixed with `PLANNED:` describe intended future behavior.
- All other requirements are active and must be satisfied by the implementation.
- Read planned requirements to understand the intended direction of the project, but do not implement them unless explicitly requested.
- When implementing a planned requirement, refine its wording if necessary and remove the `PLANNED:` prefix.
- Planned requirements may be revised or removed as the project evolves.
- Design with planned requirements in mind, but implement only active requirements.


## Testing

Tests should live inside `spy/inspect` and be segragated from the general test suite.

<ai>
The test suite must stay fast, because a quick feedback loop is important. The whole
`spy/inspect` suite should run in a few seconds.

- Do not compile programs which use the stdlib (`range`, `print` of many types,
  string methods, ...) in tests: it redshifts big parts of the stdlib and takes more than
  one second for each program. Use the helpers of `_testing_helpers` instead, e.g.
  `Dummy.repeat(n)` instead of `range(n)` in a `for` loop.
- `pilot.press` waits for the process to be idle after each key, which takes about 0.07
  seconds per key. In `test_app.py` use the helper `press(pilot, *keys)` instead: it
  waits for the pending messages of the widgets, which is about 20 times faster.
- Starting an app takes time too. Prefer a few tests which check many related things,
  with the same program, over many tiny tests, each with its own app and its own
  compilation. Use `TestApp.reset()` to go back to the initial state between two
  scenarios.
- When you add a test, check its time with `pytest --durations=10`.
</ai>
