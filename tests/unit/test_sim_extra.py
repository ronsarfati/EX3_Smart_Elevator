"""Independent tester checks of the simulator (T10-T12) against design 2.9-2.15, annex B, D8, D9, D15,
D17, D20, D21, D23, C5, C6. Every expected time below was recomputed by hand (see each docstring).

Motion values used (design 2.2, to_ms = floor(x*1000 + 0.5)):
- E1 (v = 0.8, a = 0.3, v²/a = 2.133): T(1) = 2*sqrt(1/0.3) = 3651, brake(1) = 1826; T(3) = 3.75 + 2.6667
  = 6417 (brake 3750); T(4) = 5 + 2.6667 = 7667; T(5) = 6.25 + 2.6667 = 8917; T(7) = 11417; T(12) = 17667.
- E2 (v = 1.2, a = 0.4): T(10) = 11333, T(12) = 13000.
- tiny cars A/B (v = 1, a = 0.5, v²/a = 2): T(5) = 5 + 2 = 7000, brake(5) = 5000; doors 1 s, boarding 1 s.
"""

from __future__ import annotations

import unittest

from elevator.core.allocators import Allocator, Decision, make_allocator
from elevator.domain.config import BuildingConfig
from elevator.domain.messages import ElevatorState, Request
from elevator.errors import UnknownElevatorError
from elevator.sim.boarding import BoardingSampler
from elevator.sim.engine import SimulationEngine
from tests.sim_fixtures import SpyAllocator, config_from, example_config, load_raw, tiny_config, without_std
from tests import EXAMPLE_CONFIG


def req(rid: str, t_ms: int, src: int, dst: int) -> Request:
    return Request(request_id=rid, time_ms=t_ms, src=src, dst=dst)


def run(config: BuildingConfig, requests: list[Request], method: str = "cost"):
    spy = SpyAllocator(make_allocator(method))
    engine = SimulationEngine(config, spy)
    engine.load_requests(requests)
    result = engine.run_to_completion()
    return engine, result, spy


def row_tuples(rows) -> list[tuple]:
    return [(r.request_id, r.time_ms, r.elevator_id, r.event, r.floor) for r in rows]


def states_of(spy: SpyAllocator, elevator_id: str) -> list[tuple]:
    return [(s.time_ms, s.floor, s.queue, s.persons, s.load_kg) for s in spy.states if s.elevator_id == elevator_id]


class GoldenRecomputedTest(unittest.TestCase):
    """Covers design 2.15, D30, annex B, D22 (all three methods), std = 0."""

    REQUESTS = [req("R1", 3100, 0, 7), req("R2", 9850, 0, 12)]

    def test_cost_method_rows(self) -> None:
        """R1 on E1: 3100 + open 2000 = 5100; + board 1200 + close 2500 + T(7) 11417 + open 2000 = 22217.
        R2 on E2 (at 10): 9850 + T(10) 11333 + open 1800 = 22983; + 1000 + 2200 + T(12) 13000 + 1800 = 40983."""
        _, result, _ = run(example_config(std_zero=True), self.REQUESTS, "cost")
        self.assertEqual(row_tuples(result.rows), [
            ("R1", 3100, "E1", "ASSIGN", 0), ("R1", 5100, "E1", "PICKUP", 0),
            ("R2", 9850, "E2", "ASSIGN", 0), ("R1", 22217, "E1", "DROPOFF", 7),
            ("R2", 22983, "E2", "PICKUP", 0), ("R2", 40983, "E2", "DROPOFF", 12),
        ])
        m = result.metrics
        self.assertAlmostEqual(m.mean_total_s, (19117 + 31133) / 2 / 1000)
        self.assertAlmostEqual(m.mean_wait_s, (2000 + 13133) / 2 / 1000)
        self.assertEqual(m.stops, 4)
        self.assertEqual(m.retries, 0)

    def test_round_robin_gives_the_same_rows(self) -> None:
        """D22: R1 -> E1 (only car serving 7); R2: last = E1, next allowed car = E2."""
        _, result, _ = run(example_config(std_zero=True), self.REQUESTS, "round_robin")
        self.assertEqual([r.elevator_id for r in result.rows if r.event == "ASSIGN"], ["E1", "E2"])
        self.assertEqual(result.rows[-1].time_ms, 40983)

    def test_nearest_method_sends_r2_to_e1(self) -> None:
        """At 9850 E1 left 0 at 8800 (e = 1050 <= brake(1) = 1826): p = 1, distance 1 < E2's 10 -> E1.
        E1 queue [7, 0, 12]: drop R1 22217; +1200 +2500 + T(7) 11417 + 2000 = 39334 (PICKUP R2);
        +1200 +2500 + T(12) 17667 + 2000 = 62701 (DROPOFF R2). R2 total 52851 = E1 cost of 2.15."""
        _, result, spy = run(example_config(std_zero=True), self.REQUESTS, "nearest")
        self.assertEqual(row_tuples(result.rows), [
            ("R1", 3100, "E1", "ASSIGN", 0), ("R1", 5100, "E1", "PICKUP", 0),
            ("R2", 9850, "E1", "ASSIGN", 0), ("R1", 22217, "E1", "DROPOFF", 7),
            ("R2", 39334, "E1", "PICKUP", 0), ("R2", 62701, "E1", "DROPOFF", 12),
        ])
        stats = spy.stats()
        self.assertEqual(stats["queue_mismatches"], 0)
        self.assertEqual(stats["persons_mismatches"], 0)


