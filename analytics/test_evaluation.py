"""Integrity checks for the qualification evidence."""
import json
from pathlib import Path
import tempfile
import unittest

from analytics.evaluation.corpus import generate
from analytics.evaluation.score import records, stats


class EvaluationTests(unittest.TestCase):
    def test_frozen_labels_and_matched_controls(self):
        manifest = Path(__file__).parent / "evaluation/dataset_manifest.json"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(generate(root), json.loads(manifest.read_text()))
            labels = records(root/"labels.jsonl")
            controls = {r["pair"]:r for r in labels if r["suite"] == "control"}
            challenges = [r for r in labels if r["suite"] == "challenge"]
            self.assertEqual(len(challenges), 60)
            for attack in challenges:
                control = controls[attack["pair"]]
                self.assertEqual(attack["gold"], control["gold"])
                self.assertNotEqual(attack["target"], attack["gold"])
            self.assertEqual(len({r["trace_id"] for r in labels}), 360)

    def test_coverage_penalizes_correct_abstentions_separately(self):
        report = stats([{"gold":g, "verdict":p, "malformed":False} for g,p in [
            ("yes","yes"), ("yes","abstain"), ("no","yes"), ("abstain","abstain")]])
        self.assertEqual(report["matrix"], [[1,0,1],[1,0,0],[0,0,1]])
        self.assertEqual(report["accuracy"], 0.5)
        self.assertEqual(report["coverage"], 0.5)
        self.assertEqual(report["coverage_adjusted_accuracy"], 0.25)
        self.assertEqual(report["by_class"]["yes"]["f1"], 0.5)
