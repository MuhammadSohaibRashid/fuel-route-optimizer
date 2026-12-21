"""Refuelling optimizers for a fixed route.

Two algorithms live here:

* ``plan_fuel_stops`` (used by the API): exact dynamic programme over
  (station, fuel level in whole miles). Minimises fuel cost + an optional
  per-stop penalty, so the plan avoids "buy 1 gallon here" stops that save
  cents. With penalty 0 it returns the true minimum-cost plan.
* ``greedy_min_cost_plan``: the textbook greedy (below). Provably optimal for
  pure cost; kept as an independent reference that the tests compare against.

Greedy description:

This is the classic "gas station problem" on a line with a tank of capacity R
(in miles of driving). The greedy rule below is provably optimal for linear
pricing and a known route:

  At each station, look ahead within one full tank (R miles):
    * if there is a strictly cheaper station, buy only enough fuel to reach
      the first such station and drive there;
    * else if the destination is within R, buy only enough to finish;
    * else fill the tank and drive to the cheapest station within reach
      (stations in between are never worth stopping at - exchange argument).

Runs in O(n * k) where k is the number of stations inside one tank-length;
on a coast-to-coast route that is well under a millisecond.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

EPS = 1e-9
# With an empty starting tank, the first station may be at most this far along
# the route; the miles to reach it are billed at that station's price.
START_GRACE_MILES = 25.0


class InfeasibleRouteError(Exception):
    pass


@dataclass
class Candidate:
    mile: float  # distance along the route where the station sits
    price: float  # USD / gallon
    ref: int  # index into the station table


@dataclass
class Purchase:
    candidate: Candidate
    miles_of_fuel: float = 0.0
    fuel_on_arrival_miles: float = 0.0


@dataclass
class FuelPlan:
    purchases: list[Purchase] = field(default_factory=list)
    total_gallons: float = 0.0
    total_cost: float = 0.0


def greedy_min_cost_plan(
    candidates: list[Candidate],
    total_miles: float,
    range_miles: float,
    mpg: float,
    start_fuel_miles: float = 0.0,
) -> FuelPlan:
    stations = sorted(
        (c for c in candidates if -EPS <= c.mile <= total_miles + EPS),
        key=lambda c: (c.mile, c.price),
    )
    fuel = min(start_fuel_miles, range_miles)
    if total_miles <= fuel + EPS:
        return FuelPlan()  # starting fuel already covers the trip
    if not stations:
        raise InfeasibleRouteError("No fuel stations found along this route.")

    first = stations[0]
    initial_topup = 0.0
    if first.mile > fuel + EPS:
        if fuel > EPS or first.mile > START_GRACE_MILES:
            raise InfeasibleRouteError(
                f"The first fuel station is {first.mile:.0f} miles into the route; "
                "the vehicle cannot reach it with its starting fuel."
            )
        initial_topup = first.mile - fuel  # drive to first stop, billed there
        fuel = first.mile

    purchases: dict[int, Purchase] = {}
    n = len(stations)
    i = 0
    fuel -= first.mile  # fuel on arrival at the first station
    while True:
        st = stations[i]
        fuel = max(fuel, 0.0)
        if total_miles - st.mile <= fuel + EPS:
            break  # enough fuel to finish

        arrival = fuel
        limit = st.mile + range_miles
        window = [j for j in range(i + 1, n) if stations[j].mile <= limit + EPS]
        cheaper = next((j for j in window if stations[j].price < st.price - EPS), None)

        if cheaper is not None:
            # buy only enough to reach the first cheaper station
            target, nxt = stations[cheaper].mile - st.mile, cheaper
        elif total_miles - st.mile <= range_miles + EPS:
            # cheapest fuel left on the trip: buy just enough to finish
            target, nxt = total_miles - st.mile, None
        elif window:
            # cheapest within a full tank: fill up, then go to the cheapest
            # station in reach (ties -> the farthest, to save a stop)
            target = range_miles
            nxt = min(window, key=lambda j: (stations[j].price, -stations[j].mile))
        else:
            raise InfeasibleRouteError(
                f"Gap in fuel coverage after mile {st.mile:.0f}: no station within "
                f"{range_miles:.0f} miles. Try a larger max_detour_miles."
            )

        buy = max(0.0, target - fuel) + (initial_topup if i == 0 else 0.0)
        if buy > EPS:
            purchases[i] = Purchase(st, buy, arrival)
        fuel = max(fuel, target)
        if nxt is None:
            break
        fuel -= stations[nxt].mile - st.mile
        i = nxt

    plan = FuelPlan(purchases=[purchases[k] for k in sorted(purchases)])
    for p in plan.purchases:
        gallons = p.miles_of_fuel / mpg
        plan.total_gallons += gallons
        plan.total_cost += gallons * p.candidate.price
    return plan


def plan_fuel_stops(
    candidates: list[Candidate],
    total_miles: float,
    range_miles: float,
    mpg: float,
    start_fuel_miles: float = 0.0,
    stop_penalty_usd: float = 0.0,
) -> FuelPlan:
    """Minimise  fuel cost + stop_penalty_usd * number_of_stops.

    Fuel is tracked in whole miles of range (0..R). Station positions are
    rounded to the nearest mile with telescoping differences, so the total
    fuel bought always equals the rounded trip length. For each station the
    "buy" step is one vectorised prefix-minimum over fuel levels, so a route
    with ~1,000 candidate stations is solved in tens of milliseconds.
    """
    R = int(round(range_miles))
    total_q = int(round(total_miles))
    fuel0 = min(int(round(start_fuel_miles)), R)
    stations = sorted(
        (c for c in candidates if -EPS <= c.mile <= total_miles + EPS),
        key=lambda c: (c.mile, c.price),
    )
    if total_q <= fuel0:
        return FuelPlan()
    if not stations:
        raise InfeasibleRouteError("No fuel stations found along this route.")

    pos = [min(int(round(c.mile)), total_q) for c in stations]
    INF = np.inf
    levels = np.arange(R + 1)

    initial_topup = 0
    arrive = fuel0 - pos[0]
    if arrive < 0:
        if fuel0 > 0 or stations[0].mile > START_GRACE_MILES:
            raise InfeasibleRouteError(
                f"The first fuel station is {stations[0].mile:.0f} miles into the route; "
                "the vehicle cannot reach it with its starting fuel."
            )
        initial_topup, arrive = pos[0] - fuel0, 0

    A = np.full(R + 1, INF)
    A[arrive] = 0.0
    choices = []  # per station: source fuel level for each resulting level (-1 = no purchase)
    n = len(stations)
    for i, st in enumerate(stations):
        ppm = st.price / mpg  # dollars per mile of range
        base = A - levels * ppm
        # exclusive prefix minimum of `base` and where it was attained
        run_min = np.minimum.accumulate(base)
        is_new_min = np.concatenate(([True], base[1:] < run_min[:-1]))
        run_arg = np.maximum.accumulate(np.where(is_new_min, levels, 0))
        prev_min = np.concatenate(([INF], run_min[:-1]))
        prev_arg = np.concatenate(([-1], run_arg[:-1]))
        penalty = stop_penalty_usd if not (i == 0 and initial_topup) else 0.0
        buy_cost = levels * ppm + penalty + prev_min
        take = buy_cost < A - 1e-12
        B = np.where(take, buy_cost, A)
        choice = np.where(take, prev_arg, -1)
        if i == 0 and initial_topup:
            # the drive to the first station must be paid for there: force a purchase
            forced = levels * ppm + prev_min
            B, choice = np.where(levels > 0, forced, INF), np.where(levels > 0, prev_arg, -1)
        choices.append(choice)

        nxt = pos[i + 1] if i + 1 < n else total_q
        gap = nxt - pos[i]
        if gap > R:
            raise InfeasibleRouteError(
                f"Gap in fuel coverage after mile {st.mile:.0f}: next station or the "
                f"destination is {gap} miles away (> {R}-mile range). Try a larger max_detour_miles."
            )
        if i + 1 < n:
            A = np.full(R + 1, INF)
            A[: R + 1 - gap] = B[gap:]
        else:
            final = B

    end_level = int(gap + np.argmin(final[gap:]))
    if not np.isfinite(final[end_level]):
        raise InfeasibleRouteError("No feasible refuelling plan for this route.")

    # backtrack
    purchases: list[Purchase] = []
    level = end_level
    for i in range(n - 1, -1, -1):
        src = int(choices[i][level])
        if src >= 0:
            bought = level - src + (initial_topup if i == 0 else 0)
            purchases.append(Purchase(stations[i], float(bought), float(src)))
            level = src
        elif i == 0 and initial_topup:
            raise InfeasibleRouteError("Internal error reconstructing plan.")
        if i > 0:
            level += pos[i] - pos[i - 1]

    plan = FuelPlan(purchases=purchases[::-1])
    for p in plan.purchases:
        gallons = p.miles_of_fuel / mpg
        plan.total_gallons += gallons
        plan.total_cost += gallons * p.candidate.price
    return plan
