"""T10 acceptance tests: passenger and retry IDs, boarding sampler, event queue order, effects."""

import unittest

from elevator.domain.config import BoardingSpec
from elevator.domain.messages import ElevatorState
from elevator.errors import SimulationError
from elevator.sim.boarding import BoardingSampler
from elevator.sim.effects import PassengerEvent, RetryNeeded, ScheduleEvent, StateReport
from elevator.sim.events import Event, EventKind, EventQueue
from elevator.sim.passenger import RETRY_BUG_GUARD, Passenger, PassengerState


def passenger(pid: str = "R5", src: int = 0, dst: int = 7) -> Passenger:
    return Passenger(passenger_id=pid, src=src, dst=dst, z=0.0)


class PassengerTest(unittest.TestCase):
    def test_initial_request_uses_the_file_id(self) -> None:
        p = passenger()
        request = p.current_request(3100)
        self.assertEqual((request.request_id, request.time_ms, request.src, request.dst), ("R5", 3100, 0, 7))
        self.assertIs(p.state, PassengerState.WAITING)

    def test_retry_ids_are_numbered_per_passenger_and_never_nested(self) -> None:
        p = passenger()
        first = p.start_retry(10_000)
        second = p.start_retry(20_000)
        self.assertEqual(first.request_id, "R5-retry1")
        self.assertEqual(second.request_id, "R5-retry2")
        self.assertEqual((second.time_ms, second.src, second.dst), (20_000, 0, 7))
        self.assertEqual(p.retries, 2)
        self.assertEqual(p.passenger_id, "R5")

    def test_first_assign_time_is_kept_across_retries(self) -> None:
        p = passenger()
        p.assign("E1", seq=0, boarding_ms=1200, time_ms=3100)
        p.start_retry(8800)
        p.assign("E2", seq=4, boarding_ms=1000, time_ms=8800)
        self.assertEqual(p.first_assign_ms, 3100)
        self.assertEqual((p.elevator_id, p.seq, p.boarding_ms), ("E2", 4, 1000))

    def test_retry_bug_guard_raises(self) -> None:
        p = passenger()
        for _ in range(RETRY_BUG_GUARD):
            p.start_retry(0)
        with self.assertRaisesRegex(SimulationError, "bug"):
            p.start_retry(0)

    def test_to_plan_uses_the_current_request_id_and_seq(self) -> None:
        p = passenger()
        p.start_retry(0)
        p.assign("E1", seq=7, boarding_ms=1, time_ms=0)
        plan = p.to_plan()
        self.assertEqual((plan.pid, plan.src, plan.dst, plan.seq), ("R5-retry1", 0, 7, 7))

    def test_src_equal_dst_rejected(self) -> None:
        with self.assertRaises(ValueError):
            passenger(src=3, dst=3)


class BoardingSamplerTest(unittest.TestCase):
    def test_same_seed_same_draws(self) -> None:
        a, b = BoardingSampler(42), BoardingSampler(42)
        self.assertEqual([a.next_z() for _ in range(20)], [b.next_z() for _ in range(20)])

    def test_other_seed_other_draws(self) -> None:
        a, b = BoardingSampler(42), BoardingSampler(43)
        self.assertNotEqual([a.next_z() for _ in range(5)], [b.next_z() for _ in range(5)])

    def test_boarding_ms_formula(self) -> None:
        spec = BoardingSpec(mean_ms=1200, std_ms=300, min_ms=300)
        self.assertEqual(BoardingSampler.boarding_ms(spec, 0.0), 1200)
        self.assertEqual(BoardingSampler.boarding_ms(spec, 1.0), 1500)
        self.assertEqual(BoardingSampler.boarding_ms(spec, 0.0015), 1200)  # 1200.45 rounds down
        self.assertEqual(BoardingSampler.boarding_ms(spec, 0.0017), 1201)  # 1200.51 rounds up
        self.assertEqual(BoardingSampler.boarding_ms(spec, -10.0), 300)  # clamped to min

    def test_boarding_ms_never_below_min(self) -> None:
        spec = BoardingSpec(mean_ms=1000, std_ms=600, min_ms=300)
        sampler = BoardingSampler(7)
        values = [BoardingSampler.boarding_ms(spec, sampler.next_z()) for _ in range(2000)]
        self.assertGreaterEqual(min(values), 300)
        self.assertIn(300, values)  # the lower bound is actually reached with this std

    def test_std_zero_gives_the_mean(self) -> None:
        spec = BoardingSpec(mean_ms=1200, std_ms=0, min_ms=300)
        sampler = BoardingSampler(1)
        self.assertEqual({BoardingSampler.boarding_ms(spec, sampler.next_z()) for _ in range(50)}, {1200})


