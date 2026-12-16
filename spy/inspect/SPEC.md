# `spy inspect` - Specification

## Overview

`spy inspect` is an interactive TUI tool for exploring SPy programs and inspecting the
intermediate representations produced by the SPy compiler.

## Goals

- Make it easy to understand how SPy programs are compiled.
- Provide visibility into the different compilation stages.

## Non-goals

- Being a full-featured IDE.
- Replacing the SPy command-line interface.
- Supporting languages other than SPy.

## User interface

### Entry point

- It's a subcommand of the `spy` CLI: `spy inspect /path/to/file.spy`.

### General layout

- The interface consists of two panes: on the left you see the original source, on the
  right inspects a specific stage of the compilation pipeline.

- By default it shows the output of `spy redshift`.

- Each pane has a title line above it, which shows the name of the file and the
  stage which the pane displays, e.g. `test.spy · source` and `test.spy · redshift`.

- The user can focus either pane and navigate inside.

- Navigation is line-based: The other pane updates accordingly, trying to "follow" the
  navigation so that at each time they show corresponding parts.  If a line is too long,
  the user can scroll left/right.

- There should be some visual indication linking the the active line of a pane to the
  corresponding lines of the other pane. Keep in mind that there could be 1-to-many
  relationships (e.g., a single source line is lowered to multiple redshifted lines).

- The active line is highlighted in both panes: strongly in the focused pane, more
  weakly in the other one. The lines of the redshift pane which come from the active
  source line have a secondary highlight. A line which has no corresponding line in the
  other pane (e.g. a blank line, or a global variable which is not part of the redshift
  output) is not linked: the other pane shows no highlight at all.

- The user can temporarily maximize one pane and hide the other.

- A status bar at the bottom of the window shows the global pretty level, and the
  number and pretty level of the active source line, e.g. `global: P5 │ line 3: P4
  (override) │ ? help`. A set of rules which is not one of `-P0` ... `-P5` is shown as
  `custom`. If the active line has no redshifted code (e.g. a blank line), no level is
  shown for it.

- `?` opens a help window which lists the keybindings and the pretty levels. It is
  closed by `?`, `Esc` or `q`. While a window (help or rule checklist) is open, the
  other keys do not act on the panes.

- PLANNED: node-based navigation: in each moment there is an active node: the user can
  go to the next/prev statement, next/prev sub-expression, etc.

- PLANNED: parse, astcompile and support for `--format ast`

### Keybindings

- `Up` / `Down` (also `k` / `j`): move the active line of the focused pane.
  `PgUp` / `PgDn` and `Home` / `End` move faster.
- `Ctrl+Left` / `Ctrl+Right` (also `,` / `.`): scroll the focused pane horizontally.
- `Tab`: switch the focused pane.
- `m`: maximize the focused pane, or restore the two-pane layout.
- `Right` / `Left` (also `e` / `c`): expand / collapse the active line, see
  "Redshift pane".
- `Shift+Right` / `Shift+Left` (also `E` / `C`): expand / collapse the whole module.
- `0` to `5`: set the global pretty level, like `-P<N>`. There is one key for each level
  of `--pretty`, so the range follows the compiler.
- `p` / `P`: open the checklist of the pretty rules, for the active line / for the
  whole module.
- `r`: remove the override of the active line. `R`: remove all the overrides.
- `t`: toggle between the dark and the light color theme.
- `?`: show the help. `q`: quit.
- Ctrl and Shift are used only together with the arrows: plain arrows act on the
  active line, Shift acts on the whole module, Ctrl moves the view and changes
  nothing.

### Source code pane

- The user can view the code and navigate around.

- The view supports SPy syntax highlighting.

- Both panes use the same color theme, based on GitHub's. The theme is dark by
  default, and the user can toggle it to the light one.

- PLANNED: the user can toggle colorization (as in `spy colorize`)

- PLANNED: search, and filter by function/class/fqn/etc.