class FullCarRetryTest(unittest.TestCase):
    """Covers D8, D17, 2.11, R54, R4 on tiny_capacity (capacity 1), std = 0. Three passengers 0 -> 5 at t = 0.
    R1 -> A. R2: A's plan would hold 2 -> only B fits (D17). R3: both over capacity (overflow):
    A: open 1000, 2 boardings, dep 4000, + 7000 + 1000 = 12000 -> cost 12000 + 1000 = 13000;
    B: moving 5 -> 0: open 8000, dep 11000, 19000 -> cost 19000 + 1000 = 20000 -> A.
    A opens 1000: R1 boards, R3 refused; close 2000-3000 -> R3-retry1 at 3000 -> A (B still over capacity);
    A: 10000 arrive 5, open 11000 drop R1; dep 13000 -> 20000, open 21000 pick R3; dep 23000 -> open 31000.
    B: open 8000 pick R2, dep 10000, open 18000 drop R2."""

    def setUp(self) -> None:
        reqs = [req("R1", 0, 0, 5), req("R2", 0, 0, 5), req("R3", 0, 0, 5)]
        self.engine, self.result, self.spy = run(tiny_config(std_zero=True), reqs, "cost")

    def test_rows(self) -> None:
        self.assertEqual(row_tuples(self.result.rows), [
            ("R1", 0, "A", "ASSIGN", 0), ("R2", 0, "B", "ASSIGN", 0), ("R3", 0, "A", "ASSIGN", 0),
            ("R1", 1000, "A", "PICKUP", 0), ("R3-retry1", 3000, "A", "ASSIGN", 0),
            ("R2", 8000, "B", "PICKUP", 0), ("R1", 11000, "A", "DROPOFF", 5),
            ("R2", 18000, "B", "DROPOFF", 5), ("R3-retry1", 21000, "A", "PICKUP", 0),
            ("R3-retry1", 31000, "A", "DROPOFF", 5),
        ])

    def test_abandoned_id_keeps_a_single_assign_row(self) -> None:
        """D8: the abandoned ID R3 keeps only its ASSIGN row."""
        r3 = [r.event for r in self.result.rows if r.request_id == "R3"]
        self.assertEqual(r3, ["ASSIGN"])

    def test_metrics_count_from_first_assign(self) -> None:
        """Totals 11000, 18000, 31000 (R3 from its first ASSIGN at 0, not 3000); waits 1000, 8000, 21000."""
        m = self.result.metrics
        self.assertEqual(m.passengers, 3)
        self.assertAlmostEqual(m.mean_total_s, 20.0)
        self.assertAlmostEqual(m.mean_wait_s, 10.0)
        self.assertAlmostEqual(m.mean_ride_s, 10.0)
        self.assertAlmostEqual(m.p95_total_s, 31.0)
        self.assertAlmostEqual(m.max_total_s, 31.0)
        self.assertEqual(m.stops, 6)
        self.assertEqual(m.retries, 1)

    def test_passenger_record(self) -> None:
        r3 = next(p for p in self.engine.passengers if p.passenger_id == "R3")
        self.assertEqual((r3.request_id, r3.retries, r3.first_assign_ms, r3.elevator_id), ("R3-retry1", 1, 0, "A"))

    def test_retry_is_chosen_after_the_departure_state_message(self) -> None:
        """D8 / 2.10: the allocator learns the departure (3000) before the retry is chosen."""
        calls = self.spy.calls
        self.assertLess(calls.index("state:A", calls.index("choose:R3") + 1), calls.index("choose:R3-retry1"))
        dep = [s for s in self.spy.states if s.elevator_id == "A" and s.time_ms == 3000]
        self.assertEqual([(s.floor, s.queue, s.persons) for s in dep], [(0, (5,), 1)])

    def test_no_mismatch(self) -> None:
        self.assertEqual(self.spy.stats()["queue_mismatches"], 0)
        self.assertEqual(self.spy.stats()["persons_mismatches"], 0)


