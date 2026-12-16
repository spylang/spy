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
