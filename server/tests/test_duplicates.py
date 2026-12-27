"""Suggested duplicate groups (pure function; no server needed)."""
import random

import pytest

from potholepi_server.services.duplicates import suggest_groups

M_PER_DEG = 111_194.9            # metres per degree of latitude on the 6,371 km sphere the server uses
LAT0, LON0 = 37.27, 9.87


def row(i, north_m=0.0, east_m=0.0, t=None, acc=None):
    import math
    return {"id": i, "created_at": float(i if t is None else t),
            "lat": LAT0 + north_m / M_PER_DEG,
            "lon": LON0 + east_m / (M_PER_DEG * math.cos(math.radians(LAT0))),
            "accuracy_m": acc}


def ids(groups):
    return [[r["id"] for r in g] for g in groups]


def test_two_close_reports_are_one_group_and_singletons_are_dropped():
    groups = suggest_groups([row(1), row(2, north_m=3), row(3, north_m=40)], radius_m=6, dismissed=set())
    assert ids(groups) == [[1, 2]]


def test_radius_boundary():
    assert ids(suggest_groups([row(1), row(2, east_m=5.9)], 6, set())) == [[1, 2]]
    assert ids(suggest_groups([row(1), row(2, east_m=6.1)], 6, set())) == []


def test_nothing_in_nothing_out():
    assert suggest_groups([], 6, set()) == []
    assert suggest_groups([row(1)], 6, set()) == []


def test_groups_and_members_are_ordered_by_time_then_id():
    rows = [row(5, t=50), row(4, east_m=100, t=10), row(6, east_m=101, t=20), row(3, t=50, north_m=1)]
    groups = suggest_groups(rows, 6, set())
    assert ids(groups) == [[4, 6], [3, 5]]                      # first group has the older first member; ties by id


def test_a_group_is_capped_and_the_rest_starts_another():
    rows = [row(i, east_m=i * 0.01) for i in range(1, 13)]
    groups = suggest_groups(rows, 6, set(), max_group=10)
    assert [len(g) for g in groups] == [10, 2]
    assert sorted(i for g in ids(groups) for i in g) == list(range(1, 13))


def test_dismissed_pairs_never_share_a_group():
    rows = [row(1), row(2, east_m=1), row(3, east_m=2)]
    groups = ids(suggest_groups(rows, 6, {(1, 2)}))
    assert all(not ({1, 2} <= set(g)) for g in groups)
    assert sorted(i for g in groups for i in g) in ([1, 2, 3], [1, 3], [2, 3])   # 3 joins one of them
    assert ids(suggest_groups([row(1), row(2, east_m=1)], 6, {(1, 2)})) == []


def test_dismissal_only_blocks_that_pair():
    # 3 is new and near 1 and 2, which were dismissed against each other: 3 can still be suggested with one of them
    groups = ids(suggest_groups([row(1), row(2, east_m=1), row(3, east_m=0.5)], 6, {(1, 2)}))
    assert len(groups) == 1 and 3 in groups[0] and len(groups[0]) == 2


def test_poor_position_accuracy_is_never_suggested():
    rows = [row(1, acc=3.0), row(2, east_m=1, acc=15.0), row(3, east_m=1, acc=15.1), row(4, east_m=1, acc=None)]
    assert ids(suggest_groups(rows, 6, set(), max_accuracy_m=15.0)) == [[1, 2, 4]]


def test_the_input_is_not_modified():
    rows = [row(2, east_m=1), row(1)]
    before = [dict(r) for r in rows]
    suggest_groups(rows, 6, set())
    assert rows == before


# ------------------------------------------------------------------ the grid must not change the answer
def scatter(rng, n, spread_m, lat0):
    import math
    out = []
    for i in range(1, n + 1):
        out.append({"id": i, "created_at": rng.uniform(0, 1e6), "accuracy_m": rng.choice([None, 2.0, 5.0, 12.0, 30.0]),
                    "lat": lat0 + rng.uniform(-spread_m, spread_m) / M_PER_DEG,
                    "lon": 9.0 + rng.uniform(-spread_m, spread_m) / (M_PER_DEG * math.cos(math.radians(lat0)))})
    return out


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("lat0,spread", [(37.27, 30), (37.27, 600), (0.0, 40), (66.0, 60), (-45.0, 80)])
def test_grid_gives_the_same_groups_as_a_plain_scan(seed, lat0, spread):
    rng = random.Random(seed)
    rows = scatter(rng, 250, spread, lat0)
    dismissed = {tuple(sorted((rng.randint(1, 250), rng.randint(1, 250)))) for _ in range(60)}
    fast = suggest_groups(rows, 6, dismissed, use_grid=True)
    slow = suggest_groups(rows, 6, dismissed, use_grid=False)
    assert ids(fast) == ids(slow)
    assert fast, "the scenario should produce at least one suggestion"


