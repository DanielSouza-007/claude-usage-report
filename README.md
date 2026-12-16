# claude-usage-report

A Claude Code skill that shows where tokens go, from the session logs saved on one computer.

## What it reports
- Usage by model, by task (session), by type of ask and by what used it
- Connectors and MCP servers: sessions loaded, calls, standing cost and text returned
- Tools returning the most text
- Checks: unused connectors, large results, helper agents, large models, long sessions, re-saves after idle time, large instruction files, the skill list
- Configured MCP servers, plugins and hooks (names only)

## Install
Needs Python 3.9 or later. No other packages.

```bash
git clone https://github.com/DanielSouza-007/claude-usage-report.git ~/Projects/claude-usage-report
```

```bash
mkdir -p ~/.claude/skills && ln -s ~/Projects/claude-usage-report/skills/usage-report ~/.claude/skills/usage-report
```

On Windows, in PowerShell, copy the folder instead of linking it:

```powershell
git clone https://github.com/DanielSouza-007/claude-usage-report.git
New-Item -ItemType Directory -Force "$HOME/.claude/skills"
Copy-Item -Recurse claude-usage-report/skills/usage-report "$HOME/.claude/skills/"
python "$HOME/.claude/skills/usage-report/usage.py" --days 30
```

Then ask Claude "where is my usage going?" or type `/usage-report`.

## Run without Claude (uses no tokens)

On Windows, use `python` instead of `python3` here and under Tests.

```bash
python3 ~/.claude/skills/usage-report/usage.py --days 30
```

## Tests

```bash
python3 -m unittest discover -s tests
```

## Limits
- Estimates. Weighted tokens are not a bill and are not adjusted for model price.
- Connector standing cost is estimated from text length (4 characters per token). Older or other Claude Code versions may not record tool definitions, so that column can be empty.
- Types of ask are guessed from keywords.
- Runs that save no session log, deleted logs and other computers are not counted.
- The log format is not a public interface and can change.
- The large instruction file check does not follow `@` imports, so imported text is not counted.
- Output can include session titles and file paths. For a session with no title, it shows the start of your first message (up to 60 characters). Check it before sharing.
- When you ask Claude for the report, the output goes into the chat, so it is sent to Anthropic. To keep it on your computer, run the script yourself.

## Licence

MIT, see [LICENSE](LICENSE).
