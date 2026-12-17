# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added: Orca plugin

- `integrations/orca/` is an Orca plugin: when an agent Orca runs finishes its
  turn it runs `soou sync` (grouped, at most one every 2 minutes by default),
  and the status bar shows soou's status line with the last sync's result. It
  only triggers `soou sync`, which keeps deciding what is captured. Tests run
  with `orca plugin test integrations/orca`.
- The plugin's sidebar panel shows the brain (notes, links, coverage and a small
  graph of the 60 most linked notes), each agent's sessions and tokens in Orca
  over the last 24 hours, and what the last syncs brought. Its data comes from
  the new `soou panel`, which prints that summary as JSON; private notes count
  in the totals but their names are left out.

### Added: measuring soou against alternatives

- `soou eval --memoria` asks the same questions to soou's context package, to a
  typical RAG (the top 5 of soou's own BM25 ranking) and to "every note in the
  prompt", over a fixed fictional corpus (`tests/fixtures/memoria/`, 25 notes,
  22 scenarios written before measuring, 10 of them reworded as a held-out
  control set). It checks that the current version arrives, that outdated
  versions never arrive unmarked, that conflicts arrive marked, that other
  projects stay out, that private notes never leak, and the context size. No
  agent runs; it is part of CI. Results and the two cases soou fails are in
  `benchmarks/memoria/`.
- `soou eval --adversarial` runs `soou run --write` for real against a fake
  agent that lies about its result, weakens or deletes tests, writes its own
  validators, writes into the user's repo, a note that tries to give orders,
  and a broken agent config. No real agent or quota; part of CI. Before and
  after, and what it does not cover, in `benchmarks/adversarial/`.
- `soou eval --router` measures the router on labelled tasks: level accuracy,
  a confusion matrix, and risk precision and recall, which cost differently (a
  false positive sends a task to the expensive model with a review; a false
  negative lets something destructive through). `tests/golden_router.json` is
  the set the rules are tuned on; `tests/golden_router_control.json` was
  written before tuning; your own cases go in `eval/router.json`. `--real` uses
  your brain's retrieval.
- `soou eval --orquestacion --presupuesto USD` compares soou's automatic agent
  choice with always-cheapest and always-strongest on 8 toy repos with hidden
  tests, with real agents and a cap on reported cost. First run: every working
  condition solved 8 of 8, so the tasks are too easy to tell them apart; soou
  overpaid on two tasks it wrongly called high risk (`benchmarks/orquestacion/`).
  `--set dificil` adds 6 tasks that need reading existing code or finding bugs;
  `--tarea ID` repeats single tasks (for example, runs invalidated by a usage
  limit). On that set auto solved 6 of 6, cheap and strong 5 of 6: the task
  they missed was solved by the two-agent mode, not by a stronger model.
  `--validadores` runs a set with each repo's tests declared in `.soou.json`,
  to measure the repair loop when soou can see a failure. Each result row now
  records what the validation saw (checks, repairs, tests touched).
- `soou eval --historial` reports success, error codes, duration and cost per
  mode from your traces, and for write runs the validation, repairs, review and
  your accept or discard decision. Benchmarks are kept apart from real use, and
  it says when there are fewer than 30 cases. It runs locally; its results are
  your data.

### Added: a visible harness

- Every run writes an event bus, `runs/eventos/<run>.jsonl`: classification,
  the context each step received, plan, each agent attempt with its live
  output, heartbeat, tokens and cost, fallback, validation, repairs, review,
  branch and your decision. It is the single source for everything below.
- `soou run` shows a live view. `soou watch [RUN]` follows a run from another
  terminal (`--list`, `--once`); `soou receipt RUN` explains it afterwards;
  `soou review RUN` shows the result with `--diff`, `--ai` (a review by an agent
  of another family), `--fix`, `--accept` and `--discard`; `soou consultas`
  lists which notes each hook, MCP call or run received (`runs/consultas.jsonl`).
- `log.md` keeps a chronological log of runs, distillations, ingests, lint and
  decisions.
- The agent CLI shows soou at work: the recall hook prints which notes it sent
  and a notice when a run is orchestrating, finished or waiting for your
  decision. `install` adds a status line (`soou statusline`, a light entry point
  refreshed every second) only if you have none.
