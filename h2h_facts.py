"""Verified per-gameweek fact sheet for the H2H league (id 592794).

Pulls EVERYTHING relevant for one gameweek from the live FPL API in one go and
prints a fact sheet to write the weekly WhatsApp update from. Never write an
update stat from memory or a previous gameweek: run this and quote it.

Usage:
    python3 h2h_facts.py [gameweek]        # defaults to the latest started GW

Covers: fixtures + finished flags, per-manager picks/captain/chip/transfers,
autosub-resolved provisional scores while fixtures are unfinished, H2H matchup
margins with a shared/unique/captain decomposition, W-L emoji runs, provisional
standings, squad overlap matrix, bench waste and top scorers of the week.
"""
import json
import sys
import urllib.request
from collections import Counter
from itertools import combinations

LEAGUE_ID = 592794
BASE = "https://fantasy.premierleague.com/api"
UA = {"User-Agent": "Mozilla/5.0"}
# player_name first-word -> chat name overrides
NAME_OVERRIDES = {"Claude-ai": "Claude", "Samuel": "Sam"}
MIN_FORMATION = {"GK": 1, "DEF": 3, "MID": 2, "FWD": 1}
ET = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}


def fetch(path):
    req = urllib.request.Request(f"{BASE}/{path}", headers=UA)
    for attempt in range(3):
        try:
            return json.load(urllib.request.urlopen(req, timeout=30))
        except Exception:
            if attempt == 2:
                raise


def chat_name(player_name):
    first = player_name.split()[0]
    return NAME_OVERRIDES.get(first, first)


def resolve_autosubs(picks, mins):
    """Return (xi, subbed_in) after applying FPL autosub rules to a picks list.

    ``picks`` rows: dicts with element/position/multiplier/element_type.
    ``mins`` maps element id -> minutes. Captain doubling is left to caller.
    """
    xi = [p for p in picks if p["multiplier"] > 0]
    bench = sorted((p for p in picks if p["multiplier"] == 0),
                   key=lambda p: p["position"])
    subbed = []
    # Formation is validated on the PAPER composition of the 11 slots after the
    # swap, not on who played: a same-position swap is always legal even when
    # other ghosts remain unsubbed (two 0-min DEFs deadlocked the old check and
    # James GW15's Konsa/Van Hecke rescues were silently missed).
    for out in [p for p in xi if mins[p["element"]] == 0]:
        for cand in bench:
            if mins[cand["element"]] == 0 or cand in subbed:
                continue
            if (cand["et"] == "GK") != (out["et"] == "GK"):
                continue
            counts = Counter(p["et"] for p in xi if p is not out)
            counts[cand["et"]] += 1
            if all(counts[t] >= n for t, n in MIN_FORMATION.items()):
                xi = [cand if p is out else p for p in xi]
                subbed.append(cand)
                break
    return xi, subbed




def transfers_section(gw, entries, el, tm, lp):
    """Weekly transfer ledger: who each manager moved in/out this GW and the
    immediate points of each side of the trade."""
    print("\n--- TRANSFER LEDGER (this GW) ---")
    for eid, name in entries.items():
        trs = [t for t in fetch(f"entry/{eid}/transfers/") if t["event"] == gw]
        if not trs:
            continue
        for t in trs:
            i, o = t["element_in"], t["element_out"]
            print(f"  {name:7} OUT {el[o]['web_name']:15}({tm[el[o]['team']]}) {lp.get(o,0):3} pts"
                  f"   IN {el[i]['web_name']:15}({tm[el[i]['team']]}) {lp.get(i,0):3} pts"
                  f"   swing {lp.get(i,0)-lp.get(o,0):+d}")