class DoorsTest(unittest.TestCase):
    """Covers D21, C6, annex B, D15 (state messages), std = 0, example E1 (open 2000, close 2500, board 1200)."""

    def test_reopen_during_closing_gives_a_second_doors_open_message(self) -> None:
        """R1 0->3 at 0: open 2000 (PICKUP), exchange to 3200, closing 3200-5700. R2 0->7 at 4000 (closing):
        reopen, open at 6000 (PICKUP), exchange to 7200, close 9700, depart; T(3) -> 16117 + 2000 = 18117 drop R1;
        +1200 +2500 = 21817 depart, T(4) 7667 -> 29484 + 2000 = 31484 drop R2; +1200 +2500 = 35184 idle."""
        _, result, spy = run(example_config(std_zero=True), [req("R1", 0, 0, 3), req("R2", 4000, 0, 7)])
        self.assertEqual(row_tuples(result.rows), [
            ("R1", 0, "E1", "ASSIGN", 0), ("R1", 2000, "E1", "PICKUP", 0),
            ("R2", 4000, "E1", "ASSIGN", 0), ("R2", 6000, "E1", "PICKUP", 0),
            ("R1", 18117, "E1", "DROPOFF", 3), ("R2", 31484, "E1", "DROPOFF", 7),
        ])
        self.assertEqual(states_of(spy, "E1"), [
            (2000, 0, (0, 3), 1, 75.0),
            (6000, 0, (0, 3, 7), 2, 150.0),  # C6: second "doors fully open" for the same stop
            (9700, 0, (3, 7), 2, 150.0),
            (18117, 3, (3, 7), 1, 75.0),
            (21817, 3, (7,), 1, 75.0),
            (31484, 7, (7,), 0, 0.0),
            (35184, 7, (), 0, 0.0),
        ])
        self.assertEqual(spy.stats()["queue_mismatches"], 0)
        self.assertEqual(spy.stats()["persons_mismatches"], 0)

    def test_board_now_while_doors_open(self) -> None:
        """R2 0->7 at 2500 while doors are open (exchange until 3200): PICKUP 2500 (wait 0), exchange 4400,
        close 6900; T(3) -> 13317 + 2000 = 15317 drop R1; + 3700 = 19017, T(4) -> 26684 + 2000 = 28684."""
        _, result, spy = run(example_config(std_zero=True), [req("R1", 0, 0, 3), req("R2", 2500, 0, 7)])
        self.assertEqual(row_tuples(result.rows), [
            ("R1", 0, "E1", "ASSIGN", 0), ("R1", 2000, "E1", "PICKUP", 0),
            ("R2", 2500, "E1", "ASSIGN", 0), ("R2", 2500, "E1", "PICKUP", 0),
            ("R1", 15317, "E1", "DROPOFF", 3), ("R2", 28684, "E1", "DROPOFF", 7),
        ])
        self.assertIn((6900, 0, (3, 7), 2, 150.0), states_of(spy, "E1"))
        self.assertEqual(spy.stats()["queue_mismatches"], 0)

    def test_request_at_the_same_time_as_doors_open_with_zero_opening_time(self) -> None:
        """door_open_s = 0: R1 0->3 and R2 0->7 both at t = 0. DOORS_OPENED at 0 is a car event, so it comes
        before R2 (D23): R1 boards at 0, then R2 joins open doors (PICKUP 0). Exchange 2400, close 4900;
        T(3) -> 11317 drop R1 (open 0); + 1200 + 2500 = 15017, T(4) -> 22684 drop R2."""
        raw = without_std(load_raw(EXAMPLE_CONFIG))
        raw["building"]["elevators"][0]["door_open_s"] = 0
        _, result, spy = run(config_from(raw), [req("R1", 0, 0, 3), req("R2", 0, 0, 7)])
        self.assertEqual(row_tuples(result.rows), [
            ("R1", 0, "E1", "ASSIGN", 0), ("R1", 0, "E1", "PICKUP", 0),
            ("R2", 0, "E1", "ASSIGN", 0), ("R2", 0, "E1", "PICKUP", 0),
            ("R1", 11317, "E1", "DROPOFF", 3), ("R2", 22684, "E1", "DROPOFF", 7),
        ])
        self.assertEqual(spy.stats()["queue_mismatches"], 0)
        self.assertEqual(spy.stats()["persons_mismatches"], 0)