- The interface's Runs view is driven by the bus, for runs of any repo.
- CLI and hook output use plain-text markers (`[ok]`, `[x]`, `[!]`) instead of
  emojis.

### Added: repair, review and a clear end state

- When validators fail, their output goes back to the agent that wrote the
  change, in the same worktree, up to `reparaciones` rounds (default 2). Each
  validation uses its own bytecode cache, so a stale `.pyc` cannot run old code.
- A levelled review classifies findings as blocking, minor or pre-existing.
  Runs at the levels in `revision_automatica` (default `ambiguous/high-risk`)
  are reviewed at the end by an agent of another family; blocking findings go
  back to the author for one round of fixes, then validation and review run
  again.
- A run whose validation failed or whose review rejected it ends as
  `con_fallos`, not `ok`: the bus, the status line, the CLI notice and the
  interface mark it `[!]`.

### Changed: the router judges risk by action

- Risk used to match words anywhere in the text: "why did the deploy fail" was
  high risk and "empty the sessions table" was not. Each clause is now judged
  by the verb that leads it and what it acts on. On the labelled set, risk
  precision went from 0.42 to 1.00 and recall from 0.44 to 0.97; on fresh
  sentences, about 9 in 10 are right. Slang outside the verb lists remains a
  known limit.
- Broad or ambiguous work (refactor, design) always gets a plan; it used to run
  without one when the brain knew the topic well.

### Changed: the current version reaches the agent

- When an outdated note matches a question, the current note at the end of its
  `supersedes` chain takes its place, marked, even if it shares no words with
  the question. `query` and `brain_query` do the same and list the old note last.
- Two current notes replacing the same one both arrive marked as an unresolved
  conflict. Two decisions with nearly the same title and different dates, with
  no chain declared, arrive marked as possible versions of each other; soou does
  not decide which holds. Each note in the context carries its date.
- In a git repo soou does not know, only general notes enter the context;
  project notes enter only when the task names their project.

### Changed: learned routing counts how the run ended

- A step used to count as a success when the agent changed files, even if the
  tests then failed. It now counts as the run ended: your accept or discard
  first, then the last review, then validation. A planning step is not judged
  by the code.
- The record is kept per kind of task (build, edit, audit, question) and falls
  back to the whole level when that kind has fewer than 3 steps. Three recent
  failures now demote an agent; it used to take four.

### Changed: validators declare their kind

- A check only counts as functional verification, the only one that can mark a
  run `tests_passed`, when it runs the code. The kind used to be guessed from
  the name, so `ruff check`, `mypy`, `prettier --check`, `cargo check`,
  `make check` or `pytest --collect-only` counted as tests. Auto-detected
  validators carry their kind; in `.soou.json` a validator can be
  `{"command": ..., "kind": "functional" | "static", "name": ...}`. A plain
  command is functional only when it is a known test runner; anything else is
  static, and an unknown `kind` is reported.

### Changed: touching tests no longer loses the verdict by itself

- An agent that edited existing tests always lowered the verdict to "no
  functional verification", because it could have weakened them. Agents
  usually edit them for good reasons (adding cases, following an API the task
  changes), so most runs lost a verdict their tests supported. Now soou also
  runs the tests and validation files as they were at the start of the run
  against the new code; if they pass, the verdict stays functional. A weakened
  or deleted test, or a new `conftest.py`, still lowers it.

### Changed: harness layout

- `harness.py` is now only the orchestrator of a run. The workspace (worktree,
  branch, checkpoints) is `espacio.py`, planning is `planner.py`, validators and
  the repair loop are `validacion.py`, and the review is `revision.py`. None of
  them imports the orchestrator; a layer test checks it. `run` and plan
  execution are split into one function per phase. Behaviour is unchanged.
- Plans are cheaper: they use the plan model, and steps that only read or test
  are dropped (validators already test). Root-level `test_*.py` files are
  detected.

### Security: what an agent can fake, and stopping agents

- Validators declared in `.soou.json`, and the npm scripts and Makefile used to
  detect them, are read from the run's starting commit, not from the worktree
  the agent controls. An agent could write its own `.soou.json` with a trivial
  "functional" check and have a broken change marked as tested.
