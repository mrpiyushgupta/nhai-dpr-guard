"""Hybrid keyword (BM25) + pure-NumPy TF-IDF semantic clause retriever for IRC/MoRTH grounding."""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
from rank_bm25 import BM25Okapi


DEFAULT_RULES_PATH = Path(__file__).resolve().parent / "irc_morth_rules.json"
CUSTOM_RULES_PATH = Path(__file__).resolve().parent / "custom_rules.json"


def _tokenize(text: str) -> List[str]:
    tokens = re.findall(r"[a-z0-9]+(?:[:.-][a-z0-9]+)*", text.lower())
    bigrams = [f"{tokens[i]}_{tokens[i+1]}" for i in range(len(tokens) - 1)]
    return tokens + bigrams


class HybridClauseRetriever:
    """Retrieves exact IRC/MoRTH clauses using BM25 + TF-IDF cosine fusion.

    Implemented without compiled scikit-learn extensions for seamless on-premise
    Windows/AppControl compatibility and zero LLM hallucination.
    """

    def __init__(
        self,
        rules_path: Path | None = None,
        custom_rules_path: Path | None = None,
    ) -> None:
        self.rules_path = rules_path or DEFAULT_RULES_PATH
        self.custom_rules_path = custom_rules_path or CUSTOM_RULES_PATH
        self.rules: List[Dict[str, Any]] = []
        self._bm25: BM25Okapi | None = None
        self._vocab: Dict[str, int] = {}
        self._idf: np.ndarray | None = None
        self._doc_matrix: np.ndarray | None = None
        self.reload()

    def reload(self) -> None:
        rules: List[Dict[str, Any]] = []
        if self.rules_path.exists():
            data = json.loads(self.rules_path.read_text(encoding="utf-8"))
            rules.extend(data.get("rules", []))
        if self.custom_rules_path.exists():
            cdata = json.loads(self.custom_rules_path.read_text(encoding="utf-8"))
            rules.extend(cdata.get("rules", []))

        self.rules = rules
        if not self.rules:
            self._bm25 = None
            self._vocab = {}
            self._idf = None
            self._doc_matrix = None
            return

        corpus_texts = [
            f"{r.get('rule_id', '')} {r.get('standard', '')} {r.get('clause', '')} "
            f"{r.get('title', '')} {r.get('metric', '')} {r.get('description', '')} "
            f"{r.get('action_en', '')}"
            for r in self.rules
        ]
        tokenized = [_tokenize(doc) for doc in corpus_texts]
        self._bm25 = BM25Okapi(tokenized)

        # Build pure-NumPy TF-IDF matrix
        df: Counter[str] = Counter()
        for toks in tokenized:
            for t in set(toks):
                df[t] += 1
        self._vocab = {term: idx for idx, term in enumerate(sorted(df.keys()))}
        n_docs = len(tokenized)
        self._idf = np.array(
            [math.log((1 + n_docs) / (1 + df[t])) + 1.0 for t in sorted(df.keys())],
            dtype=float,
        )

        mat = np.zeros((n_docs, len(self._vocab)), dtype=float)
        for d_idx, toks in enumerate(tokenized):
            tf = Counter(toks)
            for term, cnt in tf.items():
                col = self._vocab[term]
                mat[d_idx, col] = (1.0 + math.log(cnt)) * self._idf[col]
            norm = np.linalg.norm(mat[d_idx])
            if norm > 0:
                mat[d_idx] /= norm
        self._doc_matrix = mat

    def search(self, query: str, top_k: int = 5) -> List[Dict[str, Any]]:
        if not self.rules or self._bm25 is None or self._doc_matrix is None or self._idf is None:
            return []

        q_tokens = _tokenize(query)
        bm25_scores = np.maximum(np.array(self._bm25.get_scores(q_tokens), dtype=float), 0.0)
        bm25_norm = bm25_scores / bm25_scores.max() if bm25_scores.max() > 0 else bm25_scores

        q_vec = np.zeros(len(self._vocab), dtype=float)
        q_tf = Counter(q_tokens)
        for term, cnt in q_tf.items():
            if term in self._vocab:
                col = self._vocab[term]
                q_vec[col] = (1.0 + math.log(cnt)) * self._idf[col]
        q_norm = np.linalg.norm(q_vec)
        if q_norm > 0:
            q_vec /= q_norm
        cos_scores = self._doc_matrix @ q_vec
        cos_norm = cos_scores / cos_scores.max() if cos_scores.max() > 0 else cos_scores

        hybrid = 0.55 * bm25_norm + 0.45 * cos_norm
        top_indices = np.argsort(hybrid)[::-1][:top_k]

        results: List[Dict[str, Any]] = []
        for idx in top_indices:
            score = float(hybrid[idx])
            if score <= 0.0:
                continue
            item = dict(self.rules[int(idx)])
            item["retrieval_score"] = round(score, 4)
            results.append(item)
        return results
