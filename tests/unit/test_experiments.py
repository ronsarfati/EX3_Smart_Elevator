"""T13 unit tests: Student t table, paired comparison, traffic file names, the experiment grid."""

import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from elevator.errors import InvalidInputError
from elevator.experiments import compare
from elevator.experiments.compare import (
    CSV_COLUMNS,
    ExperimentRunner,
    PairedComparison,
    discover_traffic_files,
    load_traffic_case,
    t_critical,
)
from elevator.files.config_validator import load_config
from elevator.sim.engine import SimulationEngine
from tests import EXAMPLE_CONFIG

METHODS = ("cost", "round_robin", "nearest")


def write_traffic(folder: Path, name: str, profile: str, num_requests: int = 6) -> Path:
    path = folder / name
    path.write_text(json.dumps({"profile": profile, "duration_s": 60, "num_requests": num_requests}), encoding="utf-8")
    return path


def fake_run(profile: str, load: str, seed: int, method: str, mean_total_s: float) -> dict:
    """A run dict as returned by ``ExperimentRunner.run``; only the main metric matters here."""
    metrics = {key: 0 for key in compare.METRIC_KEYS}
    metrics.update(passengers=10, mean_total_s=mean_total_s)
    return {"profile": profile, "load": load, "seed": seed, "method": method, "requests": 10, "metrics": metrics}


class StudentTableTest(unittest.TestCase):
    def test_table_values(self) -> None:
        self.assertEqual(t_critical(1), 12.706)
        self.assertEqual(t_critical(2), 4.303)
        self.assertEqual(t_critical(19), 2.093)
        self.assertEqual(t_critical(30), 2.042)

    def test_normal_value_beyond_30(self) -> None:
        self.assertEqual(t_critical(31), 1.96)
        self.assertEqual(t_critical(1000), 1.96)

    def test_zero_df_rejected(self) -> None:
        with self.assertRaises(ValueError):
            t_critical(0)


class PairedComparisonTest(unittest.TestCase):
    def test_hand_example(self) -> None:
        # Differences 1, 2, 3: mean 2, sample std 1, interval 2 +- 4.303 * 1 / sqrt(3) (design T13).
        result = PairedComparison.compute([11.0, 12.0, 13.0], [10.0, 10.0, 10.0])
        half_width = 4.303 / math.sqrt(3)
        self.assertEqual(result["n"], 3)
        self.assertAlmostEqual(result["mean_diff_s"], 2.0)
        self.assertAlmostEqual(result["std_s"], 1.0)
        self.assertAlmostEqual(result["ci_low_s"], 2.0 - half_width)
        self.assertAlmostEqual(result["ci_high_s"], 2.0 + half_width)

    def test_sign_is_baseline_minus_method(self) -> None:
        result = PairedComparison.compute([1.0, 2.0], [3.0, 5.0])
        self.assertAlmostEqual(result["mean_diff_s"], -2.5)

    def test_identical_samples_give_zero_width(self) -> None:
        result = PairedComparison.compute([5.0, 6.0, 7.0], [5.0, 6.0, 7.0])
        self.assertEqual((result["mean_diff_s"], result["ci_low_s"], result["ci_high_s"]), (0.0, 0.0, 0.0))

    def test_length_mismatch_rejected(self) -> None:
        with self.assertRaises(ValueError):
            PairedComparison.compute([1.0, 2.0], [1.0])

    def test_fewer_than_two_pairs_rejected(self) -> None:
        with self.assertRaises(ValueError):
            PairedComparison.compute([1.0], [2.0])


class TrafficFilesTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_profile_with_underscore_and_load_from_name(self) -> None:
        case = load_traffic_case(write_traffic(self.folder, "up_peak_heavy.json", "up_peak", 150))
        self.assertEqual((case.profile, case.load, case.settings.num_requests), ("up_peak", "heavy", 150))

    def test_name_and_content_must_agree(self) -> None:
        with self.assertRaises(InvalidInputError):
            load_traffic_case(write_traffic(self.folder, "lunch_light.json", "up_peak"))

    def test_unknown_profile_in_name_rejected(self) -> None:
        for name in ("rush_light.json", "light.json", "lunch_.json"):
            with self.subTest(name=name), self.assertRaises(InvalidInputError):
                load_traffic_case(write_traffic(self.folder, name, "lunch"))

    def test_missing_or_empty_folder_rejected(self) -> None:
        with self.assertRaises(InvalidInputError):
            discover_traffic_files(self.folder / "missing")
        with self.assertRaises(InvalidInputError):
            discover_traffic_files(self.folder)

    def test_repository_has_the_eight_d12_files(self) -> None:
        files = discover_traffic_files(EXAMPLE_CONFIG.parent / "traffic")
        cases = {(c.profile, c.load): c.settings for c in map(load_traffic_case, files)}
        self.assertEqual(len(cases), 8)
        for (profile, load), settings in cases.items():
            # C8: light = 40, heavy = 150 requests per 600 s.
            self.assertEqual(settings.num_requests, {"light": 40, "heavy": 150}[load], profile)
            self.assertEqual(settings.duration_s, 600.0)


class ExperimentRunnerTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)
        self.config = load_config(EXAMPLE_CONFIG)
        # Written heavy first and lunch first, to check that the grid order does not follow the file order.
        self.files = [
            write_traffic(self.folder, "lunch_heavy.json", "lunch", 8),
            write_traffic(self.folder, "up_peak_light.json", "up_peak", 5),
            write_traffic(self.folder, "up_peak_heavy.json", "up_peak", 8),
        ]

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def runner(self, seeds=(1, 2), methods=METHODS) -> ExperimentRunner:
        return ExperimentRunner(self.config, self.files, seeds, methods)

    def test_grid_size_and_order(self) -> None:
        runs = self.runner().run()
        self.assertEqual(len(runs), 3 * 2 * 3)
        cells = list(dict.fromkeys((r["profile"], r["load"]) for r in runs))
        self.assertEqual(cells, [("up_peak", "light"), ("up_peak", "heavy"), ("lunch", "heavy")])
        self.assertTrue(all(r["metrics"]["passengers"] == r["requests"] for r in runs))

    def test_every_method_gets_same_requests_and_seed(self) -> None:
        seen: dict[tuple[int, int], list] = {}
        original = SimulationEngine.load_requests

        def recording_load(engine, requests):
            # Key: (config seed -> boarding draws of D20, request count -> traffic file).
            seen.setdefault((engine._config.seed, len(requests)), []).append(tuple(requests))
            return original(engine, requests)

        with mock.patch.object(SimulationEngine, "load_requests", recording_load):
            self.runner(seeds=(3, 4)).run()
        self.assertEqual(sorted(seed for seed, _ in seen), [3, 3, 4, 4])
        for key, lists in seen.items():
            if key[1] == 8:  # two traffic files share 8 requests: 3 methods x 2 files
                self.assertEqual(len(lists), 6)
            else:
                self.assertEqual(len(lists), 3)
                self.assertEqual(len(set(lists)), 1, f"methods got different requests for {key}")
        # Different seeds give different requests.
        self.assertNotEqual(seen[(3, 5)][0], seen[(4, 5)][0])

    def test_same_inputs_same_results(self) -> None:
        self.assertEqual(self.runner().run(), self.runner().run())

    def test_progress_called_once_per_cell(self) -> None:
        lines: list[str] = []
        ExperimentRunner(self.config, self.files[1:2], (1, 2), METHODS, progress=lines.append).run()
        self.assertEqual(lines, ["up_peak light: 2 seeds x 3 methods done"])

    def test_invalid_arguments_rejected_before_running(self) -> None:
        for seeds, methods in (((1,), METHODS), ((1, 1), METHODS), ((1, 2), ("round_robin", "nearest"))):
            with self.subTest(seeds=seeds, methods=methods), self.assertRaises(InvalidInputError):
                self.runner(seeds=seeds, methods=methods)

    def test_two_files_for_one_cell_rejected(self) -> None:
        other = self.folder / "other"
        other.mkdir()
        duplicate = write_traffic(other, "lunch_heavy.json", "lunch", 9)
        with self.assertRaises(InvalidInputError):
            ExperimentRunner(self.config, [*self.files, duplicate], (1, 2), METHODS)

    def test_summarize_means_and_paired_comparisons(self) -> None:
        runs = [
            fake_run("lunch", "light", seed, method, value)
            for seed, values in ((1, (10.0, 11.0, 9.0)), (2, (20.0, 22.0, 19.0)), (3, (30.0, 33.0, 29.0)))
            for method, value in zip(METHODS, values)
        ]
        summary = self.runner().summarize(runs)
        self.assertEqual(summary["methods"], list(METHODS))
        self.assertEqual(summary["seeds"], [1, 2, 3])
        (cell,) = summary["cells"]
        self.assertAlmostEqual(cell["means"]["cost"]["mean_total_s"], 20.0)
        self.assertAlmostEqual(cell["means"]["round_robin"]["mean_total_s"], 22.0)
        rr = cell["comparisons"]["round_robin"]  # differences 1, 2, 3: the hand example
        self.assertAlmostEqual(rr["mean_diff_s"], 2.0)
        self.assertAlmostEqual(rr["ci_low_s"], 2.0 - 4.303 / math.sqrt(3))
        self.assertEqual(rr["verdict"], "no significant difference")  # 2 +- 2.48 contains 0
        nearest = cell["comparisons"]["nearest"]  # differences -1, -1, -1: nearest faster, zero width
        self.assertAlmostEqual(nearest["mean_diff_s"], -1.0)
        self.assertEqual(nearest["verdict"], "baseline faster")
        self.assertNotIn("cost", cell["comparisons"])

    def test_summarize_cost_faster_verdict(self) -> None:
        # Differences 2.0 and 2.1: interval 2.05 +- 12.706 * 0.0707 / sqrt(2) = [1.41, 2.69], above 0.
        runs = [fake_run("lunch", "light", 1, "cost", 10.0), fake_run("lunch", "light", 1, "nearest", 12.0),
                fake_run("lunch", "light", 2, "cost", 10.0), fake_run("lunch", "light", 2, "nearest", 12.1)]
        cell = self.runner().summarize(runs)["cells"][0]
        self.assertEqual(cell["comparisons"]["nearest"]["verdict"], "cost faster")

    def test_summarize_rejects_unpaired_seeds(self) -> None:
        runs = [fake_run("lunch", "light", 1, "cost", 10.0), fake_run("lunch", "light", 2, "cost", 10.0),
                fake_run("lunch", "light", 1, "nearest", 12.0), fake_run("lunch", "light", 3, "nearest", 12.0)]
        with self.assertRaises(InvalidInputError):
            self.runner().summarize(runs)

    def test_write_produces_the_three_files(self) -> None:
        runner = self.runner()
        runs = runner.run()
        summary = runner.summarize(runs)
        out = self.folder / "results" / "nested"
        runner.write(out, runs, summary)
        csv_lines = (out / "compare.csv").read_text(encoding="utf-8").splitlines()
        self.assertEqual(csv_lines[0], ",".join(CSV_COLUMNS))
        self.assertEqual(len(csv_lines), 1 + len(runs))
        self.assertRegex(csv_lines[1], r"^up_peak,light,1,cost,5,5,\d+\.\d{3},")
        loaded = json.loads((out / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(len(loaded["cells"]), 3)
        self.assertEqual(set(loaded["cells"][0]["comparisons"]), {"round_robin", "nearest"})
        markdown = (out / "summary.md").read_text(encoding="utf-8")
        self.assertIn("| up_peak | light | 5 |", markdown)
        self.assertIn("round_robin - cost", markdown)


if __name__ == "__main__":
    unittest.main()
