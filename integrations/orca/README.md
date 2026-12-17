# soou for Orca

An [Orca](https://github.com/stablyai/orca) plugin that keeps a local soou brain
fed by every agent Orca runs, not only by Claude Code's hooks.

- **Sync when an agent finishes.** On `agent.status.changed` with state `done`,
  it runs `python soou.py sync`. Agents that finish close together share one
  sync (at most one every *N* minutes, 2 by default); one that finishes while a
  sync runs queues exactly one more.
- **Status bar.** Shows `soou_core/barra.py`'s line: idle, distilling, or a run
  waiting for your decision. The tooltip has the last sync's result; a click
  syncs now. The same is available as the command *soou: sincronizar ahora*.
- **Sidebar panel.** The brain (notes, links, coverage and a graph of the 60
  most linked notes, coloured by vertical), each agent's sessions, tokens and
  live sessions in Orca over the last 24 hours, the brain queries by origin, and
  what the last syncs brought. The brain part comes from `soou panel` (JSON,
  recomputed at most once a minute); the agents part from Orca's Agent Session
  History. Private notes count in the totals; their names are not shown.

It is not the MCP server. Agents get the `brain_*` tools from Orca's MCP
settings (`soou_mcp.py`), as before; this plugin does not change that.

## What it does not do

- It never reads transcripts or chooses what to capture. `soou sync` does, with
  the same project policy as the scheduled sync (Codex and Claude Code
  sessions that belong to an allowed project).
- It runs nothing until *soou folder* is set, and never runs Python for a sync
  when `soou.py` is not in that folder.
- Its only access is the one in `orca-plugin.json`: agent status events, its
  own settings, and the list of past agent sessions (titles, agent, times,
  message and token counts; never the conversation). As a `trusted-worker` it
  runs Python with your user account, so Orca asks you to approve it.

## Install (development folder)

```sh
orca plugin dev load path/to/soou/integrations/orca
# Orca prints the access it grants and a fingerprint; after reading it:
orca plugin dev load path/to/soou/integrations/orca --approve <fingerprint>
```

Then, in Orca, Settings → Plugins → soou: set *soou folder* to the folder with
`soou.py`, and *Python* if `python` is not on PATH.

## Develop

```sh
orca plugin types .      # typings into .orca/ (ignored by Git)
orca plugin validate .
orca plugin test .       # src/*.test.ts: fake Python, files and clock; nothing runs for real
orca plugin logs local.soou
```

The plugin is TypeScript that Orca loads without a build step, so it sits
outside soou's Python package and adds no dependency to it.