def patterns_section(gw, entries, el, tm, matches, livepts, prov=None):
    """Cross-week scans: streaks, grudges, captain habits, repeat ghosts, records.

    ``prov`` maps chat name -> provisional score for the in-flight gameweek;
    official match points lag until lockdown, so the current week uses these.
    """
    names = list(entries.values())
    res = {n: [] for n in names}       # 'W'/'L'/'D' per gw
    h2h = {}                            # (a,b) -> [a wins, b wins]
    for e in range(1, gw + 1):
        for r in matches[e]:
            a, b = entries[r["entry_1_entry"]], entries[r["entry_2_entry"]]
            pa, pb = r["entry_1_points"], r["entry_2_points"]
            if e == gw and prov:
                pa, pb = prov[a], prov[b]
            if pa == pb == 0:
                continue
            res[a].append("W" if pa > pb else ("D" if pa == pb else "L"))
            res[b].append("W" if pb > pa else ("D" if pa == pb else "L"))
            k = tuple(sorted([a, b]))
            h2h.setdefault(k, {a: 0, b: 0, "d": 0})
            if pa > pb: h2h[k][a] += 1
            elif pb > pa: h2h[k][b] += 1
            else: h2h[k]["d"] += 1
    print("\n--- PATTERNS & STREAKS (GW1-" + str(gw) + ") ---")
    for n in names:
        r = res[n]
        if not r:
            continue
        cur = 1
        while cur < len(r) and r[-cur - 1] == r[-1]:
            cur += 1
        if cur >= 2:
            word = {"W": "won", "L": "lost", "D": "drawn"}[r[-1]]
            print(f"  STREAK: {n} has {word} {cur} in a row")
    for (x, y), v in sorted(h2h.items()):
        wx, wy = v[x], v[y]
        if wx + wy >= 2 and (wx == 0 or wy == 0) and v["d"] == 0:
            dom, sub = (x, y) if wx > wy else (y, x)
            print(f"  GRUDGE: {dom} is {max(wx,wy)}-0 against {sub} this season")
    caps = {n: [] for n in names}
    ghosts = {}
    for e in range(1, gw + 1):
        for eid, name in entries.items():
            try:
                p = fetch(f"entry/{eid}/event/{e}/picks/")
            except Exception:
                continue
            c = next(x for x in p["picks"] if x["is_captain"])
            caps[name].append(el[c["element"]]["web_name"])
            ghosted = {a["element_out"] for a in p.get("automatic_subs") or []}
            ghosted |= {x["element"] for x in p["picks"] if x["position"] <= 11
                        and livepts[e].get(x["element"], (0, 0))[1] == 0}
            for g in ghosted:
                ghosts.setdefault((name, el[g]["web_name"]), 0)
                ghosts[(name, el[g]["web_name"])] += 1
    for n, cl in caps.items():
        if len(cl) >= 3 and len(set(cl)) == 1:
            print(f"  CAPTAIN HABIT: {n} has captained {cl[0]} every single week")
        else:
            last = cl[-1] if cl else None
            run = 0
            for c in reversed(cl):
                if c == last: run += 1
                else: break
            if run >= 3:
                print(f"  CAPTAIN HABIT: {n} has captained {last} {run} weeks running")
    for (n, player), cnt in sorted(ghosts.items(), key=lambda kv: -kv[1]):
        if cnt >= 2:
            print(f"  REPEAT GHOST: {n} has started {player} {cnt} times for 0 minutes")



