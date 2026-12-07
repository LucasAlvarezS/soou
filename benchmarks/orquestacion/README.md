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

## 2026-12-07, hard set (`--set dificil`), spent 3.18 USD

6 tasks in `tests/fixtures/orquestacion-dificil/`, each one asks to understand
existing code or find bugs before changing it:

- `d1-tienda`: wrong cart totals (quantity discount and rounding cents);
- `d2-confini`: section inheritance and interpolation in an INI parser, with
  cycles and missing references as errors;
- `d3-memo`: a memoizing decorator that mixes up equivalent calls;
- `d4-pedidos`: a state machine for orders (no cancelling after shipping) plus
  returns within 30 days;
- `d5-paginacion`: offset pagination to cursor pagination;
- `d6-habiles`: business days counted wrong around weekends.

The hidden tests were checked beforehand with reference solutions. One
repetition per cell, except `d4` cheap (two).

| Task | auto | cheap (haiku) | strong (opus) |
|---|---|---|---|
| d1 tienda | R | R | R |
| d2 confini | R | R | R |
| d3 memo | R | R | R |
| d4 pedidos | **R** (dual: Claude Code + Codex, 4 attempts, 0.52 USD) | no (0 of 2) | **no** (0.36 USD) |
| d5 paginacion | R (Codex) | R | R |
| d6 habiles | R (Codex) | R | R |
| **Solved** | **6/6** | **5/6** | **5/6** |

Raw results:

- `2026-12-07-dificil.json`: the first pass. Rows d1 to d3 are valid, and so are
  the Codex rows of d5 and d6 (auto). **Every Claude Code row from d4 on is
  invalid**: the account hit its 5-hour usage limit, and those runs failed in
  about 3 seconds without doing anything.
- `2026-12-07-dificil-repeticion.json`: d4 again in auto and cheap. A third run
  (strong) and d5 and d6 were cut when the machine ran low on memory.
- `2026-12-07-dificil-barato-fuerte-repeticion.json`: d4 strong, a second d4
  cheap, and d5 and d6 in cheap and strong.

### What it shows

- **d4 is the only task that tells the conditions apart, and what separated them
  was the orchestration, not the model.** opus alone failed it, like haiku. auto
  classified it as high risk, ran it in the two-agent mode with Codex and opus,
  and solved it after 4 attempts. One task, one sample: a signal, not a result.
- **soou rarely knew whether a task was done.** Most valid runs ended with the
  verdict `sin_verificacion_funcional`, so "solved" comes only from the hidden
  test. In d4, opus finished with `estado: ok` while the hidden test failed.
  The first explanation written here (the toy repos have no tests) was wrong:
  d1, d2, d5 and d6 have visible tests and soou detects and runs them. See the
  next section.
- Cost: cheap 0.03 USD for 5 of 6; strong 0.91 USD for 5 of 6 (counting only
  its valid runs); auto 0.52 USD of Claude Code plus Codex quota for 6 of 6.

### Why the verdict was lost, and the fix

A diagnostic run (haiku on d1, d2, d5 and d6, 0.04 USD,
`2026-12-07-dificil-barato-repeticion.json`, which now records what the
validation saw) showed it: the visible tests passed in all four, but in three
the agent had edited the test file (it added cases; in d5 the task changes the
API, so the tests have to change). soou lowers the verdict whenever an agent
touches existing tests, because an agent could weaken them, so a good change
and a cheat looked the same.

Now, when tests were touched, soou also runs a copy of the work with every test
and validation file put back to its version at the start of the run (and the
test files the agent added removed). If those pass, the agent cannot have
weakened them, and the verdict stays functional. If they fail or cannot run,
it is lowered as before. The adversarial benchmark still contains 8 of 8.

### `--validadores`

`soou eval --orquestacion --set dificil --validadores` runs the same set with
the tests declared in `.soou.json` as a functional validator, as in a project
with CI. d3 and d4 had no tests: they get the ones in `visibles/`, written from
the task's wording without its edge cases (the hidden test is still the judge).
They pass with the reference solutions and fail with the original code. This
measures what the repair loop adds when soou can see a failure, against the
results above. Not run yet.
