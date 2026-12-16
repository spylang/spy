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

- The user can focus either pane and navigate inside.

- Navigation is line-based: The other pane updates accordingly, trying to "follow" the
  navigation so that at each time they show corresponding parts.  If a line is too long,
  the user can scroll left/right.

- There should be some visual indication linking the the active line of a pane to the
  corresponding lines of the other pane. Keep in mind that there could be 1-to-many
  relationships (e.g., a single source line is lowered to multiple redshifted lines).

- The user can temporarily maximize one pane and hide the other.

- PLANNED: node-based navigation: in each moment there is an active node: the user can
  go to the next/prev statement, next/prev sub-expression, etc.

- PLANNED: parse, astcompile and support for `--format ast`

### Keybindings

- TBD


### Source code pane

- The user can view the code and navigate around.

- The view supports SPy syntax highlighting.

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

- PLANNED: the user can change pretty rules PER NODE, once we implement node-based
  navigation


## Features

### Compilation

- The tool compiles the source code using the SPy compiler.
- Compilation errors are displayed in a human-readable format.

### Inspection

- PLANNED: the user can switch between compilation stages without recompiling the source code.

## Error handling

- Invalid SPy programs must not crash the tool.
- Compiler errors are distinguished from internal tool errors.

## Technical constraints

- The tool is part of the SPy repository.
- The tool uses the existing SPy compiler rather than reimplementing its functionality.
- Changes specific to SPy Inspect should remain isolated from the rest of the SPy codebase whenever practical.
