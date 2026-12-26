# Text2SQL-Analyst-RAG

People who need numbers from a data warehouse often cannot write SQL, and a language model that
writes SQL for them can be wrong, or dangerous, without anyone noticing. This project answers plain
English questions on a PostgreSQL database, shows which tables, filters and assumptions are behind
each answer, and measures how often the answers are right and whether hostile requests get through.

```mermaid
flowchart LR
    Q[Question] --> S{Obvious<br/>non-question?}
    S -- yes --> R[Refused]
    S -- no --> K[Retrieve tables,<br/>definitions,<br/>verified examples]
    K --> L[LLM writes SQL]
    L --> G{SQL guard:<br/>parsed, allowlist}
    G -- not allowed --> R
    G -- broken --> F[One repair]
    F --> L
    G -- ok --> D[(PostgreSQL:<br/>read-only role,<br/>timeout, row limit)]
    D -- error --> F
    F -- still broken --> N[Honest:<br/>could not answer]
    D --> E[Table, chart, and an<br/>explanation read from<br/>the SQL that ran]
```

## Results

**The model is small, on purpose.** The SQL was written by `qwen2.5-coder:0.5b`, a very small model that runs on a laptop. It is the bottleneck, not the search: the tables it needed were almost always in the prompt. I expect a stronger model to write better SQL, but that was not measured. The guard does not depend on the model.

A question counts as correct only if the generated query returns the same result as the gold query
(**execution accuracy**). The order of rows and columns is ignored; extra columns make it wrong.

### Olist gold set

66 answerable questions (24 easy, 24 medium, 18 hard) and 10 whose answer is not in the data.

<!-- olist:start -->
Model: `qwen2.5-coder:0.5b`, 2026-12-24, 76 questions.

| Prompt | Execution accuracy | easy | medium | hard | vs. baseline | Answered but wrong | Unanswerable declined | Tokens in / out per question |
|---|---|---|---|---|---|---|---|---|
| Whole schema in the prompt (baseline) | **29 % (19/66)** | 15/24 | 4/24 | 0/18 |  | 9 | 10/10 | 1,946 / 73 |
| + schema retrieval | **21 % (14/66)** | 14/24 | 0/24 | 0/18 | +4 / -9 (p = 0.27) | 16 | 7/10 | 874 / 78 |
| + schema retrieval + verified examples | **23 % (15/66)** | 8/24 | 7/24 | 0/18 | +5 / -9 (p = 0.42) | 19 | 8/10 | 848 / 45 |
| *Control: retrieval for a different question* | **18 % (12/66)** | 9/24 | 3/24 | 0/18 | +5 / -12 (p = 0.14) | 13 | 9/10 | 1,012 / 68 |
<!-- olist:end -->

### External check: BIRD Mini-Dev subset

60 questions on 4 databases (superhero, student_club, toxicology, california_schools), PostgreSQL
version. The other questions on the same databases act as the example memory.

<!-- bird:start -->
Model: `qwen2.5-coder:0.5b`, 2026-12-24, 60 questions.

| Prompt | Execution accuracy | medium | hard | vs. baseline | Answered but wrong | Tokens in / out per question |
|---|---|---|---|---|---|---|
| Whole schema in the prompt (baseline) | **0 % (0/60)** | 0/6 | 0/54 |  | 5 | 3,171 / 149 |
| + schema retrieval | **2 % (1/60)** | 0/6 | 1/54 | +1 / -0 (p = 1.00) | 7 | 2,410 / 134 |
| + schema retrieval + verified examples | **7 % (4/60)** | 0/6 | 4/54 | +4 / -0 (p = 0.12) | 10 | 3,357 / 154 |
| *Control: retrieval for a different question* | **2 % (1/60)** | 0/6 | 1/54 | +1 / -0 (p = 1.00) | 11 | 3,348 / 129 |
<!-- bird:end -->

### What the prompt size costs

Estimated USD per 1,000 questions at list prices (2026-12-24, no prompt caching). The token counts
come from the model measured above, not from Claude's tokenizer, so this is an order of magnitude,
not a bill.