def main():
    boot = fetch("bootstrap-static/")
    gw = int(sys.argv[1]) if len(sys.argv) > 1 else max(
        e["id"] for e in boot["events"] if e["is_current"] or e["is_previous"])
    el = {e["id"]: e for e in boot["elements"]}
    tm = {t["id"]: t["short_name"] for t in boot["teams"]}
    ev = next(e for e in boot["events"] if e["id"] == gw)

    fixtures = fetch(f"fixtures/?event={gw}")
    live = fetch(f"event/{gw}/live/")
    lp = {x["id"]: x["stats"]["total_points"] for x in live["elements"]}
    lm = {x["id"]: x["stats"]["minutes"] for x in live["elements"]}
    standings = fetch(f"leagues-h2h/{LEAGUE_ID}/standings/")
    entries = {r["entry"]: chat_name(r["player_name"])
               for r in standings["standings"]["results"]}
    matches = {e: fetch(f"leagues-h2h-matches/league/{LEAGUE_ID}/?event={e}")["results"]
               for e in range(1, gw + 1)}

    unfinished = [f for f in fixtures if not f["finished"]]
    print(f"=== GW{gw} FACT SHEET ===")
    print(f"GW finished: {ev['finished']}  bonus/data checked: {ev['data_checked']}")
    if unfinished:
        print("UNFINISHED FIXTURES (scores below are provisional):")
        for f in unfinished:
            print(f"  {tm[f['team_h']]} {f['team_h_score']}-{f['team_a_score']} {tm[f['team_a']]}"
                  f" started={f['started']}")

    print("\n--- FIXTURES ---")
    for f in fixtures:
        print(f"  {tm[f['team_h']]} {f['team_h_score']}-{f['team_a_score']} {tm[f['team_a']]}")

    data = {}
    for eid, name in entries.items():
        p = fetch(f"entry/{eid}/event/{gw}/picks/")
        picks = [{"element": x["element"], "position": x["position"],
                  "multiplier": x["multiplier"], "is_captain": x["is_captain"],
                  "is_vice_captain": x["is_vice_captain"],
                  "et": ET[el[x["element"]]["element_type"]]} for x in p["picks"]]
        xi, subbed = resolve_autosubs(picks, lm)
        cap = next(x for x in picks if x["is_captain"])
        vice = next(x for x in picks if x["is_vice_captain"])
        cap_used = cap if lm[cap["element"]] > 0 or unfinished else vice
        total = sum(lp[x["element"]] * x["multiplier"] for x in xi)
        if subbed:
            total -= sum(lp[x["element"]] * x["multiplier"] for x in xi if lm[x["element"]] == 0)
            total += sum(lp[x["element"]] for x in subbed)
        if cap_used is not cap:  # vice takes the armband
            total += lp[vice["element"]]
        h = p["entry_history"]
        total -= h["event_transfers_cost"]  # H2H scores are net of hits
        data[name] = {
            "eid": eid, "picks": picks, "xi": xi, "subbed": subbed,
            "official": h["points"] - h["event_transfers_cost"], "provisional": total,
            "bench_pts": sum(lp[x["element"]] for x in picks if x["multiplier"] == 0),
            "chip": p.get("active_chip"),
            "transfers": h["event_transfers"], "hit": h["event_transfers_cost"],
            "cap": cap, "vice": vice, "cap_used": cap_used,
        }

    def pname(i):
        return f"{el[i]['web_name']} ({tm[el[i]['team']]})"

    print("\n--- MANAGERS ---")
    for name, v in data.items():
        subs = "".join(f"  AUTOSUB IN: {pname(s['element'])} {lp[s['element']]}pts"
                       for s in v["subbed"])
        ghosts = [pname(x["element"]) for x in v["xi"] if lm[x["element"]] == 0]
        print(f"{name:7} official:{v['official']:3} provisional:{v['provisional']:3} "
              f"chip:{v['chip'] or '-':10} tx:{v['transfers']}(-{v['hit']}) "
              f"C:{pname(v['cap']['element'])} x{v['cap']['multiplier']}"
              f"{' -> VICE plays' if v['cap_used'] is not v['cap'] else ''} "
              f"bench:{v['bench_pts']}{subs}"
              + (f"  0-MIN STARTERS: {ghosts}" if ghosts else ""))

    print("\n--- CHIPS REMAINING (authoritative, from entry history; half boundary GW19/GW38) ---")
    half_end = 19 if gw <= 19 else 38
    half_start = 1 if gw <= 19 else 20
    EMO = {"wildcard": "\U0001f0cf", "freehit": "\U0001f94a", "3xc": "3️⃣", "bboost": "\U0001fa91"}
    for eid, name in entries.items():
        used = [(c["name"], c["event"]) for c in fetch(f"entry/{eid}/history/")["chips"]
                if half_start <= c["event"] <= half_end]
        left = [c for c in EMO if c not in [u[0] for u in used]]
        print(f"  {name:7} used: {', '.join(f'{n} GW{e}' for n, e in used) or '-':40} "
              f"left: {''.join(EMO[c] for c in left) or 'none'}  ({len(left)} chip(s), {half_end - gw} GW(s) after this one)")

    if gw > 1:
        prev = matches[gw - 1]
        mism = []
        for r in prev:
            for side in ("entry_1", "entry_2"):
                eid = r[f"{side}_entry"]
                hp = next(x for x in fetch(f"entry/{eid}/history/")["current"] if x["event"] == gw - 1)
                net = hp["points"] - hp["event_transfers_cost"]
                if net != r[f"{side}_points"]:
                    mism.append(f"{entries[eid]} GW{gw-1}: history net {net} vs H2H {r[f'{side}_points']}")
        print("\nSELF-CHECK vs locked GW%d: %s" % (gw - 1, "OK, history net of hits == H2H match points" if not mism else "; ".join(mism)))

    print("\n--- H2H MATCHUPS (this GW, provisional scores + decomposition) ---")
    for r in matches[gw]:
        a, b = entries[r["entry_1_entry"]], entries[r["entry_2_entry"]]
        va, vb = data[a], data[b]
        sa = {x["element"] for x in va["xi"]} | {x["element"] for x in va["subbed"]}
        sb = {x["element"] for x in vb["xi"]} | {x["element"] for x in vb["subbed"]}
        ua = sum(lp[i] for i in sa - sb)
        ub = sum(lp[i] for i in sb - sa)
        ca = lp[va["cap_used"]["element"]] * (va["cap"]["multiplier"] - 1)
        cb = lp[vb["cap_used"]["element"]] * (vb["cap"]["multiplier"] - 1)
        print(f"  {a} {va['provisional']} v {vb['provisional']} {b}  "
              f"(unique starters {ua} v {ub}; extra captain pts {ca} v {cb}; "
              f"shared players cancel)")

    print("\n--- SEASON W/L RUNS + PROVISIONAL TABLE ---")
    runs, totals, pf = {n: "" for n in entries.values()}, Counter(), Counter()
    for e in range(1, gw + 1):
        for r in matches[e]:
            for side, opp in (("entry_1", "entry_2"), ("entry_2", "entry_1")):
                n = entries[r[f"{side}_entry"]]
                mine = data[n]["provisional"] if e == gw else r[f"{side}_points"]
                other_n = entries[r[f"{opp}_entry"]]
                theirs = data[other_n]["provisional"] if e == gw else r[f"{opp}_points"]
                runs[n] += "😎" if mine > theirs else ("😐" if mine == theirs else "😡")
                totals[n] += 3 if mine > theirs else (1 if mine == theirs else 0)
                pf[n] += mine
    for n in sorted(entries.values(), key=lambda n: (-totals[n], -pf[n])):
        print(f"  {runs[n][-6:]} {totals[n]} {n}  (pf {pf[n]})")

    print("\n--- SQUAD OVERLAP (XI shared / full-15 shared) ---")
    for a, b in combinations(entries.values(), 2):
        xa = {x["element"] for x in data[a]["xi"]}
        xb = {x["element"] for x in data[b]["xi"]}
        fa = {x["element"] for x in data[a]["picks"]}
        fb = {x["element"] for x in data[b]["picks"]}
        print(f"  {a}-{b}: {len(xa & xb)}/{len(fa & fb)}", end="")
    print()

    transfers_section(gw, entries, el, tm, lp)
    livepts = {e: {x["id"]: (x["stats"]["total_points"], x["stats"]["minutes"])
                   for x in fetch(f"event/{e}/live/")["elements"]} for e in range(1, gw + 1)}
    patterns_section(gw, entries, el, tm, matches, livepts,
                     prov={n: v["provisional"] for n, v in data.items()})

    print("\n--- TOP GW SCORERS (owned by someone in the league) ---")
    owned = {x["element"] for v in data.values() for x in v["picks"]}
    for i, pts in sorted(lp.items(), key=lambda kv: -kv[1])[:15]:
        mark = " *owned*" if i in owned else ""
        print(f"  {pname(i)} {pts}{mark}")

    if unfinished:
        print("\nNOTE: provisional scores computed from live player data; re-run "
              "after the last fixture finishes and before posting the update.")


if __name__ == "__main__":
    main()
