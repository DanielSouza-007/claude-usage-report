---
id: 01-usage-report
status: accepted
owner: Daniel
template: v1
---
# Intent: Claude usage report

History: Drafted by Claude on 2026-12-10, after the skill was built, from its README, its SKILL.md and Daniel's answers on publishing. No interview. ACCEPTED 2026-12-15 by Daniel, with C2 corrected.

## Problem
A person using Claude Code can run out of plan limits without knowing what used them: which sessions, models, connectors or tools. (Written after the skill was built, from the README.)

This is published as portfolio work: it is not really meant to be used, but it should be useful.

## Proposed outcome
- O1: A report from the session logs on one computer shows usage by model, task, type of ask and tool.
- O2: It flags the things that drain usage and says what to do about each.
- O3: A reader can run it from the README on Windows, macOS or Linux, with no packages to install.

## Affected users and systems
- Users: the person whose computer holds the logs.
- Systems: Claude Code session logs, configuration and instruction files, all read only.

## Constraints
- C1: Free. It can run without a model, so it uses no tokens.
- C2: The script sends nothing anywhere. When Claude runs it, the output goes to Anthropic with the chat. Configuration values are never printed, only names.
- C3: It changes no settings and deletes nothing.

## Not in scope
- N1: Billing figures. The numbers are estimates.
- N2: Other computers and chat outside Claude Code.

## Open questions
- Q1: None open.
