"""T4 acceptance tests: ``requests.csv`` and ``output.csv`` readers and writers (design 5.2)."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from elevator.domain.config import BuildingConfig
from elevator.domain.messages import Request
from elevator.errors import InvalidInputError
from elevator.files.output_csv import OutputCsvReader, OutputCsvWriter, OutputRow
from elevator.files.requests_csv import RequestsCsvReader, RequestsCsvWriter
from tests import EXAMPLE_CONFIG

EXAMPLE = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
HEADER = "request_id,time_s,src,dst\n"


def example_config() -> BuildingConfig:
    return BuildingConfig.from_wire(EXAMPLE)


def e2_only_config() -> BuildingConfig:
    """Example where E1 stops only at -2..9, so floors 10..20 are served by E2 alone."""
    data = copy.deepcopy(EXAMPLE)
    data["building"]["elevators"][0]["floors"] = {"min": -2, "max": 9}
    return BuildingConfig.from_wire(data)


class TempDirTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def write(self, name: str, text: str) -> Path:
        path = self.dir / name
        path.write_text(text, encoding="utf-8", newline="")
        return path


class RequestsCsvReaderTest(TempDirTest):
    def read(self, body: str, config: BuildingConfig | None = None) -> list[Request]:
        path = self.write("requests.csv", HEADER + body)
        return RequestsCsvReader().read(path, config or example_config())

    def assert_rejected(self, body: str, line: int, fragment: str, config: BuildingConfig | None = None) -> None:
        with self.assertRaises(InvalidInputError) as ctx:
            self.read(body, config)
        paths = [issue.path for issue in ctx.exception.issues]
        self.assertIn(f"line {line}", paths)
        self.assertTrue(any(fragment in issue.message for issue in ctx.exception.issues), ctx.exception.lines())

    def test_contract_example(self) -> None:
        requests = self.read("R1,3.10,0,7\nR2,9.85,0,12\n")
        self.assertEqual(requests, [Request("R1", 3100, 0, 7), Request("R2", 9850, 0, 12)])

    def test_negative_floors_and_no_final_newline(self) -> None:
        self.assertEqual(self.read("B1,0,-2,5"), [Request("B1", 0, -2, 5)])

    def test_wrong_header(self) -> None:
        path = self.write("requests.csv", "id,time,src,target\nR1,3.10,0,7\n")
        with self.assertRaises(InvalidInputError) as ctx:
            RequestsCsvReader().read(path, example_config())
        self.assertEqual(ctx.exception.issues[0].path, "line 1")
        self.assertIn("header", ctx.exception.issues[0].message)

    def test_empty_file(self) -> None:
        path = self.write("requests.csv", "")
        with self.assertRaises(InvalidInputError):
            RequestsCsvReader().read(path, example_config())

    def test_src_equals_dst(self) -> None:
        self.assert_rejected("R1,3.10,0,7\nR2,4.00,5,5\n", 3, "K§13.6")

    def test_unservable_trip(self) -> None:
        # -2 is not an E2 floor and 15 is not an E1 floor in this configuration.
        self.assert_rejected("R1,3.10,-2,15\n", 2, "K§13.6", e2_only_config())
        self.assert_rejected("R1,3.10,0,25\n", 2, "K§13.6")

    def test_unsorted_times(self) -> None:
        self.assert_rejected("R1,9.85,0,12\nR2,3.10,0,7\n", 3, "earlier")

    def test_ties_in_any_order_are_accepted(self) -> None:
        # D24: equal times are kept in file order, whatever the order of the IDs.
        requests = self.read("R2,3.10,0,7\nR10,3.10,0,8\nR1,3.10,0,9\n")
        self.assertEqual([r.request_id for r in requests], ["R2", "R10", "R1"])

    def test_duplicate_id(self) -> None:
        self.assert_rejected("R1,3.10,0,7\nR1,9.85,0,12\n", 3, "duplicate")

    def test_retry_suffix_is_reserved(self) -> None:
        self.assert_rejected("R1-retry1,3.10,0,7\n", 2, "-retry")

    def test_bad_time_values(self) -> None:
        for text in ("nan", "inf", "-1", "abc", "", "1e3", "3,1"):
            with self.subTest(text=text):
                body = f"R1,{text},0,7\n" if text != "3,1" else '"R1","3,1",0,7\n'
                self.assert_rejected(body, 2, "time_s")

    def test_bad_floor_and_cell_count(self) -> None:
        self.assert_rejected("R1,3.10,zero,7\n", 2, "src")
        self.assert_rejected("R1,3.10,0,7.5\n", 2, "dst")
        self.assert_rejected("R1,3.10,0\n", 2, "4 cells")
        self.assert_rejected(",3.10,0,7\n", 2, "empty")

    def test_every_bad_row_is_listed(self) -> None:
        with self.assertRaises(InvalidInputError) as ctx:
            self.read("R1,3.10,0,0\nR2,x,0,7\nR3,5.0,0,7\nR3,6.0,0,7\n")
        self.assertEqual([i.path for i in ctx.exception.issues], ["line 2", "line 3", "line 5"])


class RequestsCsvWriterTest(TempDirTest):
    def test_output_is_byte_exact(self) -> None:
        path = self.dir / "out.csv"
        RequestsCsvWriter().write(path, [Request("R1", 3100, 0, 7), Request("R2", 9850, -2, 12)])
        self.assertEqual(path.read_bytes(), b"request_id,time_s,src,dst\nR1,3.100,0,7\nR2,9.850,-2,12\n")

    def test_round_trip(self) -> None:
        requests = [Request("R1", 5, 0, 7), Request("R2", 22217, 10, 0)]
        path = self.dir / "out.csv"
        RequestsCsvWriter().write(path, requests)
        self.assertEqual(RequestsCsvReader().read(path, example_config()), requests)


class OutputCsvTest(TempDirTest):
    ROWS = [
        OutputRow("R1", 3100, 0, 7, "E1", "ASSIGN", 0),
        OutputRow("R1", 5100, 0, 7, "E1", "PICKUP", 0),
        OutputRow("R1", 22217, 0, 7, "E1", "DROPOFF", 7),
    ]

    def test_writer_is_byte_exact(self) -> None:
        path = self.dir / "output.csv"
        OutputCsvWriter().write(path, self.ROWS)
        expected = (
            "request_id,time_s,src,dst,elevator_id,event,floor\n"
            "R1,3.100,0,7,E1,ASSIGN,0\n"
            "R1,5.100,0,7,E1,PICKUP,0\n"
            "R1,22.217,0,7,E1,DROPOFF,7\n"
        )
        self.assertEqual(path.read_bytes(), expected.encode("utf-8"))

    def test_reader_round_trip(self) -> None:
        path = self.dir / "output.csv"
        OutputCsvWriter().write(path, self.ROWS)
        self.assertEqual(OutputCsvReader().read(path), self.ROWS)

    def test_reader_accepts_contract_example(self) -> None:
        path = self.write(
            "output.csv",
            "request_id,time_s,src,dst,elevator_id,event,floor\nR1,3.10,0,7,E1,ASSIGN,0\nR1,22.22,0,7,E1,DROPOFF,7\n",
        )
        self.assertEqual(OutputCsvReader().read(path)[1].time_ms, 22220)

    def test_reader_rejects_bad_rows(self) -> None:
        path = self.write(
            "output.csv",
            "request_id,time_s,src,dst,elevator_id,event,floor\nR1,3.10,0,7,E1,BOARD,0\nR1,x,0,7,E1,PICKUP,0\n",
        )
        with self.assertRaises(InvalidInputError) as ctx:
            OutputCsvReader().read(path)
        self.assertEqual([i.path for i in ctx.exception.issues], ["line 2", "line 3"])

    def test_row_rejects_unknown_event(self) -> None:
        with self.assertRaises(ValueError):
            OutputRow("R1", 0, 0, 7, "E1", "BOARD", 0)


if __name__ == "__main__":
    unittest.main()
