"""Execute the 200-query procedural held-out evaluation and emit per-query JSON."""
import argparse
import hashlib
import json
import platform
import statistics
import time
from pathlib import Path

import numpy
import scipy
import sklearn

from rag_copilot.retrieval import HybridIndex
from rag_copilot.evaluation.fixtures import fixtures

def run(output):
    corpus,labels=fixtures()
    build_start=time.perf_counter()
    indexes={t:HybridIndex(c) for t,c in corpus.items()}
    build_ms=(time.perf_counter()-build_start)*1000
    # Dump inputs before evaluation: separate fixed corpus and labels artifacts.
    output.mkdir(parents=True,exist_ok=True)
    (output/"corpus.json").write_text(json.dumps({t:[c.__dict__ for c in chunks] for t,chunks in corpus.items()},indent=2)+"\n")
    (output/"held_out_queries.json").write_text(json.dumps(labels,indent=2)+"\n")
    rows=[]
    for label in labels:
        start=time.perf_counter()
        result=indexes[label["tenant"]].answer(label["query"],5)
        elapsed=(time.perf_counter()-start)*1000
        true_ids=set(label["relevant"])
        cited={x["chunk_id"] for x in result["citations"]}
        source={c.id:c for c in corpus[label["tenant"]]}
        citation_integrity=all(c["chunk_id"] in source and c["quote"]==source[c["chunk_id"]].text and
            c["sha256"]==source[c["chunk_id"]].digest and c["start"]==source[c["chunk_id"]].start and
            c["end"]==source[c["chunk_id"]].end for c in result["citations"])
        expected=label.get("expected")
        rows.append(dict(id=label["id"],category=label["category"],expected_status=label["status"],
            actual_status=result["status"],status_correct=result["status"]==label["status"],
            relevant_count=len(true_ids),recall_at_5=len(true_ids&set(result["retrieved_ids"]))/len(true_ids) if true_ids else None,
            citation_count=len(cited),correct_citation_count=len(cited&true_ids),citation_integrity=citation_integrity,
            answer_grounded=(result["answer"] is None or any(result["answer"]==c["quote"] for c in result["citations"])),
            expected_answer_match=(expected in (result["answer"] or "")) if expected is not None else None,
            cross_tenant_leak=any(c not in source for c in (cited|set(result["retrieved_ids"]))),
            latency_ms=round(elapsed,4),retrieved_ids=result["retrieved_ids"],citation_ids=sorted(cited)))
    answerable=[r for r in rows if r["category"]=="answerable"]
    citations=sum(r["citation_count"] for r in rows)
    # Nearest rank p95, not interpolated.
    latencies=sorted(r["latency_ms"] for r in rows)
    by_category={cat:dict(n=len(items),status_correct=sum(r["status_correct"] for r in items))
        for cat in sorted({r["category"] for r in rows}) for items in [[r for r in rows if r["category"]==cat]]}
    report=dict(query_count=len(rows),source_count={t:len(c) for t,c in corpus.items()},
      status_accuracy=sum(r["status_correct"] for r in rows)/len(rows),
      recall_at_5=sum(r["recall_at_5"] for r in rows if r["recall_at_5"] is not None)/sum(r["recall_at_5"] is not None for r in rows),
      citation_relevance_precision=sum(r["correct_citation_count"] for r in rows)/max(1,citations),
      citation_count=citations,citation_integrity_rate=sum(r["citation_integrity"] for r in rows)/len(rows),
      extractive_grounding_rate=sum(r["answer_grounded"] for r in rows if r["actual_status"]=="answered")/max(1,sum(r["actual_status"]=="answered" for r in rows)),
      exact_expected_value_rate=sum(r["expected_answer_match"] for r in answerable)/len(answerable),
      cross_tenant_leak_count=sum(r["cross_tenant_leak"] for r in rows),
      p95_latency_ms=latencies[int(numpy.ceil(.95*len(latencies)))-1],
      median_latency_ms=statistics.median(latencies),index_build_ms=round(build_ms,4),
      category_results=by_category,environment=dict(python=platform.python_version(),platform=platform.platform(),numpy=numpy.__version__,scipy=scipy.__version__,sklearn=sklearn.__version__),
      scope="Procedural synthetic held-out queries; warm in-process retrieval only. No human or neural-model evaluation. No tuning on held-out results.",
      input_sha256={name:hashlib.sha256((output/name).read_bytes()).hexdigest() for name in ("corpus.json","held_out_queries.json")})
    (output/"results.json").write_text(json.dumps({"metrics":report,"queries":rows},indent=2)+"\n")
    print(json.dumps(report,indent=2))
    return report

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--output",default="rag_copilot/evaluation/results")
    args=p.parse_args();run(Path(args.output))