- PLANNED: the user can execute and/or compile, and there is a way to see the output

- PLANNED: multi file navigation, in case of programs with more than one .spy file

### Redshift pane

- The user can toggle individual `--pretty` rules, and/or enable various pretty levels
  (see `spy --pretty=help`).

- Toggling pretty rules does NOT trigger a recompilation/re-redshift: it should just
  repain the pane.

- The user can change pretty rules globally or per line. The main goal is to be able to
  see step by step how a statement is lowered, by switching across pretty levels.

- A line is a source line: an override of a source line applies to all the redshifted
  lines which come from it. It works the same when the active line is in the source
  pane.

- Overrides are kept when the global rules change. A line with an override is marked
  in the gutter. The status bar shows the global level and the level of the active
  line.

- The rules, their levels and their descriptions are not duplicated in the tool: they
  are read from the pretty-printing backend of the compiler, i.e. what `spy --pretty=help`
  shows. The number of levels, and so the digit keys, follows it.

- The gutter is a narrow column on the left of each pane, which does not scroll
  horizontally. A source line with an override is marked with `●` in the source pane and
  in all the redshift lines which come from it.

- The rule checklist (`p` / `P`) shows all the rules, grouped by level and with a
  short description. `Space` toggles the rule under the cursor, the digit keys `0` to
  `5` select exactly the rules of that level, like `-P<N>`, `Enter` applies the choice
  and `Esc` cancels. For `p` the result becomes the override of the active line,
  for `P` it replaces the global rules.

- Changing the rules of a line to exactly the global rules removes its override: the
  line follows the global rules again. Rules cannot be changed for a line which has no
  redshifted code: the tool shows a message instead.

- After a change of the rules, the active source line stays the same. If the
  redshift pane was focused, its active line stays at the same position inside the lines
  of that source line, when possible.

- Levels work like a tree: "expand" shows a more lowered version, "collapse" shows a
  prettier one. One step changes one level of `--pretty`, whatever the current set of
  rules is: expand disables all the enabled rules of the highest level which has an
  enabled rule, collapse enables all the disabled rules of the lowest level which has a
  disabled rule.

- Expand and collapse skip the steps which do not change what is displayed: for the
  active line when it is changed alone, for the whole module when the global rules are
  changed. They go on to the next step which changes it, e.g. `x += 1` looks the same
  at levels 2, 3 and 4, so one step goes through all of them. If no step changes it,
  nothing happens.

- PLANNED: the user can change pretty rules PER NODE, once we implement node-based
  navigation


## Features

### Compilation

- The tool compiles the source code using the SPy compiler.
- Compilation errors are displayed in a human-readable format.
- The module is compiled once, when the tool starts.
- If the compilation fails, the tool still starts: the right pane shows the error
  instead of the redshifted code and its title says `compile error`. The source pane
  works as usual and starts on the line of the error. The error is shown with the
  same colors as in the terminal, adapted to the color theme. Each part of the error
  which points to a location in the file (a frame of the traceback, or an annotation such
  as "function defined here") is linked to the source line of that location, like
  redshifted code: moving onto it in the right pane moves the source pane there, and
  moving onto a source line highlights all the parts of the error which point to it. The
  other lines of the error are not linked. The pretty-rule commands have no effect,
  and the status bar says `compile error`.

### Inspection

- PLANNED: the user can switch between compilation stages without recompiling the source code.

## Error handling

- Invalid SPy programs must not crash the tool.
- Compiler errors are distinguished from internal tool errors.
- An internal error while compiling is shown in the same place as a compiler error,
  with the Python traceback and the title `internal error`, so that the two kinds cannot
  be confused.

## Technical constraints

- The tool is part of the SPy repository.
- The tool uses the existing SPy compiler rather than reimplementing its functionality.
- Changes specific to SPy Inspect should remain isolated from the rest of the SPy codebase whenever practical.
