"""T11 acceptance tests: the simulator car (design 2.9, annex B, D9, D15, D21).

Every scenario uses the example's E1 (door open 2.0 s, close 2.5 s, 0.8 floors/s, 0.3 floors/s²) with
fixed boarding times, so every time can be checked by hand:
travel_ms[3] = 6417 (brake 3750), travel_ms[7] = 11417 (brake 8750).
"""

from __future__ import annotations

import unittest

from elevator.core.motion import MotionTable
from elevator.domain.config import ElevatorSpec
from elevator.domain.messages import ElevatorState
from elevator.sim.car import HOLD_DOOR_MS, SimCar, SimPhase
from elevator.sim.effects import Effect, PassengerEvent, RetryNeeded, ScheduleEvent, StateReport
from elevator.sim.events import Event
from elevator.sim.passenger import Passenger, PassengerState
from tests.unit.core_fixtures import config_with, example_config

BOARD_MS = 1200  # E1's mean boarding time, used as every passenger's boarding time (std = 0)


class CarHarness:
    """Drives one ``SimCar`` alone: keeps its single pending event and records every effect."""

    def __init__(self, spec: ElevatorSpec) -> None:
        self.car = SimCar(spec, MotionTable(spec.speed_milli, spec.accel_milli, spec.floors.span()), 0)
        self.pending: ScheduleEvent | None = None
        self.rows: list[tuple[str, str, int, int]] = []  # (event, request_id, time_ms, floor)
        self.states: list[ElevatorState] = []
        self.retries: list[tuple[str, int]] = []
        self.seq = 0

    def assign(self, pid: str, now: int, src: int, dst: int, boarding_ms: int = BOARD_MS) -> Passenger:
        passenger = Passenger(passenger_id=pid, src=src, dst=dst, z=0.0)
        passenger.assign(self.car.spec.id, self.seq, boarding_ms, now)
        self.seq += 1
        self._apply(self.car.assign(passenger, now))
        return passenger

    def step(self) -> None:
        """Handle the pending event."""
        assert self.pending is not None, "no pending event"
        event = Event(self.pending.time_ms, self.pending.kind, car_index=0, epoch=self.pending.epoch)
        self.pending = None
        self._apply(self.car.handle(event))

    def run_until(self, time_ms: int) -> None:
        """Handle every pending event up to ``time_ms`` included."""
        while self.pending is not None and self.pending.time_ms <= time_ms:
            self.step()

    def run_all(self) -> None:
        while self.pending is not None:
            self.step()

    def _apply(self, effects: list[Effect]) -> None:
        for effect in effects:
            if isinstance(effect, ScheduleEvent):
                self.pending = effect  # a new schedule replaces (cancels) the previous one
            elif isinstance(effect, StateReport):
                self.states.append(effect.state)
            elif isinstance(effect, PassengerEvent):
                self.rows.append((effect.event, effect.passenger.request_id, effect.time_ms, effect.floor))
            elif isinstance(effect, RetryNeeded):
                self.retries.append((effect.passenger.request_id, effect.time_ms))


def e1() -> ElevatorSpec:
    return example_config().elevators[0]


def state_tuple(state: ElevatorState) -> tuple:
    return (state.time_ms, state.floor, state.queue, state.persons, state.load_kg)