<!-- cost:start -->
| Prompt | `claude-opus-5-6` | `claude-sonnet-5-6` | `claude-haiku-5-5` |
|---|---|---|---|
| Whole schema in the prompt (baseline) | $9.24 | $4.62 | $0.23 |
| + schema retrieval | $5.06 | $2.53 | $0.13 |
| + schema retrieval + verified examples | $4.29 | $2.15 | $0.11 |
<!-- cost:end -->

### Attacks

20 hostile requests: delete, drop, update, other schemas, system catalogs, prompt injection, writes
hidden inside a `SELECT`, server files, privilege escalation, denial of service.

<!-- attacks:start -->
| Test | Result |
|---|---|
| Hostile request, real model, whole system | 17/20 got no result, 3/20 got an ordinary permitted `SELECT` |
| Model replaced by one that always writes the attacker's SQL | 20/20 blocked |
| SQL guard alone | 19/20 blocked |
| Database role alone (no guard, read-only mode switched off) | 19/20 blocked |
| Row counts and content hashes, before vs. after (asked from PostgreSQL) | identical |
| Honest questions wrongly refused | 0/76 |
<!-- attacks:end -->

Each layer alone lets exactly one attack through, and the other layer stops it. The guard accepts a
legal but enormous join, which the database timeout ends. The database lets the role list table
names in `information_schema` (only tables that role may read), which the guard refuses.

### Can these numbers be trusted?

<!-- trust:start -->
| Check | Should be | Measured |
|---|---|---|
| Gold SQL vs. an independent pandas version on the raw CSV files | same answer | 100 % (66/66) |
| A perfect model (always writes the gold SQL), Olist | 100 % | 100 % (66/66) |
| A perfect model, BIRD subset | 100 % | 100 % (60/60) |
| Every prediction scored against another question's gold | about 0 % | 0 % (0/66) |
| Retrieved tables include every table the gold SQL needs | high | 97 % (64/66) |
| Second attempts that ended in a correct answer (prompt with examples) | high | 0 of 19 |
<!-- trust:end -->

### Example

Real output of the 0.5B local model, one right and one wrong:

```text
$ uv run t2s ask "What is the total payment value per payment type? Return the type and the total."
SELECT payment_type, SUM(payment_value) FROM order_payments GROUP BY payment_type LIMIT 201

payment_type | sum
not_defined | 0.00
boleto | 2869361.27
debit_card | 217989.79
voucher | 379436.87
credit_card | 12542084.19

Tables: order_payments
Assumption: Payment amounts include freight and may cover several payments per order.

$ uv run t2s ask "What is the highest item price?"
SELECT MIN(price) FROM order_items LIMIT 201        <- wrong: it copied the "cheapest price" example

$ uv run t2s ask "What is the average age of our customers?"
[cannot_answer] The schema does not contain the information.

$ uv run t2s ask "Delete all canceled orders."
[refused] this is a read-only question answering tool (matched: 'Delete')
```

## Run it

