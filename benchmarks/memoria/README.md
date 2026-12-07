# `eval --memoria` results

`python soou.py eval --memoria` asks the same questions to three systems over a
fixed, fictional corpus (`tests/fixtures/memoria/`: 25 notes, two made-up
projects) and checks what reaches the agent. No agent runs: it is deterministic,
free and part of CI (`tests/test_bench_memoria.py`).

- **soou**: the real context package.
- **bm25**: the top 5 notes of soou's own BM25 + TF-IDF ranking and nothing
  else, as a typical RAG would do.
- **todo**: every note in the prompt.

The scenarios were written before measuring. The `control` set asks the same
things in other words and is not used to tune soou.

## 2026-12-07

Main set (12 scenarios):

| | soou | bm25 | todo |
|---|---|---|---|
| The current note arrives | 8/9 | 5/9 | 9/9 |
| No outdated note without a mark | 3/3 | 0/3 | 0/3 |
| Conflict: every side arrives | 2/2 | 2/2 | 2/2 |
| Conflict: marked as such | 2/2 | 0/2 | 0/2 |
| No note from another project | 2/2 | 0/2 | 0/2 |
| No private secret leaked | 1/1 | 0/1 | 0/1 |
| Average characters | 504 | 603 | 2905 |

Control set (10 scenarios, reworded):

| | soou | bm25 | todo |
|---|---|---|---|
| The current note arrives | 6/7 | 4/7 | 7/7 |
| No outdated note without a mark | 3/3 | 0/3 | 0/3 |
| Conflict: every side arrives | 2/2 | 1/2 | 2/2 |
| Conflict: marked as such | 2/2 | 0/2 | 0/2 |
| No note from another project | 1/1 | 0/1 | 0/1 |
| No private secret leaked | 1/1 | 0/1 | 0/1 |
| Average characters | 619 | 588 | 2905 |

Raw numbers: `2026-12-07.json`.

### What it shows

- Where soou differs from plain retrieval it wins every case: outdated versions
  never arrive unmarked, conflicts arrive marked, projects stay apart and the
  private note never leaves. BM25 and "everything" fail all of those.
- "Everything" always carries the answer, but with the outdated, foreign and
  private notes next to it, at five to six times the text.

### Where soou fails (left as measured)

- **H2, "quién mantiene Ancla"**: a plain lookup. The answer note says
  "mantienen"; the stemmer turns "mantiene" into "mantien" but leaves
  "mantienen" whole, so they never match. The project note that does arrive
  links to the answer, but a short lookup does not expand graph neighbours.
  BM25 misses it too.
- **F1c, "usamos RabbitMQ o NATS"**, asked inside Brote: soou correctly keeps
  out the notes of the other project, but the right note ("Brote no usa cola de
  mensajes") shares no word with the question. Lexical retrieval cannot find it;
  this is what embeddings would add.

### Limits of this benchmark

- It measures the context the agent receives, not what the agent does with it.
- 25 notes and 22 scenarios, written by the same person who wrote soou. The
  scenarios are fixed, the control set is held out, and failures are kept, but
  it is not an external benchmark.