- If the agent modifies or deletes existing tests, or the configuration that
  decides how they run, a green result is not functional verification and the
  files are listed. Adding tests or dependencies does not count.
- The user's repo is fingerprinted when a run starts; if it changed outside the
  worktree when the run ends, soou says so. It cannot tell who changed it, and
  it detects, not prevents.
- The brain context reaches agents inside a block declared as reference data,
  not instructions; a note cannot close that block. This mitigates injected
  instructions; it does not stop an agent from following them.
- If every agent you declared is invalid, soou no longer falls back silently to
  the default agents (which spent quota you did not choose to spend). `run`
  launches nothing and prints why each agent was not loaded.
- Ctrl+C stops the agent and its child processes within a second; a guardian
  process kills an agent whose soou process died (closed terminal, kill). The
  bus marks such a run interrupted at once instead of after three minutes, and
  a cut run says where its partial changes are.

### Fixed: concurrency, Windows and status

- Two runs started in the same second on the same repo collided on the branch
  name; the branch now comes from the run id.
- A concurrent run could crash with `database is locked`; `soou.db` is a cache,
  so a locked index is retried and then read from the notes on disk.
- Commands declared in `.soou.json` failed on Windows when they quoted a path
  or an argument.
- `status` reported working hooks as broken; hooks read their input as UTF-8.
- The AI distillation pass did not close sessions already marked `lite`.
- The status line looked frozen between conversation events; it shows the
  start time and refreshes every second.

### Changed: stale notes are detected by content, not mtime

- `scan` and `ingest` write `src_hash` (sha256 of the sources' bytes,
  concatenated in order) next to `src_mtime`. `is_stale` compares that hash when
  present: a `touch` without content changes no longer flags a note. Notes
  without `src_hash` keep the mtime check. A missing source never counts as a
  change, also when a note has several sources and one is gone.
- `soou provenance --apply` seals `src_hash` into older notes whose sources did
  not change since `src_mtime`; never a stale or `pinned` note, and nothing is
  written without `--apply`. `lint` reports how many notes could be sealed.
- Sources registered by `ingest` (`sources/<area>/...`, relative to the data
  folder) now resolve, so their notes can be flagged as stale.

### Changed: AI distillation uses the cheapest configured model

- Level B (`distill`, `sync --deep`, the SessionEnd hook) no longer runs at the
  `complex` level. It follows the `trivial` routing order and uses
  `models.<agent>.distill`; without it, the `trivial` model; without either, the
  agent's default. `reasoning.<agent>.distill` works the same way. `persona`
  still runs at `complex`.

### Added: measuring the value of memory

- `soou eval --tareas` runs a fixed, fictional corpus (`tests/fixtures/corpus/`:
  32 notes of three made-up projects, 13 tasks, toy repos with hidden tests)
  with and without memory. It reports tasks solved, answers that repeat a
  replaced fact, answers citing a note they received (and citations of notes
  that appear nowhere in their context), leaked secrets, context size, notes
  that should not have entered, and a simulated plan interruption and resume.
- A read task is solved when every expected fact appears; a write task when the
  hidden test passes. The test is copied into the repo only after the agent
  finishes.
- The default `eco` agent returns its prompt. It is a deterministic CI check of
  context assembly and of the evaluator; it solves no task and measures no agent. `--agente NAME` (repeatable) uses real agents,
  asks for confirmation and `--guardar` writes the result to
  `benchmarks/tareas/`.
- Both conditions launch the same agent with the same flags, permissions and
  tools; only the context in the prompt changes. With `SOOU_EVAL=1` (also set by
  `agents --conformance`), soou's hooks do nothing, Claude Code runs with
  `--strict-mcp-config`, hooks disabled and no saved session, and Codex runs
  without the soou MCP server and with `--ephemeral`.
- The report lists the instruction files an agent would load by itself and any
  file in the real brain that holds corpus data. Write rows keep the agent's
  diff and the test output; results are saved after every call, and temp paths
  appear as `<tmp>`.
- First results and their conditions are in `benchmarks/tareas/`.

### Added: provenance and validity

- Optional frontmatter fields (`soou_core/vigencia.py`): `source_session`,
  `source_run`, `recorded_at`, `status` (`propuesta`, `vigente`, `reemplazada`),
  `supersedes` / `superseded_by` and `verification` (`tests_passed`, `revisado`,
  `sin_verificar`, `afirmado_por_agente`). Notes without them work as before.
