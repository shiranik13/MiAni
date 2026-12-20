"""Evaluate saved search candidates against manual judgments (JSONL)."""
import argparse
import json
import math
from pathlib import Path

from app import SearchRequest, Source, canonical_url, rank_sources, search_web


def metrics(urls: list[str], labels: dict[str, int], k: int = 5) -> dict[str, float]:
    # Labels: 0 = wrong/unknown identity, 1 = relevant, 2 = strongly supported.
    grades = [labels.get(canonical_url(url), 0) for url in urls[:k]]
    relevant = sum(grade > 0 for grade in grades)
    first = next((i for i, grade in enumerate(grades, 1) if grade > 0), None)

    def dcg(values):
        return sum((2 ** grade - 1) / math.log2(i + 1) for i, grade in enumerate(values, 1))

    ideal = dcg(sorted(labels.values(), reverse=True)[:k])
    total_relevant = sum(grade > 0 for grade in labels.values())
    return {
        f"P@{k}": relevant / k,
        f"MRR@{k}": 1 / first if first else 0,
        f"NDCG@{k}": dcg(grades) / ideal if ideal else 0,
        f"pool_recall@{k}": relevant / total_relevant if total_relevant else 0,
    }


def evaluate(record: dict, k: int = 5) -> dict:
    request = SearchRequest.model_validate(record["request"])
    sources = [Source.model_validate(s) for s in record["sources"]]
    labels = {canonical_url(url): grade for url, grade in record["labels"].items()}
    if any(type(grade) is not int or grade not in (0, 1, 2) for grade in labels.values()):
        raise ValueError("Labels must be integers 0, 1 or 2.")
    if any(canonical_url(source.url) not in labels for source in sources):
        raise ValueError("Every candidate needs a manual label.")
    return {mode: metrics([s.url for s in rank_sources(request, sources, mode)], labels, k)
            for mode in ("baseline", "bm25", "context", "hybrid")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="JSONL records")
    parser.add_argument("--collect", action="store_true", help="Collect candidates from requests in input")
    parser.add_argument("--output", type=Path, help="New JSONL file for collected candidates")
    parser.add_argument("--k", type=int, default=5, choices=range(1, 9))
    args = parser.parse_args()
    records = [json.loads(line) for line in args.file.read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.collect:
        if not args.output:
            parser.error("--collect requires --output")
        with args.output.open("x", encoding="utf-8") as out:
            for record in records:
                request = SearchRequest.model_validate(record["request"])
                sources = search_web(request)
                out.write(json.dumps({"request": request.model_dump(),
                                      "sources": [s.model_dump() for s in sources],
                                      "labels": {}}, ensure_ascii=False) + "\n")
        return
    if not records:
        parser.error("No records to evaluate")
    runs = [evaluate(record, args.k) for record in records]
    means = {mode: {metric: sum(run[mode][metric] for run in runs) / len(runs)
                    for metric in runs[0][mode]} for mode in runs[0]}
    print(json.dumps({"queries": len(runs), "mean": means, "per_query": runs},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
