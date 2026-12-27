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
