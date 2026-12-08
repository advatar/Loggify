"""Isolated inference experiments. No changes to the adapter's decision policy."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import mlx.core as mx
from mlx_lm import batch_generate
from mlx_lm.models.cache import make_prompt_cache

from analytics.evaluation.scale import projection
from analytics.native_analytics import MLXEvaluator, parse_verdict


def measure():
    model_path = os.environ["LOGGIFY_TEST_MLX_MODEL"]
    start = perf_counter()
    evaluator = MLXEvaluator(model_path)
    mx.synchronize()
    first_load = perf_counter()-start
    del evaluator
    mx.clear_cache()
    start = perf_counter()
    evaluator = MLXEvaluator(model_path)
    mx.synchronize()
    reload_s = perf_counter()-start
    # Ask the deployed wrapper for the actual rendered prompt without running inference.
    def tokens(text):
        with patch.object(evaluator, "generate", return_value="NO") as capture:
            evaluator.evaluate("unsupported_claim", text)
        prompt = capture.call_args.kwargs["prompt"]
        bos = evaluator.tokenizer.bos_token
        return evaluator.tokenizer.encode(prompt, add_special_tokens=bos is None or not prompt.startswith(bos))

    texts = [projection(i)["analysis_text"] for i in range(1000)]
    start = perf_counter()
    inputs = [tokens(t) for t in texts[:100]]
    prep = perf_counter()-start
    gen = evaluator.generate
    def single(ids, **kw):
        return parse_verdict(gen(evaluator.model, evaluator.tokenizer, prompt=ids,
                                 verbose=False, max_tokens=8, **kw))

    def batches(order):
        results = [None]*len(order)
        for i in range(0,len(order),8):
            group = order[i:i+8]
            raw = batch_generate(evaluator.model, evaluator.tokenizer,
                                 [inputs[k] for k in group], max_tokens=8)
            for k, text in zip(group, raw.texts, strict=True):
                results[k] = parse_verdict(text)
        return results

    # Only the role and shared instruction prefix can enter the reusable cache.
    sentinel = tokens("Zebra sentinel, absent from every measurement.")
    prefix = []
    for group in zip(sentinel, *inputs):
        if len(set(group)) != 1:
            break
        prefix.append(group[0])

    def cached():
        cache = make_prompt_cache(evaluator.model)
        evaluator.model(mx.array([prefix]), cache=cache)
        mx.eval([layer.state for layer in cache])
        return [single(ids[len(prefix):], prompt_cache=copy.deepcopy(cache)) for ids in inputs]

    def reuse_identical():
        seen = {}
        output = []
        for text in texts:
            if text not in seen:
                seen[text] = single(tokens(text))
            output.append(seen[text])
        return output

    single(inputs[0])
    timings = {}
    reference = None
    tests = [("serial_100", lambda:[single(ids) for ids in inputs]),
             ("batch8_100", lambda:batches(list(range(100)))),
             ("sorted_batch8_100", lambda:batches(sorted(range(100), key=lambda k:len(inputs[k])))),
             ("shared_prefix_100", cached), ("identical_text_1000", reuse_identical)]
    for name, run in tests:
        mx.reset_peak_memory()
        begin = perf_counter()
        values = run()
        mx.synchronize()
        elapsed = perf_counter()-begin
        if reference is None:
            reference = values
        # Reconstruct the deployed findings serialization for comparison with the full serial run.
        digest = hashlib.sha256()
        for i, verdict in enumerate(values):
            r = projection(i)
            record = {k:r[k] for k in ("tenant_id","trace_id","span_id","agent_run_id")}
            record.update(task="unsupported_claim", verdict=verdict)
            digest.update((json.dumps(record, sort_keys=True)+"\n").encode())
        timings[name] = dict(seconds=elapsed, findings_sha256=digest.hexdigest(),
                             first100_disagreements=sum(a!=b for a,b in zip(reference,values)),
                             mlx_peak_bytes=mx.get_peak_memory())
    return dict(first_init_s=first_load, in_process_reload_s=reload_s, prefix_tokens=len(prefix),
                prepare_100_s=prep, unique_texts_1000=len(set(texts)), runs=timings)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(measure(), indent=2)+"\n")
