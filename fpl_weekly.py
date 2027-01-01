"""Weekly decision sheet: everything needed to pick the team, in one run.

    .venv/bin/python fpl_weekly.py GW [id:gw_back,...]

The optional second argument lists players with a KNOWN return date, as
``element_id:first_gameweek_back`` pairs (a suspension, a dated injury), and
is passed to ``Squad(sidelined=...)``. Example, GW13 2026/27, Tarkowski
banned until GW15 and Bogle until GW14::

    .venv/bin/python fpl_weekly.py 13 229:15,330:14

It refreshes bootstrap and fixtures from the live API, reads the squad,
selling prices, bank and free transfers from the authenticated my-team
endpoint, and prints: the rated squad with last week's points and minutes,
the best XI and bench, the best single transfers and -4 pairs, captain
options, the chip outlook to GW19 and Free Hit scouting for this week and
next. It changes nothing: transfers and the lineup are still made through
fpl_actions, dry run first.

Team news is NOT in here. The API's flags lag the press; search every club
before acting on any line of this output.
"""
import json, os, sys, asyncio, time, urllib.request
ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
import pandas as pd
from fpl_actions import get_session, FPLTeam
from fpl_optimise import Squad, wildcard_squad

S = os.path.join(ROOT, "tmp", "cache")
API = "https://fantasy.premierleague.com/api/"


def _get(path):
    with urllib.request.urlopen(API + path, timeout=30) as r:
        return json.load(r)


def refresh_cache():
    """Bootstrap and fixtures every run; last season's totals once a season."""
    os.makedirs(S, exist_ok=True)
    boot = _get("bootstrap-static/")
    json.dump(boot, open(f"{S}/bootstrap.json", "w"))
    json.dump(_get("fixtures/"), open(f"{S}/fixtures.json", "w"))
    if not os.path.exists(f"{S}/history_past.json"):
        from concurrent.futures import ThreadPoolExecutor

        def one(e):
            for _ in range(3):
                try:
                    past = _get(f"element-summary/{e['id']}/").get("history_past") or []
                    last = past[-1] if past else None
                    return e["id"], {"last_points": last["total_points"] if last else 0,
                                     "last_minutes": last["minutes"] if last else 0}
                except Exception:
                    pass
            return e["id"], {"last_points": 0, "last_minutes": 0}
        cands = [e for e in boot["elements"] if e["now_cost"] >= 45 or e["minutes"] > 0]
        with ThreadPoolExecutor(max_workers=12) as ex:
            json.dump(dict(ex.map(one, cands)), open(f"{S}/history_past.json", "w"))


if len(sys.argv) < 2:
    sys.exit(__doc__)
refresh_cache()
GW=int(sys.argv[1])
SIDE={int(a.split(':')[0]):int(a.split(':')[1]) for a in (sys.argv[2].split(',') if len(sys.argv)>2 and sys.argv[2] else [])}
async def state():
    async with FPLTeam(await get_session()) as team:
        return await team.get_my_team()
t=asyncio.run(state())
tr=t['transfers']; print("transfers:", tr)
print("chips:", {c['name']:(c['status_for_entry'], c.get('played_by_entry')) for c in t['chips']})
SELL={p['element']:p['selling_price'] for p in t['picks']}; BANK=tr['bank']; FREE=tr['limit']-tr['made']
b=json.load(open(f"{S}/bootstrap.json")); fx=json.load(open(f"{S}/fixtures.json")); hp=json.load(open(f"{S}/history_past.json"))
gs=pd.read_csv(os.path.join(ROOT, "data", "player_gameweek_stats.csv"))
sq=Squad(b,fx,hp,gs,list(SELL),SELL,sidelined=SIDE)
last=gs[gs['round']==GW-1].groupby('element')[['total_points','minutes']].sum()
print(f"\n=== SQUAD, GW{GW} (sell {sum(SELL.values())/10:.1f}, bank {BANK/10:.1f}, free {FREE}, sidelined {SIDE}) ===")
for p in sq.rated(GW):
    e=sq.elements[p['id']]; rec=sq._recent.get(p['id'],(0,2))[0]
    lp=last.loc[p['id']] if p['id'] in last.index else None
    print(f"  {p['pos']} {p['name']:<14}({p['team']}) L{p['sell']/10:>4.1f} m{p['model']:>5.2f} b{p['blend']:>5.2f} x{p['factor']:.2f} -> ADJ {p['adj']:>5.2f} vs {str(p['opp']):<8} d{p['diff']} | GW{GW-1} {int(lp['total_points']) if lp is not None else '-':>2}p/{int(lp['minutes']) if lp is not None else '-':>2}m last2 {rec:>3.0f}m {e['status']} {e['news'][:48]}")
xi,bench,total=sq.best_xi(GW)
print(f"\n=== BEST XI AS-IS: {total:.2f} ===")
print("  XI:", ", ".join(f"{p['name']} {p['adj']:.1f}" for p in xi)); print("  BENCH:", ", ".join(f"{p['name']} {p['adj']:.1f}" for p in bench), "| bench total", round(sum(p['adj'] for p in bench),2))
t0=time.time(); res=sq.best_transfers(GW, bank=BANK, free=FREE, top=600, max_moves=2)
def line(r):
    ms=" + ".join(f"{o['name']}({o['team']})->{i['name']}({i['team']}) L{i['cost']/10:.1f}" for o,i in r['moves'])
    return f"  net {r['gain']:>6.2f} | xi {r['xi_gain']:>+5.2f} fut/wk {r['fut_gain']:>+5.2f} hit -{r['cost']} | {ms}"
print(f"\n=== SINGLES ({time.time()-t0:.1f}s) ===")
for r in [r for r in res if r['n']==1][:14]: print(line(r))
print("=== PAIRS ===")
for r in [r for r in res if r['n']==2][:8]: print(line(r))
print("\n=== CAPTAIN OPTIONS ===")
for p in sorted(xi,key=lambda x:-x['adj'])[:6]: print(f"  {p['name']:<14} adj {p['adj']:.2f} model {p['model']:.2f} blend {p['blend']:.2f} vs {p['opp']} d{p['diff']}")
# First-half chips expire after GW19; from GW20 look six weeks ahead instead.
LAST = 19 if GW <= 19 else min(GW + 5, 38)
print(f"\n=== CHIP OUTLOOK GW{GW}-{LAST} ===")
rows=sq.chip_outlook(GW,LAST)
for r in rows: print(f"  {r['gw']:<3} xi {r['xi']:>6.2f} bench {r['bench']:>6.2f}  top {r['tc']:>5.2f}/{r['tc_model']:>5.2f} {r['tc_name']:<20} {', '.join(r['bench_names'])}")
print("\n=== FREE HIT SCOUTING ===")
budget=sum(SELL.values())+BANK
for gw in (GW, min(GW+1, 38)):
    res2=wildcard_squad(sq.pool(gw, fut_weight=0.0), budget, bench_weight=0.02)
    fh=res2[res2.xi].adj.sum(); mine=sq.best_xi(gw)[2]
    print(f"  GW{gw}: free-hit XI {fh:.2f} vs mine {mine:.2f} -> gain {fh-mine:+.2f} | " + ", ".join(res2[res2.xi].sort_values('adj',ascending=False).name.head(7)))
