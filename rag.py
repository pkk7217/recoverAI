"""Retrieval for the RAG layer: TF-IDF + cosine similarity, pure Python, no downloads.

The knowledge base is tiny (a dozen curated passages), so lexical retrieval is enough to start
and is easy to explain. For the paper you can add an embedding retriever (sentence-transformers
+ ChromaDB) behind the same `search()` method and compare the two as an extra experiment.
"""
import json
import math
import re
from collections import Counter
from pathlib import Path

KB_PATH = Path(__file__).parent / "knowledge_base.json"
STOP = set("""a an and are as at be but by for from has have in into is it its of on or that the their
this to was were which with than then so such can may more most also not no per about over under""".split())


def _tokens(text):
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and len(w) > 1]


class Retriever:
    def __init__(self, path=KB_PATH):
        self.docs = json.loads(Path(path).read_text(encoding="utf-8"))
        toks = [_tokens(f"{d['topic']} {d.get('keywords', '')} {d['text']}") for d in self.docs]
        n = len(toks)
        df = Counter(w for t in toks for w in set(t))
        self.idf = {w: math.log((1 + n) / (1 + c)) + 1 for w, c in df.items()}
        self.vecs = [self._vector(t) for t in toks]

    def _vector(self, toks):
        tf = Counter(toks)
        vec = {w: (1 + math.log(c)) * self.idf[w] for w, c in tf.items() if w in self.idf}
        norm = math.sqrt(sum(x * x for x in vec.values()))
        return {w: x / norm for w, x in vec.items()} if norm else {}

    def search(self, query, k=3, min_score=0.05):
        q = self._vector(_tokens(query))
        scored = []
        for doc, vec in zip(self.docs, self.vecs):
            score = sum(w * vec.get(t, 0.0) for t, w in q.items())
            if score >= min_score:
                scored.append((score, doc))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [{**d, "score": round(s, 3)} for s, d in scored[:k]]