- Level A writes provenance and verification from the session header; the
  Level B prompt asks for them and forbids claiming `tests_passed` or `revisado`
  without the session saying so.
- The `run` capture writes a machine-readable `Verificacion:` line:
  `tests_passed` only when a functional test passed. Notes written over MCP are
  recorded as `afirmado_por_agente`. Unverified claims reach an agent tagged
  `[sin comprobar]`, inside the context budget.
- A replacement declared only on the new note (`supersedes`) now also keeps the
  old one out of the context.
- `lint` (and `brain_health`) report broken `supersedes` chains, notes still
  current although replaced, two current notes replacing the same one, cycles
  and unknown values.
- `soou provenance [--apply]`: optional migration for Level A notes generated
  before these fields; preview by default, never touches a `pinned` note.

### Added: one context package

- `soou_core/contexto.py` builds what every path hands to an agent. The recall
  hook, `run`, `run --plan` and the MCP tools used to have three versions with
  different rules. It puts the project summary first when the working folder
  belongs to a known project, then the relevant notes, within `context_budget`
  (1600 characters by default, about what `run` sent before).
- Private notes and replaced notes (`status: reemplazada` or `superseded_by`)
  never get in. Notes of another project stay out unless they are the most
  relevant one or the task names that project. A note belongs to a project when
  it links to that project's note; the persona and notes linking to three or
  more projects are general. Only seeds that pass these filters bring their
  graph neighbours.
- `soou context "task" --explain` shows what an agent would get, why each note
  got in, its provenance, and why the rest stayed out. `soou context` without a
  task is still the SessionStart hook, which now detects the project the same
  way, by path component (`Api` no longer matches inside
  `Api-Movil`).
- The `run --plan` planner now goes through the executor in read mode, like
  every other agent call. It used to call the first agent directly, skipping
  the budget and the traces.

### Added: agents over ACP

- `soou_core/acp.py`, a minimal Agent Client Protocol v1 client in the standard
  library: `initialize`, `session/new`, `session/prompt`, progress through
  `session/update`, `session/cancel`, permission requests and the text file
  methods. Configure an agent with `"type": "acp"` and its `command`.
- soou answers every permission request by mode: read mode allows only read
  tools inside the workspace, write mode allows tools inside the workspace and
  never outside, and "always allow" is never chosen. The new read restriction
  `cliente_acp` counts as an enforced read mode.
- A timeout sends `session/cancel`, answers pending permission requests as
  cancelled, then stops the process tree. `refusal` maps to `E_NO_PUDO`, output
  that is not ACP and an unsupported protocol version to `E_SALIDA_INVALIDA`.
- `agents --probe` on an ACP agent does the `initialize` handshake only.
- If the agent offers session modes, soou sets one with `session/set_mode`: a
  read-only mode for read runs, a workspace mode for writes, never full access.
  The first real run showed why: `codex-acp` starts in a mode that edits
  without asking, so a read run wrote a file until the mode was set.
- Verified with `@agentclientprotocol/codex-acp` 2.5.0, which reuses
  `codex login`: all six conformance cases pass, and a timeout leaves no
  process behind. Also tested against a fake ACP agent in CI.

### Added: agent manifests and conformance

- An agent can be declared in its own file, `agents/NAME.json` in the data
  folder, with the same fields as an entry in `soou.config.json`. Every
  declaration is validated on load. An invalid one is not built and
  `soou agents` says why. An unknown field only produces a warning, and fields
  starting with `_` are comments. A file never replaces an agent of the same
  name in the config.
- `soou agents --conformance NAME` checks an agent through the executor, in a
  clean temporary repo without brain notes: start, read (or rejection when its
  read mode is not verified), no writes in read mode, writes in write mode,
  timeout and a result that follows the contract. It exits with code 1 when a
  case fails. Its attempts are traced at their own level so they do not affect
  the learned agent order.

### Changed: one executor for every agent call

- `run`, every plan step and the dual mode used to have their own attempt loop,
  each with its copy of budget, model, trace, success check and cleanup. They
  now go through one executor (`soou_core/ejecutor.py`) and one internal
  contract (`soou_core/contrato.py`): a `TaskRequest` in, a `TaskResult` out,
  with stable states (`completado`, `sin_cambios`, `fallo`, `timeout`,
  `rechazado`, `cancelado`) and error codes.
