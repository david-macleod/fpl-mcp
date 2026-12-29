"""Free Hit helper: solve the best one-gameweek squad, list alternates for the
press check, and validate a hand-edited fifteen before it is sent.

Usage (changes nothing on the site)::

    .venv/bin/python fpl_weekly.py GW            # refreshes tmp/cache first
    .venv/bin/python fpl_freehit.py GW --alts
    .venv/bin/python fpl_freehit.py GW --exclude 53,539 --alts
    .venv/bin/python fpl_freehit.py GW --squad 109,115,...   (15 ids)

``--exclude`` drops players the press check ruled out (disputed starters,
players nobody could confirm). ``--squad`` scores a fifteen you edited by hand
and prints the position-matched ``(out, in)`` pairs for ``plan_transfers``.
See docs.txt, FREE HIT WEEK.
"""
import asyncio
import collections
import json
import os
import sys

import pandas as pd

from fpl_actions import FPLTeam, get_session
from fpl_optimise import Squad, wildcard_squad

ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(ROOT, "tmp", "cache")
SHAPE = {1: 2, 2: 5, 3: 5, 4: 3}


def load():
    """Live squad plus a rated :class:`Squad`.

    :returns: ``(squad, sell, bank)``; ``sell`` maps owned id to selling
        price, both in tenths of a million.
    """
    async def state():
        async with FPLTeam(await get_session()) as team:
            return await team.get_my_team()
    mine = asyncio.run(state())
    sell = {p["element"]: p["selling_price"] for p in mine["picks"]}
    read = lambda name: json.load(open(os.path.join(CACHE, name)))
    stats = pd.read_csv(os.path.join(ROOT, "data", "player_gameweek_stats.csv"))
    squad = Squad(read("bootstrap.json"), read("fixtures.json"),
                  read("history_past.json"), stats, list(sell), sell)
    return squad, sell, mine["transfers"]["bank"]


def solve(squad, gameweek, budget, exclude=(), bench_weight=0.10,
          min_recent=150):
    """Best fifteen for one gameweek only.

    Candidates must have played ``min_recent`` of the last 180 minutes (or be
    owned), so the answer is not built on players who are not starting.

    :returns: (DataFrame from :func:`fpl_optimise.wildcard_squad`, pool)
    """
    pool = squad.pool(gameweek, fut_weight=0.0)
    recent = pool.id.map(lambda i: squad._recent.get(i, (0, 2))[0])
    pool = pool[(recent >= min_recent) | pool.owned]
    return wildcard_squad(pool, budget, bench_weight=bench_weight,
                          exclude=list(exclude)), pool


def evaluate(squad, gameweek, ids, sell, budget):
    """Checks a hand-built fifteen and picks its best XI.

    Owned players are priced at their selling price, everyone else at
    ``now_cost``, which is how the site charges a Free Hit.

    :returns: dict with ``cost``, ``problems`` (empty list when legal),
        ``xi``, ``bench`` and ``total``.
    """
    els = squad.elements
    cost = sum(sell.get(i, els[i]["now_cost"]) for i in ids)
    clubs = collections.Counter(els[i]["team"] for i in ids)
    shape = collections.Counter(els[i]["element_type"] for i in ids)
    problems = []
    if len(set(ids)) != 15:
        problems.append(f"{len(set(ids))} distinct players, need 15")
    if cost > budget:
        problems.append(f"cost {cost/10:.1f} over budget {budget/10:.1f}")
    if clubs and max(clubs.values()) > 3:
        problems.append("more than 3 from one club")
    if dict(shape) != SHAPE:
        problems.append(f"shape {dict(shape)} is not 2/5/5/3")
    xi, bench, total = squad.best_xi(gameweek, ids)
    return {"cost": cost, "problems": problems, "xi": xi, "bench": bench,
            "total": total}


def moves(current, new, elements):
    """Position-matched ``(out, in)`` pairs turning ``current`` into ``new``."""
    out = sorted(set(current) - set(new), key=lambda i: elements[i]["element_type"])
    into = sorted(set(new) - set(current), key=lambda i: elements[i]["element_type"])
    pairs = list(zip(out, into))
    assert all(elements[o]["element_type"] == elements[i]["element_type"]
               for o, i in pairs), "squads differ in shape"
    return pairs


def _line(squad, gameweek, pid, sell, tag=""):
    e, p = squad.elements[pid], squad.rate(pid, gameweek)
    mins = squad._recent.get(pid, (0, 2))[0]
    return (f"  {tag}{p['pos']} {pid:>4} {p['name']:<14}({p['team']}) "
            f"{sell.get(pid, e['now_cost'])/10:>4.1f}{'*' if pid in sell else ' '} "
            f"adj {p['adj']:>5.2f} (fixture {p['model']:.1f} form {p['blend']:.1f}) "
            f"{str(p['opp']):<7} d{p['diff']} | last2 {mins:>3.0f}m "
            f"yc {e['yellow_cards']} {e['status']} {str(e['news'])[:30]}")


def main(argv):
    gameweek = int(argv[1])
    arg = lambda flag: argv[argv.index(flag) + 1] if flag in argv else ""
    ids = lambda text: [int(x) for x in text.split(",") if x]
    squad, sell, bank = load()
    budget = sum(sell.values()) + bank
    mine = squad.best_xi(gameweek)[2]
    print(f"GW{gameweek} Free Hit | budget {budget/10:.1f} | own best XI {mine:.2f}")

    if "--squad" in argv:
        chosen = ids(arg("--squad"))
        res = evaluate(squad, gameweek, chosen, sell, budget)
        print(f"cost {res['cost']/10:.1f} | {'LEGAL' if not res['problems'] else res['problems']}"
              f" | XI {res['total']:.2f} (gain {res['total']-mine:+.2f})")
        for p in res["xi"]:
            print(_line(squad, gameweek, p["id"], sell, "XI "))
        for p in res["bench"]:
            print(_line(squad, gameweek, p["id"], sell, "BN "))
        print("moves:", moves(list(sell), chosen, squad.elements))
        return

    res, pool = solve(squad, gameweek, budget, exclude=ids(arg("--exclude")))
    total = res[res.xi].adj.sum()
    print(f"solved XI {total:.2f} (gain {total-mine:+.2f}) | cost {res.cost.sum()/10:.1f}"
          f" | new {int((~res.owned).sum())}")
    for _, r in res.iterrows():
        print(_line(squad, gameweek, int(r.id), sell, "XI " if r.xi else "BN "))
    print("ids:", ",".join(str(int(x)) for x in res.id))
    if "--alts" in argv:
        chosen = set(int(x) for x in res.id)
        for et, name in ((1, "GKP"), (2, "DEF"), (3, "MID"), (4, "FWD")):
            print(f"-- alternates {name} --")
            alt = pool[(pool.et == et) & (pool.avail >= 0.9) & (pool.status == "a")
                       & (~pool.id.isin(chosen))].sort_values("adj", ascending=False)
            for _, r in alt.head(4 if et == 1 else 7).iterrows():
                print(_line(squad, gameweek, int(r.id), sell))


if __name__ == "__main__":
    main(sys.argv)