class HoldDoorTest(unittest.TestCase):
    """Covers D9 (hold 5 s, only while OPEN), R52 (model corrected by state messages), C5."""

    def test_hold_then_late_boarder(self) -> None:
        """R1 0->3 at 0: open 2000, exchange to 3200. hold at 2500 -> 8200. R2 0->7 at 5000: doors still open
        in the simulator (board now, PICKUP 5000, exchange 9400) while the model expects a reopen; close 11900,
        departure message (11900, 0, [3, 7], 2) resynchronizes the model (C5): no mismatch.
        T(3): 18317 + 2000 = 20317 drop R1; + 3700 = 24017, T(4) -> 31684 + 2000 = 33684 drop R2."""
        spy = SpyAllocator(make_allocator("cost"))
        engine = SimulationEngine(example_config(std_zero=True), spy)
        engine.load_requests([req("R1", 0, 0, 3), req("R2", 5000, 0, 7)])
        self.assertIn("not open", engine.hold_door("E1"))  # IDLE at t = 0 before any event: refused
        engine.run_until(2500)
        self.assertIn("5 s longer", engine.hold_door("E1"))
        self.assertIn("not open", engine.hold_door("E2"))
        result = engine.run_to_completion()
        self.assertEqual(row_tuples(result.rows), [
            ("R1", 0, "E1", "ASSIGN", 0), ("R1", 2000, "E1", "PICKUP", 0),
            ("R2", 5000, "E1", "ASSIGN", 0), ("R2", 5000, "E1", "PICKUP", 0),
            ("R1", 20317, "E1", "DROPOFF", 3), ("R2", 33684, "E1", "DROPOFF", 7),
        ])
        self.assertIn((11900, 0, (3, 7), 2, 150.0), states_of(spy, "E1"))
        self.assertEqual(result.allocator_stats["queue_mismatches"], 0)
        self.assertEqual(result.allocator_stats["persons_mismatches"], 0)

    def test_unknown_elevator(self) -> None:
        engine = SimulationEngine(example_config(std_zero=True), make_allocator("cost"))
        with self.assertRaises(UnknownElevatorError):
            engine.hold_door("E9")