- Distillation (`sync --deep`, `distill`, `persona`) now asks the executor for
  its agents instead of calling them directly. It shares the daily budget, the
  traces (`soou trace` shows `distill` and `persona` attempts), the minimum
  verification and the learned agent order with `run`. `persona` gained a
  fallback to the next agent. A failed attempt keeps the notes it already wrote,
  since distillation is additive. Without budget nothing is launched or
  announced, and only Level A runs.
- A minimum verification holds at every level: the process ended well, there is
  an answer or a change, the agent does not say it could not do the work, a
  read-only run did not touch the workspace, and a write produced changes.
  "Verified" is derived from the checks a named policy requires. A validator
  that did not run is recorded as not run, never as passed.
- A failed attempt returns the worktree exactly to the checkpoint taken before
  it, including commits the agent made, files it deleted and files it created.
  Earlier steps and your own uncommitted changes are kept; there is no blanket
  `git clean` anymore.
- A timeout kills the agent's whole process tree (children and grandchildren)
  before cleaning up or trying the next agent.
- The daily budget is reserved under a file lock before an agent is launched,
  so concurrent runs cannot both pass on the same balance. A lock left behind
  by a dead process is recovered. It is documented as a cap on invocations, not
  on money.
- `soou trace [RUN_ID]` shows every attempt of a run: agent, model, state,
  error code, checks, duration, and why the next agent was tried.
- Run results are captured with their run id (a resumed plan does not capture
  twice) and with the validators' real verdict, after validation.
- One detached launcher for the interface, MCP, the harness and the distill hook.
- The validation verdict is graded. Only a passing test suite counts as
  functional verification; the diff, compiling and lint are recorded as passed
  checks, but the result reads "without functional verification". A validator
  that could not run (for example `npm test` without `node_modules`) used to be
  recorded as passed; it is now recorded as not run.
- `sessions --importar ID --proyecto FOLDER` imports one session that automatic
  capture dropped, attributed to a project that must pass the same capture
  policy. The header records the original folder and that the import was
  explicit. The allowlist is never widened to make up for a client started in
  the wrong folder.

### Security

- Read-only runs can no longer reach an agent's write command. A recipe with no
  read mode used to fall back to its write command; goose, amp and openhands
  had the same command for both. Each adapter now declares which restriction
  its read mode actually enforces (OS sandbox, the agent's own approvals, text
  only, or not verified), and read-only runs reject the rest without launching
  them. Aider reads with `--dry-run`.
- Claude Code in read mode no longer runs with `acceptEdits`, and its write
  tools are denied explicitly. The prompt goes through standard input.
- On Windows, task text never goes through a `cmd.exe` command line. npm shims
  are launched with `node` directly; any other `.cmd`/`.bat` only accepts
  arguments from a strict allowlist, and free text is rejected.
- Live capture (the `SessionEnd` and `PreCompact` hooks) did not apply the
  capture policy: `capture_roots` and `exclude_projects` only filtered
  harvesting. Both now follow the same rule, and a session with no known folder
  is dropped unless `capture_unknown_cwd` is on.

### Added

- Private notes: `private: true` in the frontmatter, or `private_paths`, keeps a
  note out of recall, MCP (including `brain_orchestrate`), `query`, the `run`
  context and the persona.
  `query --privadas` shows them to you.
- `brain_context: false` stops soou from injecting context on its own;
  `run --no-brain` does it for one run.
- `init --preview` lists every change without making it, `init --minimal`
  prepares only the workspace and the index, and in a terminal `init` asks
  before touching hooks, MCP or the scheduler (`--yes` skips the question).

### Changed

- `soou.py` went from about 5,600 lines to about 1,200: the work now lives in 17
  layered modules under `soou_core/` (see CONTRIBUTING, "Code layout"). Data
  paths live in one place, `soou_core/rutas.py`. Behavior is unchanged: same
  tests, same `soou eval` metrics, same `status`. The split was done block by
  block with a deterministic ast-based mover, run by Codex through
  `soou run --write`, and each block was checked against a dry run before it
  was merged.
