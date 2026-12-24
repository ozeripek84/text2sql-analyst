"""Schema knowledge and its retrieval: which tables, notes and examples go into the prompt."""

import math
import re
from collections import Counter, deque
from dataclasses import dataclass, field
from functools import lru_cache

import yaml

from text2sql import config

STOPWORDS = set(
    "a an the of in on at to for from by with and or is are was were be been do does did has have "
    "had what which who how many much there that this it its their than as per each all any "
    "show me give list tell find out our we".split()
)


def tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    # crude singular: enough to match "sellers" with "seller", "categories" with "category"
    stem = [re.sub(r"ies$", "y", w) if len(w) > 4 else w for w in words if w not in STOPWORDS]
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in stem]


class BM25:
    def __init__(self, documents: list[str], k1: float = 1.5, b: float = 0.75):
        self.docs = [Counter(tokens(d)) for d in documents]
        self.k1, self.b = k1, b
        self.avg_len = sum(sum(d.values()) for d in self.docs) / max(1, len(self.docs))
        df = Counter(term for d in self.docs for term in d)
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def top(self, query: str, k: int) -> list[int]:
        """Indices of the k best documents; documents that share no word are never returned."""
        scores = []
        for i, doc in enumerate(self.docs):
            norm = self.k1 * (1 - self.b + self.b * sum(doc.values()) / self.avg_len)
            score = sum(
                self.idf[t] * doc[t] * (self.k1 + 1) / (doc[t] + norm)
                for t in set(tokens(query))
                if t in doc
            )
            if score > 0:
                scores.append((-score, i))
        return [i for _, i in sorted(scores)[:k]]


@dataclass
class Context:
    tables: list[str]
    notes: list[str] = field(default_factory=list)
    examples: list[dict] = field(default_factory=list)


class Knowledge:
    def __init__(self, schema: dict, examples: list[dict], schema_name: str = config.SCHEMA):
        self.schema_name = schema_name
        self.tables: dict = schema["tables"]
        self.joins: list[str] = schema.get("joins", [])
        self.glossary: dict[str, str] = schema.get("glossary", {})
        self.assumptions: dict[str, str] = schema.get("assumptions", {})
        self.examples = examples
        self._table_index = BM25([self._table_document(t) for t in self.tables])
        self._note_index = BM25([f"{k} {v}" for k, v in self.glossary.items()])
        self._example_index = BM25([e["q"] for e in examples])

    def _table_document(self, name: str) -> str:
        table = self.tables[name]
        columns = " ".join(f"{c} {d}" for c, d in table["columns"].items())
        return f"{name} {name} {table['description']} {table.get('search', '')} {columns}"

    def full(self) -> Context:
        """Baseline: everything we know, for every question."""
        return Context(list(self.tables), list(self.glossary.values()))

    def retrieve(
        self, question: str, tables: int = 3, notes: int = 3, examples: int = 0
    ) -> Context:
        names = list(self.tables)
        picked = [names[i] for i in self._table_index.top(question, tables)]
        examples_found = [self.examples[i] for i in self._example_index.top(question, examples)]
        all_notes = list(self.glossary.values())
        return Context(
            tables=self._connect(picked) if picked else names,  # nothing matched: show everything
            notes=[all_notes[i] for i in self._note_index.top(question, notes)],
            examples=examples_found,
        )

    def _connect(self, picked: list[str]) -> list[str]:
        """Add the bridge tables needed to join the picked ones (e.g. orders)."""
        graph: dict[str, list[str]] = {t: [] for t in self.tables}
        for join in self.joins:
            left, right = (side.split(".")[0].strip() for side in join.split("="))
            graph[left].append(right)
            graph[right].append(left)
        picked = sorted(picked, key=lambda t: not self.tables[t].get("bridge", True))
        connected = {picked[0]}
        for target in picked[1:]:
            paths = deque([[target]])
            seen = {target}
            while paths:
                path = paths.popleft()
                if path[-1] in connected:
                    connected.update(path)
                    break
                if path[-1] != target and not self.tables[path[-1]].get("bridge", True):
                    continue
                for neighbour in graph[path[-1]]:
                    if neighbour not in seen:
                        seen.add(neighbour)
                        paths.append([*path, neighbour])
            connected.add(target)
        return [t for t in self.tables if t in connected]

    def render(self, context: Context) -> str:
        """Compact, DDL-like text for the prompt."""
        parts = []
        for name in context.tables:
            table = self.tables[name]
            columns = "\n".join(f"  {c} -- {d}" for c, d in table["columns"].items())
            parts.append(f"TABLE {name} -- {table['description']}\n{columns}")
        joins = [
            j
            for j in self.joins
            if all(side.split(".")[0].strip() in context.tables for side in j.split("="))
        ]
        if joins:
            parts.append("JOINS\n" + "\n".join(f"  {j}" for j in joins))
        if context.notes:
            parts.append("DEFINITIONS\n" + "\n".join(f"  {n}" for n in context.notes))
        return "\n\n".join(parts)


@lru_cache(maxsize=1)
def olist() -> Knowledge:
    folder = config.ROOT / "knowledge"
    schema = yaml.safe_load((folder / "schema.yaml").read_text())
    examples = yaml.safe_load((folder / "examples.yaml").read_text())
    return Knowledge(schema, examples)