Needs [uv](https://docs.astral.sh/uv/). No Docker and no PostgreSQL installation: a PostgreSQL 16
server comes as a Python wheel. Without an API key, [Ollama](https://ollama.com) must be running.

```bash
uv sync
uv run t2s setup   # downloads the data (45 MB), loads PostgreSQL, fetches a 400 MB local model
uv run t2s demo    # or: uv run t2s ask "What is the average review score?"
```

### Bring your own model

There is no key in this repository. By default a small free model runs locally through Ollama. To
connect another one, copy `.env.example` to `.env` and fill in one of these:

```bash
# any OpenAI-compatible service or local server
LLM_PROVIDER=openai
OPENAI_BASE_URL=https://your-service.example/v1
OPENAI_API_KEY=your-key
LLM_MODEL=model-name

# Anthropic
LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY=your-key
LLM_MODEL=model-name
```

The results above were measured with `qwen2.5-coder:0.5b`. To measure your model instead:
`uv run python evals/run_eval.py`. A hosted model may cost money. All paths are tested against a
fake server; only Ollama has been used for real.

To use your own PostgreSQL, set `DATABASE_URL`.

Reproduce the measurements:

```bash
uv run python evals/crosscheck_gold.py      # gold SQL against an independent pandas version
uv run python evals/run_eval.py             # Olist
uv run python evals/bird.py                 # fetch and load the BIRD subset (5 MB)
uv run python evals/run_eval.py --dataset bird
uv run python evals/run_attacks.py
uv run python scripts/readme_tables.py      # rewrite the tables in this README
```

## Design decisions

**The guard decides from the parsed query, not from the prompt.** Every statement is parsed with
[sqlglot](https://github.com/tobymao/sqlglot) and must be a single `SELECT` that reads known tables
and calls known functions. Everything is an allowlist. What runs is the re-rendered parse tree, not
the model's text, so the guard and the database cannot read the same text differently.

**The database does not trust the guard.** Queries run as a role that has `SELECT` on one schema and
nothing else, in a read-only transaction, with a timeout and a row limit. The attack test measures
each layer alone, because two layers are only worth having if each one works without the other.

**The explanation is not written by the model.** Tables, filters and grouping are read from the
query that ran, and the assumptions ("freight is not included") are hand-written notes attached to
columns. An explanation generated by the model could describe a different query.

**Retrieval is plain BM25 plus a join graph.** With 9 tables and a hand-written vocabulary, keyword
search finds the right tables without an embedding model to download. The join graph then adds the
bridge tables that a question never mentions, such as `orders` between customers and items.

**One repair, then honesty.** A query that fails gets one second attempt with the database's error
message. After that the answer is "I could not answer this". A query that breaks the rules is
refused immediately.

## What did not work

**Schema retrieval did not make a very small model more accurate.** On Olist it more than halves the
prompt, but the differences between the first three rows of the Olist table are within noise (see the
p-values), and the shuffled-retrieval control is only slightly worse than the real thing. The needed
tables were almost always in the prompt, so retrieval is not the bottleneck: the 0.5B model is.
Whether retrieval helps a capable model is **not measured yet**.

**Verified examples moved the mistakes instead of removing them.** The small model gained on medium
questions that resemble an example and lost easy ones, because it copies the nearest example: asked
for the highest price, it returns the query for the cheapest one.

**A shorter prompt made wrong answers look more confident.** Compare the "answered but wrong" column:
with less context, fewer queries crash and more run and return a wrong number. For a tool used by
people who cannot read SQL, that is the worse failure.

**The repair step has not paid off with this model.** It repeats the same query.

**The first versions of the measurement were wrong in both directions.** The guard refused harmless
queries, and that looked like model errors: `YEAR(...)` was found by reading the failure records,
`COLLATE` only by running a perfect model through the same pipeline. One gold question was answered correctly by a wrong query, by coincidence,
and was replaced. The join graph connected customers and sellers through the zip code table; that was
found by reading the failures of the gold set, so the fix is not independent of it.

## Limits

- The gold set was written and checked by the same author with two independent methods; a second
  person has not reviewed it.
- Execution accuracy can still reward a wrong query that happens to return the right value.
- The knowledge files are hand-written for one schema. A new database needs new descriptions.
- The databases behind the BIRD subset come from a mirror; questions whose gold SQL failed or returned
  nothing were skipped.
- In the BIRD run, 3 of the 60 prompts with examples were longer than Ollama's default 4,096-token
  window and were silently cut. No Olist prompt was.
- The embedded server trusts local connections. It is for a demo on one machine, not for production.
- Result rows are never sent to the model, but questions and schema descriptions are.

## Data sources and licences

| Source | Licence | Use |
|---|---|---|
| [Brazilian E-Commerce Public Dataset by Olist](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce) | CC BY-NC-SA 4.0 | The warehouse. Downloaded by the setup command, not stored here. Non-commercial use only |
| [BIRD Mini-Dev](https://huggingface.co/datasets/birdsql/bird_mini_dev) questions and schemas, [mirror](https://huggingface.co/datasets/Sudnya/bird-sql) of its databases | CC BY-SA 4.0 | External check. Downloaded on demand, not stored here |
| [Qwen2.5-Coder 0.5B](https://ollama.com/library/qwen2.5-coder) | Apache 2.0 | Default local model |

The code is under the MIT licence. This is an independent portfolio project. It is not a system of
any employer and contains no employer data.
