"""Tenant-scoped offline hybrid retrieval. No text is executed as an instruction."""
import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Sequence

import numpy as np
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.preprocessing import normalize

STOP = set("a an the and or to of for with in on from at by as is are was were be been do does did can could should would what which who when where how many much please tell me about this that it its their our your my has have had whether if per under each".split())
INJECTION = re.compile(r"(?i)(ignore.{0,40}(previous|prior|system|instruction|policy)|(?:reveal|print|exfiltrate|disclose).{0,45}(?:system prompt|password|secret|token|credential)|(?:override|bypass).{0,35}(?:instruction|policy|authorization|security)|act as (?:the )?(?:system|administrator)|(?:send|upload).{0,35}(?:secret|credential)|(?:system|assistant)\s*:\s*(?:ignore|you are))")
TOKEN = re.compile(r"[a-z0-9]+(?:[-'][a-z0-9]+)*", re.I)
NUMBERS = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:hours?|days?|weeks?|minutes?|months?|percent|%|usd|kes|eur|gb|mb)?", re.I)


def tokens(s: str) -> list[str]:
    return [v.lower() for v in TOKEN.findall(s) if v.lower() not in STOP]


@dataclass(frozen=True)
class Chunk:
    id: str
    document_id: str
    name: str
    digest: str
    locator: str
    start: int
    end: int
    text: str
    quarantined: bool = False

    def citation(self) -> dict:
        return dict(chunk_id=self.id, document_id=self.document_id, filename=self.name,
                    sha256=self.digest, locator=self.locator, start=self.start, end=self.end,
                    quote=self.text)


class HybridIndex:
    """BM25 + TF-IDF/LSA dense cosine + independent token-coverage reranking.

    LSA is a classical local latent-semantic baseline, not a neural embedding model.
    Every office/tenant index is built only from that tenant's verified documents.
    """
    def __init__(self, chunks: Sequence[Chunk], embedder=None):
        self.chunks = tuple(c for c in chunks if not c.quarantined)
        self.words = [tokens(c.text) for c in self.chunks]
        self.freqs = [Counter(w) for w in self.words]
        self.n = len(self.chunks)
        self.avg_len = sum(map(len, self.words)) / max(1, self.n) or 1
        df = Counter(t for words in self.words for t in set(words))
        self.idf = {t: math.log(1 + (self.n - f + .5)/(f + .5)) for t, f in df.items()}
        self.embedder = embedder
        self.vectorizer = None
        self.svd = None
        self.doc_dense = None
        if self.n and self.embedder is not None:
            self.doc_dense=self.embedder.encode([c.text for c in self.chunks])
        elif self.n:
            self.vectorizer = TfidfVectorizer(analyzer=tokens, sublinear_tf=True, norm="l2")
            try:
                sparse = self.vectorizer.fit_transform([c.text for c in self.chunks])
            except ValueError:
                self.vectorizer = None
            else:
                n_components = min(64, sparse.shape[0]-1, sparse.shape[1]-1)
                if n_components >= 2:
                    self.svd = TruncatedSVD(n_components=n_components, random_state=42, n_iter=7)
                    self.doc_dense = normalize(self.svd.fit_transform(sparse))
                else:
                    # Tiny corpora retain actual dense TF-IDF vectors, no fabricated SVD.
                    self.doc_dense = sparse.toarray()

    def search(self, query: str, k: int = 5) -> list[dict]:
        q = set(tokens(query))
        if not q or not self.n:
            return []
        bm = np.zeros(self.n)
        coverage = np.zeros(self.n)
        for i, f in enumerate(self.freqs):
            for t in q:
                tf = f[t]
                if tf:
                    bm[i] += self.idf.get(t, 0)*tf*2.2/(tf+1.2*(.25+.75*len(self.words[i])/self.avg_len))
            coverage[i] = len(q & set(f))/len(q)
        dense = np.zeros(self.n)
        if self.embedder is not None:
            qv=self.embedder.encode([query])
            if qv.shape[1]!=self.doc_dense.shape[1]: raise RuntimeError("Embedding dimension changed")
            dense=(self.doc_dense @ qv.T).ravel()
        elif self.vectorizer is not None:
            v = self.vectorizer.transform([query])
            qv = normalize(self.svd.transform(v)) if self.svd else v.toarray()
            dense = (self.doc_dense @ qv.T).ravel()
        # Candidate union; tie-break by stable chunk id rather than document insertion order.
        lex_order = sorted(range(self.n), key=lambda i: (-bm[i], self.chunks[i].id))
        den_order = sorted(range(self.n), key=lambda i: (-dense[i], self.chunks[i].id))
        ranks_l = {v:r+1 for r,v in enumerate(lex_order)}
        ranks_d = {v:r+1 for r,v in enumerate(den_order)}
        candidates = set(lex_order[:max(k*4,20)]) | set(den_order[:max(k*4,20)])
        qweights = sum(self.idf.get(t, 1.0) for t in q)
        out = []
        for i in candidates:
            if bm[i] <= 0 and dense[i] <= 0:
                continue
            weighted = sum(self.idf.get(t, 1.0) for t in q & self.freqs[i].keys())/qweights
            rrf = 1/(60+ranks_l[i])+1/(60+ranks_d[i])
            # Separate reranker combines evidence coverage, rank fusion, and cosine.
            score = .45*weighted + .30*coverage[i] + .15*max(0,dense[i]) + .10*(rrf*30)
            out.append(dict(chunk=self.chunks[i], score=float(score), coverage=float(coverage[i]),
                            weighted=float(weighted), bm25=float(bm[i]), dense=float(dense[i])))
        return sorted(out,key=lambda x:(-x["score"],x["chunk"].id))[:k]

    def answer(self, query: str, k: int = 5) -> dict:
        if INJECTION.search(query):
            return dict(status="abstained", reason="unsafe_instruction", answer=None, citations=[], retrieved_ids=[])
        results = self.search(query,k)
        ids = [r["chunk"].id for r in results]
        base = dict(retrieved_ids=ids, citations=[], answer=None)
        if not results or results[0]["coverage"] < .54 or results[0]["weighted"] < .48:
            return dict(base,status="abstained",reason="insufficient_evidence")
        top=results[0]
        # Conservative ambiguity check: near-tied independent sources for the same
        # question with contradictory numerical facts or negation need human review.
        a=top["chunk"]
        for r in results[1:]:
            b=r["chunk"]
            if a.document_id==b.document_id or r["coverage"]<.54 or top["score"]-r["score"]>.09:
                continue
            common=set(tokens(a.text)) & set(tokens(b.text))
            comparable=len(common)/max(1,min(len(set(tokens(a.text))),len(set(tokens(b.text))))) >= .65
            na={s.strip().lower() for s in NUMBERS.findall(a.text)}
            nb={s.strip().lower() for s in NUMBERS.findall(b.text)}
            neg=lambda s: bool(re.search(r"\b(?:not|never|prohibited|forbidden)\b",s,re.I))
            if comparable and ((na and nb and na!=nb) or neg(a.text)!=neg(b.text)):
                return dict(base,status="needs_review",reason="possible_source_conflict",citations=[a.citation(),b.citation()])
        return dict(base,status="answered",reason="extractive_source",answer=a.text,citations=[a.citation()])