class GoldenStopTimesTest(unittest.TestCase):
    def test_r1_pickup_and_dropoff_times_and_state_messages(self) -> None:
        h = CarHarness(e1())
        h.assign("R1", 3100, 0, 7)
        self.assertIs(h.car.phase, SimPhase.OPENING)  # idle car assigned to its own floor opens at once
        h.run_all()
        self.assertEqual(h.rows, [("PICKUP", "R1", 5100, 0), ("DROPOFF", "R1", 22217, 7)])
        # Annex B: doors open at 0, departure, doors open at 7, closed with nothing to do.
        self.assertEqual(
            [state_tuple(s) for s in h.states],
            [
                (5100, 0, (0, 7), 1, 75.0),
                (8800, 0, (7,), 1, 75.0),  # 5100 + 1200 boarding + 2500 closing
                (22217, 7, (7,), 0, 0.0),  # 8800 + 11417 travel + 2000 opening
                (25917, 7, (), 0, 0.0),  # 22217 + 1200 exit + 2500 closing
            ],
        )
        self.assertIs(h.car.phase, SimPhase.IDLE)
        self.assertIsNone(h.pending)

    def test_idle_car_elsewhere_departs_at_once_with_a_departure_message(self) -> None:
        h = CarHarness(e1())
        h.assign("R1", 1000, 3, 5)
        self.assertIs(h.car.phase, SimPhase.MOVING)
        self.assertEqual(state_tuple(h.states[0]), (1000, 0, (3, 5), 0, 0.0))
        self.assertEqual(h.pending.time_ms, 1000 + 6417)  # ARRIVAL at floor 3


class DoorsTest(unittest.TestCase):
    def test_board_now_while_doors_are_open(self) -> None:
        h = CarHarness(e1())
        h.assign("R1", 3100, 0, 7)
        h.run_until(5100)  # doors open, exchange until 6300
        old_epoch = h.car.epoch
        late = h.assign("R2", 5500, 0, 5)
        self.assertIn(("PICKUP", "R2", 5500, 0), h.rows)  # PICKUP = request time, wait 0 (D21)
        self.assertIs(late.state, PassengerState.RIDING)
        self.assertEqual(h.car.exchange_end_ms, 6300 + BOARD_MS)
        self.assertEqual(h.pending.time_ms, 7500)  # CLOSE_START moved
        self.assertGreater(h.car.epoch, old_epoch)
        self.assertEqual(len(h.states), 1)  # no extra state message for a late boarder (annex B)

    def test_reopen_while_closing(self) -> None:
        h = CarHarness(e1())
        h.assign("R1", 3100, 0, 7)
        h.run_until(6300)  # CLOSE_START handled: closing until 8800
        self.assertIs(h.car.phase, SimPhase.CLOSING)
        h.assign("R2", 7000, 0, 5)
        self.assertIs(h.car.phase, SimPhase.OPENING)
        self.assertEqual(h.pending.time_ms, 7000 + 2000)  # full door_open_ms again
        h.run_until(9000)
        self.assertIn(("PICKUP", "R2", 9000, 0), h.rows)
        # [C6]: a reopen sends a second "doors fully open" message for the same stop.
        self.assertEqual([state_tuple(s) for s in h.states], [(5100, 0, (0, 7), 1, 75.0), (9000, 0, (0, 5, 7), 2, 150.0)])

    def test_hold_door_adds_five_seconds_only_while_open(self) -> None:
        h = CarHarness(e1())
        self.assertEqual(h.car.hold_door(0), [])  # idle: refused, nothing changes
        h.assign("R1", 3100, 0, 7)
        self.assertEqual(h.car.hold_door(4000), [])  # opening: refused
        h.run_until(5100)
        h._apply(h.car.hold_door(5500))
        self.assertEqual(h.pending.time_ms, 6300 + HOLD_DOOR_MS)
        h.run_all()
        self.assertEqual(h.states[1].time_ms, 6300 + HOLD_DOOR_MS + 2500)  # departure 5 s later

    def test_stale_epoch_is_ignored(self) -> None:
        h = CarHarness(e1())
        h.assign("R1", 3100, 0, 7)
        h.run_until(5100)
        stale = h.pending
        h.assign("R2", 5500, 0, 5)  # reschedules CLOSE_START
        self.assertEqual(h.car.handle(Event(stale.time_ms, stale.kind, 0, stale.epoch)), [])
        self.assertIs(h.car.phase, SimPhase.OPEN)


