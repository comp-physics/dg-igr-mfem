#!/usr/bin/env python3
"""Static tests for the paper manifest and command builder."""

from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
RUNNER_PATH = ROOT / "scripts" / "run_paper_cases.py"
SPEC = importlib.util.spec_from_file_location("paper_runner", RUNNER_PATH)
assert SPEC and SPEC.loader
RUNNER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RUNNER)


class PaperRunnerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.manifest = RUNNER.load_manifest(ROOT / "paper" / "cases.json")
        cls.by_id = {case["id"]: case for case in cls.manifest["cases"]}

    def test_expected_cases(self) -> None:
        self.assertEqual(
            set(self.by_id),
            {"sedov_taylor", "inoue_hattori", "supersonic_cylinder"},
        )

    def test_historical_solver_selection_is_preserved(self) -> None:
        self.assertEqual(self.manifest["defaults"]["common_args"], [])
        for case_id in ("sedov_taylor", "inoue_hattori"):
            args = self.by_id[case_id]["profiles"]["full"]
            self.assertNotIn("-ils", args)
            self.assertNotIn("--igr-linear-solver", args)
        cylinder = self.by_id["supersonic_cylinder"]["profiles"]["full"]
        solver = cylinder[cylinder.index("--igr-linear-solver") + 1]
        self.assertEqual(solver, "gmres")

    def test_full_profiles_match_included_figure_tokens(self) -> None:
        expected = {
            "sedov_taylor": ("3", "2", "1.0", "0.25", "5.0"),
            "inoue_hattori": ("3", "2", "10.0", "0.25", "5.0"),
            "supersonic_cylinder": ("2", "3", None, "0.95", "1.0"),
        }
        for case_id, values in expected.items():
            args = self.by_id[case_id]["profiles"]["full"]
            option_value = lambda option: args[args.index(option) + 1]
            self.assertEqual(
                (
                    option_value("-o"),
                    option_value("-rp"),
                    option_value("-tf") if "-tf" in args else None,
                    option_value("-c"),
                    option_value("-ca"),
                ),
                values,
            )

    def test_command_builder_uses_requested_ranks(self) -> None:
        command = RUNNER.build_command(
            self.manifest,
            self.by_id["sedov_taylor"],
            "full",
            6,
            "/test/mpirun",
        )
        self.assertEqual(command[:3], ["/test/mpirun", "-np", "6"])
        self.assertIn("-no-glvis", command)
        self.assertNotIn("-ils", command)

    def test_cylinder_uses_recorded_rank_count(self) -> None:
        self.assertEqual(
            RUNNER.configured_ranks(
                self.manifest,
                self.by_id["supersonic_cylinder"],
                "full",
            ),
            [64],
        )

    def test_manifest_is_json_roundtrip_stable(self) -> None:
        encoded = json.dumps(self.manifest, sort_keys=True)
        self.assertEqual(json.loads(encoded), self.manifest)


if __name__ == "__main__":
    unittest.main()