# ------------------------------------------------------------------ the grid also has to be fast on a straight road
def road(n, step_m, lat0, bearing="ew"):
    import math
    out = []
    for i in range(n):
        d = i * step_m
        out.append({"id": i + 1, "created_at": float(i), "accuracy_m": None,
                    "lat": lat0 + (d / M_PER_DEG if bearing == "ns" else 0.0),
                    "lon": 9.0 + (d / (M_PER_DEG * math.cos(math.radians(lat0))) if bearing == "ew" else 0.0)})
    return out


@pytest.mark.parametrize("bearing", ["ew", "ns"])
def test_a_straight_road_does_not_degrade_to_a_full_scan(monkeypatch, bearing):
    from potholepi_server.services import duplicates
    calls = {"n": 0}
    real = duplicates.distance_m

    def counting(*a):
        calls["n"] += 1
        return real(*a)

    monkeypatch.setattr(duplicates, "distance_m", counting)
    rows = road(3000, 5.0, 37.27, bearing)          # 15 km of road, a report every 5 m
    groups = suggest_groups(rows, 6, set())
    assert groups, "neighbouring reports 5 m apart must be grouped"
    assert calls["n"] < 60_000, f"{calls['n']} distance calculations: the grid is not narrowing the search"


@pytest.mark.parametrize("lat0", [0.0, 37.27, -37.27, 80.0, 89.9, -89.99999, 90.0])
@pytest.mark.parametrize("bearing", ["ew", "ns"])
def test_grid_equals_scan_on_roads_at_any_latitude(lat0, bearing):
    rows = road(400, 2.5, lat0, bearing)
    assert ids(suggest_groups(rows, 6, set())) == ids(suggest_groups(rows, 6, set(), use_grid=False))


def test_grid_equals_scan_across_the_antimeridian_and_the_poles():
    import math
    rng = random.Random(7)
    rows = []
    for i in range(1, 301):
        lat = rng.choice([0.0, 60.0, 89.99, -89.999, 89.99999])
        lon = rng.choice([179.99995, -179.99995, 180.0, -180.0, 0.0, 179.9999, -179.9999])
        rows.append({"id": i, "created_at": float(i), "accuracy_m": None,
                     "lat": min(90.0, max(-90.0, lat + rng.uniform(-3, 3) / M_PER_DEG)),
                     "lon": max(-180.0, min(180.0, lon + rng.uniform(-3, 3) / (M_PER_DEG * max(0.01, math.cos(math.radians(lat))))))})
    assert ids(suggest_groups(rows, 6, set())) == ids(suggest_groups(rows, 6, set(), use_grid=False))


@pytest.mark.parametrize("lat0", [0.0, -37.27, 37.27, 89.9])
def test_pairs_just_inside_the_radius_are_found_wherever_they_sit_in_the_grid(lat0):
    import math
    rng = random.Random(int(lat0 * 100))
    rows, k = [], 0
    for _ in range(300):                              # many 5.99 m pairs at random places, in every direction
        la, lo = lat0 + rng.uniform(-0.002, 0.002), rng.uniform(-180, 180)
        a = rng.uniform(0, 2 * math.pi)
        dn, de = 5.99 * math.cos(a), 5.99 * math.sin(a)
        k += 2
        rows += [{"id": k - 1, "created_at": float(k - 1), "accuracy_m": None, "lat": la, "lon": lo},
                 {"id": k, "created_at": float(k), "accuracy_m": None, "lat": la + dn / M_PER_DEG,
                  "lon": lo + de / (M_PER_DEG * math.cos(math.radians(la)))}]
    assert ids(suggest_groups(rows, 6, set())) == ids(suggest_groups(rows, 6, set(), use_grid=False))
    assert len(suggest_groups(rows, 6, set())) == 300


def test_a_zero_or_negative_radius_suggests_nothing():
    rows = [row(1), row(2)]
    assert suggest_groups(rows, 0, set()) == [] and suggest_groups(rows, -5, set()) == []


def test_a_chain_of_reports_does_not_grow_one_endless_group():
    """Reports 0, 5 and 10 m apart: the 3rd is 7.5 m from the group's centre (2.5 m), beyond the 6 m radius."""
    rows = [row(1, east_m=0), row(2, east_m=5), row(3, east_m=10)]
    assert ids(suggest_groups(rows, 6, set())) == [[1, 2]]
    assert ids(suggest_groups(rows, 6, set(), use_grid=False)) == [[1, 2]]
