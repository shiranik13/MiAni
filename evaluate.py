"""Offline P@5/MRR evaluation (lecture 4: 79/85/91; lecture 7: 5).

Input: [{"query_id":"q1", "relevant":["url1"],
         "rankings":{"baseline":["url2","url1"],"candidate":["url1"]}}]
Use identical candidate snapshots and human relevance judgments per query.
This script never searches, calls a model, or labels relevance automatically.
"""
import json
import sys


def evaluate(queries, k=5):
    if not queries or k < 1:
        raise ValueError('Provide labelled queries and positive k.')
    methods = set(queries[0]['rankings'])
    if not methods or any(set(q['rankings']) != methods for q in queries):
        raise ValueError('Every query must contain the same ranking methods.')
    totals = {m: {'P@5': 0., 'MRR@5': 0.} for m in sorted(methods)}
    for query in queries:
        relevant = set(query['relevant'])
        for method, ranking in query['rankings'].items():
            if len(ranking) != len(set(ranking)):
                raise ValueError('Rankings must use unique canonical URLs.')
            first = list(ranking[:k])
            totals[method]['P@5'] += sum(url in relevant for url in first) / k
            totals[method]['MRR@5'] += next((1 / i for i, url in enumerate(first, 1) if url in relevant), 0)
    return {m: {metric.replace('5', str(k)): score / len(queries) for metric, score in scores.items()}
            for m, scores in totals.items()}


if __name__ == '__main__':
    with open(sys.argv[1], encoding='utf8') as stream:
        print(json.dumps(evaluate(json.load(stream)), indent=2))