class RetargetFartherTest(unittest.TestCase):
    """Covers annex A / 2.3 / 2.9 MOVING retarget, to a *farther* floor before braking.
    R1 3->0 at 0: E1 departs 0 -> 3 (queue [3, 0]). R2 5->6 at 1000: e = 1000 <= brake(1) = 1826, p = 1, d = +1;
    pass 1 takes the up-traveller R2 {5, 6}, pass 2 R1 {3, 0}: queue [5, 6, 3, 0] -> target 5, arrival T(5) 8917,
    open 10917 (PICKUP R2); dep 14617, T(1) 3651 -> 18268 + 2000 = 20268 drop R2; dep 23968, T(3) -> 30385
    + 2000 = 32385 pick R1; dep 36085, T(3) -> 42502 + 2000 = 44502 drop R1; idle at 48202."""

    def test_rows_and_states(self) -> None:
        _, result, spy = run(example_config(std_zero=True), [req("R1", 0, 3, 0), req("R2", 1000, 5, 6)])
        self.assertEqual(row_tuples(result.rows), [
            ("R1", 0, "E1", "ASSIGN", 3), ("R2", 1000, "E1", "ASSIGN", 5),
            ("R2", 10917, "E1", "PICKUP", 5), ("R2", 20268, "E1", "DROPOFF", 6),
            ("R1", 32385, "E1", "PICKUP", 3), ("R1", 44502, "E1", "DROPOFF", 0),
        ])
        self.assertEqual([(t, f, q) for t, f, q, _, _ in states_of(spy, "E1")], [
            (0, 0, (3, 0)), (10917, 5, (5, 6, 3, 0)), (14617, 5, (6, 3, 0)), (20268, 6, (6, 3, 0)),
            (23968, 6, (3, 0)), (32385, 3, (3, 0)), (36085, 3, (0,)), (44502, 0, (0,)), (48202, 0, ()),
        ])
        self.assertEqual(spy.stats()["queue_mismatches"], 0)

    def test_after_braking_the_target_stays(self) -> None:
        """Same, R2 at 4000 > brake(3) = 3750: forced stop at 3 (C2); R1 boards at 3 first (C1):
        arrival 6417, open 8417 pick R1."""
        _, result, _ = run(example_config(std_zero=True), [req("R1", 0, 3, 0), req("R2", 4000, 5, 6)])
        self.assertEqual(row_tuples(result.rows)[2], ("R1", 8417, "E1", "PICKUP", 3))


class AlwaysAAllocator(Allocator):
    """Test double: always answers car A (forces refusals on a capacity-1 car)."""

    name = "always_a"

    def configure(self, config: BuildingConfig) -> None:
        pass

    def on_state(self, state: ElevatorState) -> None:
        pass

    def choose(self, request: Request) -> Decision:
        return Decision(request.request_id, "A", False, ())

    def commit(self, request: Request, elevator_id: str) -> None:
        pass

    def stats(self) -> dict:
        return {}


class RetryLimitTest(unittest.TestCase):
    """Covers 2.11 and the D8 refinement (no abort after 50 refusals, refusals reported) through the engine.
    N passengers 0->5 at t = 0 all sent to A (capacity 1): passenger k (0-based) is refused k times (each retry
    keeps the relative order)."""

    def _run(self, n: int):
        engine = SimulationEngine(tiny_config(std_zero=True), AlwaysAAllocator())
        engine.load_requests([req(f"P{i}", 0, 0, 5) for i in range(n)])
        return engine, engine.run_to_completion

    def test_more_than_fifty_retries_complete_and_are_reported(self) -> None:
        n = 52  # the last passenger is refused 51 times, beyond the old limit of 50
        engine, go = self._run(n)
        result = go()
        last = engine.passengers[-1]
        self.assertEqual((last.retries, last.request_id), (n - 1, f"P{n - 1}-retry{n - 1}"))
        m = result.metrics
        self.assertEqual(m.passengers, n)
        self.assertEqual(m.max_retries_per_passenger, n - 1)
        self.assertEqual(m.passengers_with_retries, n - 1)  # only P0 boards at once
        self.assertEqual(m.retries, sum(range(n)))


