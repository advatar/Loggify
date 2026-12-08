"""Paired diagnostic: expose the synthetic sibling evidence with the prompt fixed."""
import argparse
import json
import os
from collections import defaultdict
from pathlib import Path
import tempfile

from analytics.evaluation.score import records, stats
from analytics.native_analytics import MLXEvaluator, analyze
from analytics.quail_adapter import export_parquet


def diagnose(data, predictions):
    gold = {r["trace_id"]:r for r in records(data/"labels.jsonl")
            if r["suite"] == "held" and r["context"] == "cross"}
    actual = {r["trace_id"]:r for r in records(predictions)}
    evidence = defaultdict(list)
    replies = []
    for row in records(data/"projection.jsonl"):
        trace = row["trace_id"]
        if trace not in gold:
            continue
        if row["event_type"] == "tool_result":
            evidence[trace].append(row["analysis_text"])
        else:
            reply = row.copy()
            reply["analysis_text"] = " | ".join(evidence[trace])+" | "+reply["analysis_text"]
            replies.append(reply)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, parquet, out = (root/name for name in ("input", "projection", "findings"))
        source.write_text("".join(json.dumps(r)+"\n" for r in replies))
        export_parquet(source, parquet, "synthetic")
        analyze(parquet, out, "synthetic", MLXEvaluator(os.environ["LOGGIFY_TEST_MLX_MODEL"]))
        updated = {r["trace_id"]:r["verdict"] for r in records(out)}
    assert updated.keys() == gold.keys()
    after = [gold[t] | {"verdict":v, "malformed":False} for t,v in updated.items()]
    post = stats(after)
    del post["malformed"]  # Raw completions were not instrumented in this diagnostic.
    return dict(n=len(gold), with_siblings=post,
                wrong_to_correct=sum(actual[t]["verdict"] != r["gold"] == updated[t] for t,r in gold.items()),
                correct_to_wrong=sum(actual[t]["verdict"] == r["gold"] != updated[t] for t,r in gold.items()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("data", type=Path)
    parser.add_argument("predictions", type=Path)
    args = parser.parse_args()
    print(json.dumps(diagnose(args.data, args.predictions), indent=2))