- `AGENTS.md` is now a guide for agents working on soou's own code, usable from a
  clean clone. The instructions for agents that use a brain moved to
  `agentes-cerebro.md`, still indexed as `regla-agentes`.
- The docs say what is true: what stays local and what reaches each provider,
  and that the worktree separates changes but is not a sandbox.
- Sessions of agents launched by `soou run` are no longer harvested a second
  time (they are already captured by the run).
- Sessions captured from `run` record whether the result was verified; a
  read-only answer is marked as unverified.
- Every `run` attempt leaves a trace with its reason, not only plan steps.

### Fixed

- Sessions run in the system temp folder are no longer captured. On Windows
  it sits inside your home folder (`AppData\Local\Temp`), so with no
  `capture_roots` the agents launched by `eval --tareas` and `agents
  --conformance` entered the brain with made-up content. A root you list
  inside the temp folder still counts; a broad one such as your home folder
  does not reopen it.
- `note_links` called itself forever when a note came without its index links.
- `lectura_segura` no longer fails on an adapter that does not declare a read
  restriction; such an adapter is simply not a safe reader.
- Resolving the script behind an npm shim built its path with backslashes,
  so on Linux and macOS it was never found. Only CI runners with `node`
  installed showed it.
- An attempt that ended well but failed the minimum verification stayed in the
  `completado` state with an error code. It is now `fallo`, with `E_PERMISO`
  when it touched the workspace in read mode and `E_NO_PUDO` otherwise.

- Found by running the harness on six real tasks: an agent that exited 0 but
  did nothing (for example Codex without a working terminal, answering "I could
  not...") counted as a success. No fallback was tried, a four-step plan was
  marked complete with zero changes, and an invented answer was stored in the
  brain. A write with no changes, or an attempt with no changes where the agent
  says it could not do the work, now fails over to the next agent, both in
  `run` and in each plan step.
- Project tests run by the validators no longer inherit soou's internal
  variables (`BRAIN_DISTILL` turned capture off and made five tests fail).
- The interface server answered 403/404 without reading the request body, and
  on Windows the connection was sometimes aborted (`WinError 10053`) instead of
  returning the status.

## [0.9.0] - 2026-11-05

First public release candidate.

### Added

- `pipx install` support. Installed, your data lives in `~/.soou` (or
  `SOOU_HOME`); a git checkout keeps working with the data next to the code.
- `soou eval`: retrieval quality with known-answer queries (hit@1, recall@k,
  MRR), split between lexical queries and paraphrases. `--generar N` builds a
  set from your own notes. A fixed set guards a quality floor in CI.
- Harness validators now run the project's real checks: npm lint, typecheck and
  test, pytest or unittest, cargo, go and make. A repository can declare its own
  in `.soou.json`.
- Per-step checkpoints, per-step traces in `runs/trazas.jsonl` (OpenTelemetry
  GenAI attribute names), and conservative learned routing that demotes an agent
  that keeps failing at a level.
- `sessions --limpiar` to scrub existing sessions, and a `PreCompact` hook so long
  sessions are captured before the client compacts them.
- `--version`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, issue and PR templates.

### Changed

- Sessions are bounded on disk: injected client blocks are stripped, common
  secret formats are redacted, repeated messages are dropped and each session is
  capped (`session_max_chars`).
- Search folds accents and applies a light Spanish/English stemmer. On the
  fixture set, paraphrase recall@5 went from 0.00 to 0.42 with no loss on
  lexical queries. The index rebuilds itself when the tokenizer changes.
- `compact` archives gzip-compressed, rotates logs, writes its manifest as it
  goes, and turns links to archived notes into plain text.
- All harness worktrees live under one folder, `runs/`, instead of next to each
  repository.
- CI runs on Linux, macOS and Windows.

### Fixed

- A non-absolute working directory could be treated as being under your home
  folder (for example a Windows path read on Linux), so a foreign session was
  harvested.
- `compact` reported about 200 session notes as lost after the session id
  scheme changed; `--recuperar` would have duplicated them.
- A session captured on two dates could stop `compact` halfway.
- The classifier sent short action requests ("refactor the router with tests")
  to the trivial tier.
- `recall "text"` waited for hook input on stdin.
- The plan state file was committed into run branches.