class EventQueueTest(unittest.TestCase):
    def test_car_before_retry_before_request_at_equal_time(self) -> None:
        queue = EventQueue()
        queue.push(Event(1000, EventKind.REQUEST, request_index=0))
        queue.push(Event(1000, EventKind.RETRY))
        queue.push(Event(1000, EventKind.CLOSED, car_index=1))
        self.assertEqual([queue.pop().kind for _ in range(3)], [EventKind.CLOSED, EventKind.RETRY, EventKind.REQUEST])

    def test_time_first(self) -> None:
        queue = EventQueue()
        queue.push(Event(2000, EventKind.ARRIVAL))
        queue.push(Event(1000, EventKind.REQUEST))
        self.assertEqual(queue.peek_time(), 1000)
        self.assertEqual(queue.pop().kind, EventKind.REQUEST)

    def test_cars_in_configuration_order(self) -> None:
        queue = EventQueue()
        queue.push(Event(500, EventKind.ARRIVAL, car_index=2))
        queue.push(Event(500, EventKind.CLOSED, car_index=0))
        queue.push(Event(500, EventKind.DOORS_OPENED, car_index=1))
        self.assertEqual([queue.pop().car_index for _ in range(3)], [0, 1, 2])

    def test_requests_in_file_order_then_fifo(self) -> None:
        queue = EventQueue()
        queue.push(Event(500, EventKind.REQUEST, request_index=3))
        queue.push(Event(500, EventKind.REQUEST, request_index=1))
        retry_a, retry_b = passenger("A"), passenger("B")
        queue.push(Event(500, EventKind.RETRY, passenger=retry_a))
        queue.push(Event(500, EventKind.RETRY, passenger=retry_b))
        order = [queue.pop() for _ in range(4)]
        self.assertEqual([e.passenger for e in order[:2]], [retry_a, retry_b])  # FIFO among retries
        self.assertEqual([e.request_index for e in order[2:]], [1, 3])

    def test_same_car_same_time_is_fifo(self) -> None:
        queue = EventQueue()
        queue.push(Event(500, EventKind.DOORS_OPENED, car_index=0, epoch=1))
        queue.push(Event(500, EventKind.CLOSE_START, car_index=0, epoch=2))
        self.assertEqual([queue.pop().epoch for _ in range(2)], [1, 2])

    def test_len_and_empty(self) -> None:
        queue = EventQueue()
        self.assertEqual(len(queue), 0)
        self.assertIsNone(queue.peek_time())
        queue.push(Event(1, EventKind.ARRIVAL))
        self.assertEqual(len(queue), 1)
        queue.pop()
        with self.assertRaises(IndexError):
            queue.pop()


class EffectsTest(unittest.TestCase):
    def test_effects_are_immutable_values(self) -> None:
        p = passenger()
        state = ElevatorState("E1", 5100, 0, (0, 7), persons=1, load_kg=75.0)
        effects = [
            ScheduleEvent(EventKind.ARRIVAL, 1000, 3),
            StateReport(state),
            PassengerEvent("PICKUP", p, 5100, 0),
            RetryNeeded(p, 8800),
        ]
        self.assertEqual(effects[0], ScheduleEvent(EventKind.ARRIVAL, 1000, 3))
        self.assertEqual(effects[1].state.queue, (0, 7))
        with self.assertRaises(AttributeError):
            effects[0].time_ms = 2  # type: ignore[misc]


if __name__ == "__main__":
    unittest.main()
