#!/usr/bin/env python3
"""Historical futures data for trader-contracts (Phase 2A): Databento GLBX.MDP3,
quality checks and Parquet storage. Simulation only; standard library, plus
the optional pyarrow for Parquet.

    python3 data.py plan                        # budgets for 6, 12, 24, 60 months: nothing is sent
    python3 data.py estimate --months 6         # metadata.get_cost (needs your key; not billed)
    python3 data.py condition --start 2026-06-01 --end 2026-12-21   # vendor data quality per day
    python3 data.py download ...                # refused while the authorized budget is 0 USD
    python3 data.py check --csv bars.csv --root MNQ [--quotes q.csv] [--condition c.json] [--peers p.csv]
    python3 data.py store --csv bars.csv --schema ohlcv-1m --symbol MNQ.v.0 --day 2026-12-18 --source "..."

The key comes from the environment variable DATABENTO_API_KEY, or the network
proxy adds it; it is never printed or written. The download budget lives in
trader/data/databento.json (authorized_budget_usd "0", downloads_enabled
false); with that file, every download is refused before anything is sent.
"""

import argparse
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "trader-core"))

from tradercore import databento as DB     # noqa: E402
from tradercore import dataquality as Q    # noqa: E402
from tradercore import datastore as DS     # noqa: E402
from tradercore import safety as F         # noqa: E402


class DataCliError(Exception):
    pass


def cfg_path(a):
    return os.path.join(a.root, "data", "databento.json")


def load_cfg(a):
    p = cfg_path(a)
    if not os.path.exists(p):
        return dict(DB.DEFAULT_CONFIG)
    return F.read_json(p)


def today(a):
    if a.today:
        return datetime.date.fromisoformat(a.today)
    return datetime.datetime.now(datetime.timezone.utc).date()


def cmd_init(a):
    p = cfg_path(a)
    if os.path.exists(p):
        print("%s exists, kept" % p)
        return 0
    os.makedirs(os.path.dirname(p), exist_ok=True)
    F.atomic_write_json(p, DB.DEFAULT_CONFIG)
    print("Wrote %s: authorized budget 0 USD, downloads disabled." % p)
    return 0


def _plan(a):
    months = [int(m) for m in (a.months or DB.MONTHS)]
    schemas = a.schema or list(DB.BUDGET_SCHEMAS)
    return DB.budget_plan(today(a), months, schemas, a.roots or DB.ROOTS, a.stype)


def _print_table(plan):
    table = DB.budget_table(plan)
    schemas = []
    for p in plan:
        if p["schema"] not in schemas:
            schemas.append(p["schema"])
    print("%-8s %s  total" % ("months", "  ".join("%-10s" % s for s in schemas)))
    for months in sorted(table):
        row = table[months]
        print("%-8s %s  %s" % (months, "  ".join("%-10s" % (row.get(s) or "pending") for s in schemas),
                                row["total"] or "pending"))


def cmd_plan(a):
    plan = _plan(a)
    if a.json:
        print(json.dumps(plan, indent=2))
        return 0
    first = plan[0]["request"]
    print("Databento %s, symbols %s (stype %s), end %s (exclusive). Nothing was sent."
          % (first["dataset"], first["symbols"], first["stype_in"], first["end"]))
    _print_table(plan)
    print("Costs are pending until metadata.get_cost answers with your key (python3 data.py estimate). "
          "get_cost is a metadata call and is not billed. Authorized download budget: %s USD."
          % load_cfg(a)["authorized_budget_usd"])
    return 0


def cmd_estimate(a):
    plan = _plan(a)
    try:
        client = DB.Client(auth_via_proxy=a.auth_via_proxy)
    except DB.Refused as e:
        raise DataCliError(str(e))
    quoted = client.quote_plan(plan)
    out = os.path.join(a.root, "data", "budget.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    F.atomic_write_json(out, {"quoted_on": datetime.datetime.now(datetime.timezone.utc).isoformat()[:19] + "Z",
                              "source": "databento metadata.get_cost", "plan": quoted})
    _print_table(quoted)
    print("Saved to %s. Nothing was downloaded." % out)
    return 0


def cmd_condition(a):
    try:
        client = DB.Client(auth_via_proxy=a.auth_via_proxy)
    except DB.Refused as e:
        raise DataCliError(str(e))
    rows = client.get_dataset_condition(a.start, a.end)
    bad = [r for r in rows if r.get("condition") != "available"]
    print(json.dumps({"days": len(rows), "not_available": bad}, indent=2))
    return 0


def cmd_download(a):
    guard = DB.DownloadGuard(load_cfg(a))
    try:
        guard.check(a.quoted_cost)
    except DB.Refused as e:
        raise DataCliError("download refused before anything was sent: %s" % e)
    raise DataCliError("downloads are not wired in Phase 2A; they start only in a later phase the user authorizes")