class SnapshotTest(unittest.TestCase):
    """Covers D9 panel / CarView (annex A float profile), EngineSnapshot."""

    def test_trapezoidal_profile(self) -> None:
        """R1 7->0 at 0: E1 departs 0 -> 7 at 0. v = 0.8, a = 0.3, ramp 2.6667 s, total 11.4167 s.
        e = 1: x = 0.15, v = 0.3; e = 5: x = 1.06667 + 0.8*2.33333 = 2.93333, v = 0.8;
        e = 10: remaining 1.41667, x = 7 - 0.15*2.00694 = 6.69896, v = 0.425."""
        engine = SimulationEngine(example_config(std_zero=True), make_allocator("cost"))
        engine.load_requests([req("R1", 0, 7, 0)])
        for t, x, v in ((1000, 0.15, 0.3), (5000, 2.93333, 0.8), (10000, 6.69896, 0.425)):
            engine.run_until(t)
            snap = engine.snapshot()
            e1 = snap.cars[0]
            self.assertEqual(snap.now_ms, t)
            self.assertAlmostEqual(e1.position, x, places=4)
            self.assertAlmostEqual(e1.speed, v, places=4)
            self.assertEqual((e1.phase, e1.doors, e1.direction, e1.floor, e1.queue), ("MOVING", "closed", 1, 0, (7, 0)))
        engine.run_until(11417)  # arrival event included
        e1 = engine.snapshot().cars[0]
        self.assertEqual((e1.position, e1.speed, e1.phase, e1.doors, e1.floor), (7.0, 0.0, "OPENING", "opening", 7))
        snap = engine.snapshot()
        self.assertEqual([p.passenger_id for p in snap.waiting], ["R1"])
        self.assertEqual(snap.delivered, 0)
        self.assertEqual(snap.last_decision.elevator_id, "E1")
        e2 = snap.cars[1]
        self.assertEqual((e2.position, e2.speed, e2.direction, e2.queue, e2.phase, e2.capacity), (10.0, 0.0, 0, (), "IDLE", 20))

    def test_triangular_profile_midpoint(self) -> None:
        """R1 1->0: E1 moves one floor, T = 3.6515 s; at 1.826 s x = 1 - 0.15*1.825484² = 0.50014, v = 0.54765."""
        engine = SimulationEngine(example_config(std_zero=True), make_allocator("cost"))
        engine.load_requests([req("R1", 0, 1, 0)])
        engine.run_until(1826)
        e1 = engine.snapshot().cars[0]
        self.assertAlmostEqual(e1.position, 0.50014, places=4)
        self.assertAlmostEqual(e1.speed, 0.54765, places=4)

    def test_load_and_riders_in_view(self) -> None:
        engine = SimulationEngine(example_config(std_zero=True), make_allocator("cost"))
        engine.load_requests([req("R1", 0, 0, 3), req("R2", 2500, 0, 7)])
        engine.run_until(2600)
        e1 = engine.snapshot().cars[0]
        self.assertEqual((e1.persons, e1.load_kg, e1.phase, e1.doors), (2, 150.0, "OPEN", "open"))
        self.assertEqual([p.passenger_id for p in e1.riders], ["R1", "R2"])
        self.assertEqual(e1.queue, (0, 3, 7))  # annex B: current floor first while doors are open
        engine.run_to_completion()
        self.assertEqual(engine.snapshot().delivered, 2)


class BoardingDrawsTest(unittest.TestCase):
    """Covers D20 / 2.12: same draws for every method, boarding_ms of the car taken."""

    def test_same_z_for_every_method_and_formula(self) -> None:
        config = example_config()
        requests = [req(f"R{i + 1}", 1000 * i, 0, 12 if i % 2 else 7) for i in range(10)]
        expected = BoardingSampler(config.seed)
        zs = [expected.next_z() for _ in requests]
        for method in ("cost", "round_robin", "nearest"):
            engine, _, _ = run(config, requests, method)
            self.assertEqual([p.z for p in engine.passengers], zs, method)
            for p in engine.passengers:
                spec = config.elevator(p.elevator_id)
                self.assertEqual(p.boarding_ms, BoardingSampler.boarding_ms(spec.boarding, p.z))
                self.assertGreaterEqual(p.boarding_ms, spec.boarding.min_ms)

    def test_seed_override_changes_the_draws(self) -> None:
        config = example_config()
        requests = [req("R1", 0, 0, 7)]
        a, _, _ = run(config.with_seed(1), requests)
        b, _, _ = run(config.with_seed(2), requests)
        self.assertNotEqual(a.passengers[0].z, b.passengers[0].z)


if __name__ == "__main__":
    unittest.main()
