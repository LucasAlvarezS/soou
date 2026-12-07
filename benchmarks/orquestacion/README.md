# `eval --orquestacion` results

`python soou.py eval --orquestacion --presupuesto USD` runs each task of
`tests/fixtures/orquestacion/` (a toy repo plus a hidden test, copied in only
after the agent finishes) with `soou run --write`, in three conditions that only
change which agent and model work:

- **auto**: your own `routing`, `models` and `reasoning`, what soou picks;
- **cheap**: always the cheapest agent and model of your config;
- **strong**: always the most capable one.

Everything else is the same: no brain context (`SOOU_EVAL=1`, empty brain), one
repair round, no automatic review, and each condition sees only its own agents.
Only Claude Code reports cost in USD (API equivalent); Codex uses your quota and
reports none. Before every run that can cost money, the run is skipped if what
was spent plus the worst run so far would pass the budget.

## 2026-12-07, budget 10 USD, spent 2.24 USD

8 tasks: 2 simple, 2 intermediate, 4 complex (an LRU cache, merging intervals,
an expression parser without `eval`, a refactor away from global state). One
repetition. The hidden tests were checked beforehand with reference solutions.

| | auto | cheap (haiku) | strong (opus) |
|---|---|---|---|
| Solved (hidden test passes) | 8/8 | 8/8 | 8/8 |
| Cost reported | 0.40 USD + Codex quota on 6 tasks | 0.07 USD | 1.77 USD |
| Median duration | 59 s | 20 s | 19.5 s |

Raw results: `2026-12-07.json` (auto and strong) and `2026-12-07-barato.json`
(cheap).

### The first "cheap" run measured nothing

The cheapest model in the config was Codex `gpt-5.4-mini`. All 8 runs failed in
about 4 seconds with `The 'gpt-5.4-mini' model is not supported when using
Codex with a ChatGPT account`. Those rows are in `2026-12-07.json` and are not
results. The cheap condition was run again with the next cheapest model of the
config, Claude Code with haiku (`--solo barato --barato claude-code:haiku`).

That failure is also a finding about real use: with that config, every task the
router sends to Codex at the `trivial` level, and every distillation by Codex,
fails and falls back.

### What it shows

- **These tasks do not tell the conditions apart.** Every working condition
  solved all of them. It is a ceiling: the benchmark does not show that the
  automatic choice adds value, because the cheapest model was enough.
- **soou overpaid.** Two harmless tasks were classified as high risk ("durations"
  and "remove the global state", the second because of the verb "elimina"), so
  auto sent them to opus; haiku solved them for about 0.01 USD each. The rest
  went to Codex, the slowest condition.
- The router called three of the complex tasks "contextual" and sent them to a
  cheaper Codex model. Here that cost nothing: they were solved.

### What it would take to measure routing

Tasks hard enough that the cheap model fails: several files, a real bug to find,
code to understand before changing it. And more than one repetition.
