import random
from functools import cache

from django.test import SimpleTestCase

from routing.services.optimizer import (
    Candidate,
    InfeasibleRouteError,
    greedy_min_cost_plan,
    plan_fuel_stops,
)


def brute_force_cost(stations, total, rng, mpg, start_fuel, penalty=0.0):
    """Exhaustive DP over integer fuel levels (reference answer)."""
    st = sorted(stations, key=lambda c: (c.mile, c.price))
    miles = [s.mile for s in st] + [total]

    @cache
    def best(i, fuel):
        if i == len(st):
            return 0.0
        cost = float("inf")
        gap = miles[i + 1] - miles[i]
        for buy in range(rng - fuel + 1):
            if fuel + buy >= gap:
                extra = buy / mpg * st[i].price + (penalty if buy else 0)
                cost = min(cost, extra + best(i + 1, fuel + buy - gap))
        return cost

    if st[0].mile > start_fuel:
        return float("inf")
    return best(0, start_fuel - st[0].mile)


class OptimizerTests(SimpleTestCase):
    # simple cases run against the API's solver (DP); the greedy is checked below
    def test_short_trip_with_full_tank_needs_no_stop(self):
        plan = plan_fuel_stops([Candidate(100, 3.0, 0)], 400, 500, 10, start_fuel_miles=500)
        self.assertEqual(plan.purchases, [])
        self.assertEqual(plan.total_cost, 0)

    def test_buys_only_enough_to_reach_cheaper_station(self):
        stations = [Candidate(0, 4.0, 0), Candidate(200, 3.0, 1), Candidate(600, 3.5, 2)]
        plan = plan_fuel_stops(stations, 900, 500, 10, start_fuel_miles=0)
        bought = {p.candidate.ref: round(p.miles_of_fuel, 6) for p in plan.purchases}
        # 200 mi at $4, fill 500 at $3, then 200 more at $3.5 to finish
        self.assertEqual(bought, {0: 200, 1: 500, 2: 200})
        self.assertAlmostEqual(plan.total_cost, 20 * 4.0 + 50 * 3.0 + 20 * 3.5)
        self.assertAlmostEqual(plan.total_gallons, 90)

    def test_trip_cost_covers_every_mile_when_starting_empty(self):
        stations = [Candidate(5, 3.2, 0), Candidate(450, 3.1, 1), Candidate(900, 3.3, 2)]
        plan = plan_fuel_stops(stations, 1200, 500, 10, start_fuel_miles=0)
        self.assertAlmostEqual(plan.total_gallons, 120)

    def test_gap_larger_than_range_is_infeasible(self):
        with self.assertRaises(InfeasibleRouteError):
            plan_fuel_stops([Candidate(0, 3, 0), Candidate(600, 3, 1)], 900, 500, 10)

    def test_first_station_too_far_with_empty_tank(self):
        with self.assertRaises(InfeasibleRouteError):
            plan_fuel_stops([Candidate(80, 3, 0)], 900, 500, 10, start_fuel_miles=0)

    def _random_instances(self, count, seed):
        rnd = random.Random(seed)
        for _ in range(count):
            rng = rnd.randint(6, 12)
            total = rnd.randint(10, 45)
            n = rnd.randint(1, 9)
            stations = [Candidate(0, round(rnd.uniform(2.5, 4.5), 2), 0)] + [
                Candidate(rnd.randint(1, total - 1), round(rnd.uniform(2.5, 4.5), 2), i)
                for i in range(1, n)
            ]
            yield stations, total, rng, rnd.randint(0, rng)

    def _check_against_brute_force(self, solver, penalty=0.0):
        checked = 0
        for stations, total, rng, start in self._random_instances(400, seed=42):
            expected = brute_force_cost(stations, total, rng, 1, start, penalty)
            try:
                plan = solver(stations, total, rng, 1, start_fuel_miles=start)
                got = plan.total_cost + penalty * len(plan.purchases)
            except InfeasibleRouteError:
                got = float("inf")
            if expected == float("inf"):
                self.assertEqual(got, float("inf"))
            else:
                self.assertAlmostEqual(got, expected, places=6)
                checked += 1
        self.assertGreater(checked, 100)

    def test_greedy_matches_brute_force(self):
        self._check_against_brute_force(greedy_min_cost_plan)

    def test_dp_matches_brute_force(self):
        self._check_against_brute_force(plan_fuel_stops)

    def test_dp_with_stop_penalty_matches_brute_force(self):
        solver = lambda *a, **k: plan_fuel_stops(*a, stop_penalty_usd=0.7, **k)
        self._check_against_brute_force(solver, penalty=0.7)

    def test_stop_penalty_reduces_stops_but_never_below_minimum_cost(self):
        rnd = random.Random(7)
        stations = [Candidate(m, round(rnd.uniform(2.8, 3.6), 3), i)
                    for i, m in enumerate(sorted(rnd.sample(range(2800), 300)))]
        stations[0].mile = 0
        cheap = plan_fuel_stops(stations, 2800, 500, 10)
        practical = plan_fuel_stops(stations, 2800, 500, 10, stop_penalty_usd=15)
        greedy = greedy_min_cost_plan(stations, 2800, 500, 10)
        self.assertAlmostEqual(cheap.total_cost, greedy.total_cost, places=6)
        self.assertLessEqual(len(practical.purchases), len(cheap.purchases))
        self.assertGreaterEqual(practical.total_cost, cheap.total_cost - 1e-9)
        self.assertAlmostEqual(practical.total_gallons, 280, places=6)