def _read_csv(path):
    with open(path) as fh:
        return DB.parse_csv(fh.read())


def cmd_check(a):
    bars = _read_csv(a.csv)
    ev = {}
    if a.quotes:
        ev["quote_minutes"] = set(Q._min_key(r["ts_event"]) for r in _read_csv(a.quotes))
    if a.peers:
        ev["peer_minutes"] = set(Q._min_key(r["ts_event"]) for r in _read_csv(a.peers))
    if a.condition:
        ev["condition"] = Q.condition_map(F.read_json(a.condition))
    rep = Q.check_bars(bars, root=a.root_symbol, evidence=ev, continuous=a.continuous)
    if a.json:
        print(json.dumps(rep, indent=2, default=str))
    else:
        print("verdict: %s (%d records)" % (rep["verdict"], len(bars)))
        for level in ("errors", "warnings"):
            for x in rep[level][:10]:
                print("  %s %s %s: %s" % (level[:-1], x["code"], x["at"] or "", x["message"]))
        for cls, n in sorted(rep["missing_minutes_by_class"].items()):
            print("  missing minutes, %s: %d" % (cls, n))
    return 0 if rep["verdict"] != "rejected" else 1


def cmd_store(a):
    bars = _read_csv(a.csv)
    rep = Q.check_bars(bars, root=a.root_symbol, continuous=a.continuous) if a.schema == "ohlcv-1m" else None
    if rep is not None and rep["verdict"] == "rejected":
        raise DataCliError("not stored: the quality check rejected the data (%s)" % ", ".join(sorted(rep["counts"])))
    prov = {"kind": a.kind, "source": a.source, "vendor": "databento", "dataset": DB.DATASET, "schema": a.schema,
            "quality": rep["verdict"] if rep else "not checked"}
    try:
        path = DS.write(os.path.join(a.root, "data", "parquet"), DB.DATASET, a.schema, a.symbol, a.day, bars, prov)
    except DS.StoreError as e:
        raise DataCliError(str(e))
    print("stored %d records: %s" % (len(bars), path))
    return 0


def build():
    ap = argparse.ArgumentParser(description="Databento historical data, quality checks, Parquet (simulation only).")
    ap.add_argument("--root", default="trader", help="state folder (default trader)")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("init")
    for name in ("plan", "estimate"):
        p = sub.add_parser(name)
        p.add_argument("--today", help="end date (exclusive), YYYY-MM-DD; default today UTC")
        p.add_argument("--months", nargs="*", type=int)
        p.add_argument("--schema", nargs="*", choices=sorted(DB.KNOWN_SCHEMAS))
        p.add_argument("--roots", nargs="*", choices=DB.ROOTS)
        p.add_argument("--stype", default="parent", choices=sorted(DB.STYPES))
        p.add_argument("--json", action="store_true")
        p.add_argument("--auth-via-proxy", action="store_true", help="the network proxy adds the key")
    p = sub.add_parser("condition")
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--auth-via-proxy", action="store_true")
    p = sub.add_parser("download")
    p.add_argument("--quoted-cost")
    for name in ("check", "store"):
        p = sub.add_parser(name)
        p.add_argument("--csv", required=True, help="a Databento CSV file (ohlcv-1m for check)")
        p.add_argument("--root-symbol", dest="root_symbol", choices=DB.ROOTS,
                       help="contract root, for the tick grid")
        p.add_argument("--continuous", action="store_true", help="a continuous series: report the rolls")
        if name == "check":
            p.add_argument("--quotes", help="mbp-1 / bbo CSV over the same time: proves quiet minutes")
            p.add_argument("--peers", help="bars of the other instruments: shows a feed-wide silence")
            p.add_argument("--condition", help="metadata.get_dataset_condition answer (JSON)")
            p.add_argument("--json", action="store_true")
        else:
            p.add_argument("--schema", required=True, choices=sorted(DB.KNOWN_SCHEMAS))
            p.add_argument("--symbol", required=True)
            p.add_argument("--day", required=True)
            p.add_argument("--source", required=True, help="where the file came from (request, date)")
            p.add_argument("--kind", default="historical", choices=["historical", "recorded", "synthetic"])
    return ap


def main(argv=None):
    a = build().parse_args(argv)
    if not a.cmd:
        build().print_help()
        return 2
    fn = {"init": cmd_init, "plan": cmd_plan, "estimate": cmd_estimate, "condition": cmd_condition,
          "download": cmd_download, "check": cmd_check, "store": cmd_store}[a.cmd]
    try:
        return fn(a)
    except (DataCliError, DB.DatabentoError, DS.StoreError) as e:
        print("error: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
