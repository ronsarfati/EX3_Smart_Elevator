"""T16: the C++ stop planner gives exactly Python's plans (design 2.4, annex A, D7, C1).

Compared through the ``plan`` command of ``alloc_cli``: the annex A table and 500 seeded random inputs.
"""

from __future__ import annotations

import random
import unittest

from elevator.core.planner import Anchor, PlanPassenger, StopPlanner
from elevator.errors import PlanningError
from tests.equivalence.cpp_support import CppTestCase

RANDOM_CASES = 500


def wire_passenger(p: PlanPassenger) -> dict:
    return {"pid": p.pid, "src": p.src, "dst": p.dst, "seq": p.seq}


def python_stops(anchor: Anchor, riders: list[PlanPassenger], waiting: list[PlanPassenger]) -> list[dict] | None:
    """Python's plan in the wire form of the ``plan`` command, or ``None`` on ``PlanningError``."""
    try:
        plan = StopPlanner.plan(anchor, riders, waiting)
    except PlanningError:
        return None
    return [{"floor": s.floor, "exits": list(s.exits), "boards": list(s.boards)} for s in plan.stops]


def random_case(rng: random.Random) -> tuple[Anchor, list[PlanPassenger], list[PlanPassenger]]:
    """Random anchor and passengers on floors -5..15, with seq numbers in shuffled order."""
    anchor = Anchor(floor=rng.randint(-5, 15), direction=rng.choice((1, -1)), stopped=rng.random() < 0.5)
    count = rng.randint(0, 12)
    seqs = rng.sample(range(100), count)
    riders: list[PlanPassenger] = []
    waiting: list[PlanPassenger] = []
    for index in range(count):
        src = rng.randint(-5, 15)
        dst = rng.choice([f for f in range(-5, 16) if f != src])
        passenger = PlanPassenger(pid=f"P{index}", src=src, dst=dst, seq=seqs[index])
        (riders if rng.random() < 0.4 else waiting).append(passenger)
    return anchor, riders, waiting


class StopPlannerEquivalenceTest(CppTestCase):
    def cpp_stops(self, anchor: Anchor, riders: list[PlanPassenger], waiting: list[PlanPassenger]) -> list[dict] | None:
        reply = self.process.call({
            "cmd": "plan",
            "anchor": {"floor": anchor.floor, "direction": anchor.direction, "stopped": anchor.stopped},
            "riders": [wire_passenger(p) for p in riders],
            "waiting": [wire_passenger(p) for p in waiting],
        })
        return reply["stops"] if reply.get("ok") else None

    def assert_same_plan(self, anchor: Anchor, riders: list[PlanPassenger], waiting: list[PlanPassenger]) -> None:
        self.assertEqual(self.cpp_stops(anchor, riders, waiting), python_stops(anchor, riders, waiting))

    def test_annex_a_table(self) -> None:
        up_at_5 = Anchor(floor=5, direction=1, stopped=False)
        cases = {
            "rider to 7, waiting 3->8 and 9->2": (
                up_at_5, [PlanPassenger("r", 1, 7, 0)], [PlanPassenger("a", 3, 8, 1), PlanPassenger("b", 9, 2, 2)]),
            "rider to 9, waiting 9->2, 9->12, 4->10": (
                up_at_5, [PlanPassenger("r", 1, 9, 0)],
                [PlanPassenger("a", 9, 2, 1), PlanPassenger("b", 9, 12, 2), PlanPassenger("c", 4, 10, 3)]),
            "idle at 5, request 3->8": (Anchor(5, -1, True), [], [PlanPassenger("a", 3, 8, 0)]),
            "doors open at 5, rider to 7, request 5->6": (
                Anchor(5, 1, True), [PlanPassenger("r", 1, 7, 0), PlanPassenger("n", 5, 6, 1)], []),
        }
        expected_queues = {
            "rider to 7, waiting 3->8 and 9->2": [7, 9, 2, 3, 8],
            "rider to 9, waiting 9->2, 9->12, 4->10": [9, 12, 2, 4, 10],
            "idle at 5, request 3->8": [3, 8],
            "doors open at 5, rider to 7, request 5->6": [6, 7],
        }
        for name, (anchor, riders, waiting) in cases.items():
            with self.subTest(case=name):
                stops = self.cpp_stops(anchor, riders, waiting)
                self.assertIsNotNone(stops)
                self.assertEqual([s["floor"] for s in stops], expected_queues[name])
                self.assert_same_plan(anchor, riders, waiting)

    def test_c1_stopped_car_takes_everyone_at_its_floor_first(self) -> None:
        anchor = Anchor(floor=5, direction=1, stopped=True)
        self.assert_same_plan(anchor, [PlanPassenger("r", 0, 9, 0)], [PlanPassenger("down", 5, 1, 1)])

    def test_random_inputs(self) -> None:
        rng = random.Random("planner-equivalence")
        for case in range(RANDOM_CASES):
            anchor, riders, waiting = random_case(rng)
            with self.subTest(case=case):
                self.assert_same_plan(anchor, riders, waiting)


if __name__ == "__main__":
    unittest.main()