class FullCarTest(unittest.TestCase):
    def setUp(self) -> None:
        spec = config_with([{"max_persons": 1}]).elevators[0]
        self.assertEqual(spec.capacity, 1)
        self.h = CarHarness(spec)

    def test_refused_passengers_retry_at_departure_and_no_reopen(self) -> None:
        h = self.h
        h.assign("R1", 3100, 0, 7)
        h.assign("R2", 4000, 0, 6)  # doors opening: planned to board at 0
        h.run_until(5100)
        self.assertEqual(h.rows, [("PICKUP", "R1", 5100, 0)])  # R2 refused: car full
        self.assertEqual(h.states[0].queue, (0, 7))  # the refused passenger is no longer planned
        h.assign("R3", 5500, 0, 4)  # open but full: refused
        h.run_until(6300)
        self.assertIs(h.car.phase, SimPhase.CLOSING)
        h.assign("R4", 7000, 0, 3)  # closing and full: no reopen (D21)
        self.assertIs(h.car.phase, SimPhase.CLOSING)
        self.assertEqual(h.retries, [])  # nothing before the doors are closed
        h.run_until(8800)
        self.assertEqual(h.retries, [("R2", 8800), ("R3", 8800), ("R4", 8800)])
        self.assertEqual(state_tuple(h.states[-1]), (8800, 0, (7,), 1, 75.0))  # then the departure
        self.assertEqual(h.car.refused, ())
        self.assertLessEqual(h.car.persons(), 1)


class RetargetTest(unittest.TestCase):
    def _moving_car(self) -> CarHarness:
        h = CarHarness(e1())
        h.assign("R1", 3100, 0, 7)
        h.run_until(8800)  # departed from 0 at 8800 toward 7, arrival 20217
        self.assertIs(h.car.phase, SimPhase.MOVING)
        return h

    def test_retarget_to_a_nearer_floor_before_braking(self) -> None:
        h = self._moving_car()
        h.assign("R2", 8800 + 3000, 3, 5)  # 3000 <= brake_ms[3] = 3750
        self.assertEqual(h.car.target, 3)
        self.assertEqual(h.pending.time_ms, 8800 + 6417)
        h.run_all()
        self.assertEqual([r[:2] for r in h.rows], [("PICKUP", "R1"), ("PICKUP", "R2"), ("DROPOFF", "R2"), ("DROPOFF", "R1")])

    def test_no_retarget_once_braking_point_is_passed(self) -> None:
        h = self._moving_car()
        h.assign("R2", 8800 + 4000, 3, 5)  # 4000 > brake_ms[3]: floor 3 is behind
        self.assertEqual(h.car.target, 7)
        self.assertEqual(h.pending.time_ms, 20217)

    def test_forced_stop_after_braking_for_the_target(self) -> None:
        h = self._moving_car()
        h.assign("R2", 8800 + 9000, 6, 2)  # 9000 > brake_ms[7] = 8750: the car must stop at 7 first
        self.assertEqual(h.car.target, 7)
        self.assertEqual(h.car.queue()[0], 7)


class ViewTest(unittest.TestCase):
    def test_view_of_idle_and_moving_car(self) -> None:
        h = CarHarness(e1())
        idle = h.car.view(0)
        self.assertEqual((idle.position, idle.speed, idle.doors, idle.persons, idle.capacity), (0.0, 0.0, "closed", 0, 13))
        h.assign("R1", 0, 0, 7)
        h.run_until(5700)  # departure at 2000 + 1200 + 2500 = 5700
        moving = h.car.view(5700 + 5000)
        self.assertGreater(moving.position, 0.0)
        self.assertLess(moving.position, 7.0)
        self.assertEqual(moving.direction, 1)
        self.assertAlmostEqual(moving.speed, 0.8)
        self.assertEqual(h.car.view(5700 + 11417).position, 7.0)
        self.assertEqual(moving.load_kg, 75.0)


if __name__ == "__main__":
    unittest.main()
