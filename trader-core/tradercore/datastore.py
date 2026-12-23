"""Phase 2A: historical market data stored as Parquet, one file per
dataset / schema / symbol / day, each with a manifest that says where the data
came from and a SHA-256 of the file, so a damaged or swapped file is refused.

Layout (under trader/data/parquet/, which is never committed):

    <dataset>/<schema>/<symbol>/<YYYY>/<YYYY-MM-DD>.parquet
    <dataset>/<schema>/<symbol>/<YYYY>/<YYYY-MM-DD>.manifest.json

Prices are stored as decimal128(19, 9): Databento's own 1e-9 fixed point, so
nothing is rounded. Times are int64 nanoseconds since the epoch (UTC).

Parquet needs the optional `pyarrow` package (the rest of tradercore uses only
the standard library). Without it every call raises StoreError saying so;
nothing falls back to another format silently.

Only data labelled "historical" (or "recorded") with a source is stored in the
main tree. Synthetic data, for software tests only, goes under `_synthetic/`
and is read back still labelled synthetic.
"""

import datetime
import hashlib
import json
import os
from decimal import Decimal

from . import safety as F

PRICE_TYPE = (19, 9)
INT_COLUMNS = ("ts_event", "ts_recv", "rtype", "publisher_id", "instrument_id", "volume", "size", "sequence",
               "bid_sz_00", "ask_sz_00", "flags", "depth", "channel_id")
PRICE_COLUMNS = ("open", "high", "low", "close", "price", "bid_px_00", "ask_px_00")
ACCEPTED = ("historical", "recorded")


class StoreError(Exception):
    pass


def available():
    try:
        import pyarrow  # noqa: F401
        import pyarrow.parquet  # noqa: F401
        return True
    except ImportError:
        return False


def _pa():
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError:
        raise StoreError("Parquet needs the optional package pyarrow (pip install pyarrow); nothing was written")
    return pa, pq


def _safe(part, what):
    s = str(part)
    if not s or "/" in s or "\\" in s or s.startswith(".") or ".." in s or s in ("_quarantine", "_synthetic"):
        raise StoreError("bad %s %r" % (what, part))
    return s


def path_for(root, dataset, schema, symbol, day, synthetic=False):
    d = day if isinstance(day, datetime.date) else datetime.date.fromisoformat(str(day))
    base = os.path.join(root, "_synthetic") if synthetic else root
    folder = os.path.join(base, _safe(dataset, "dataset"), _safe(schema, "schema"), _safe(symbol, "symbol"),
                          "%04d" % d.year)
    return os.path.join(folder, d.isoformat() + ".parquet")


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _columns(records):
    cols = []
    for r in records:
        for k in r:
            if k not in cols:
                cols.append(k)
    return cols


def write(root, dataset, schema, symbol, day, records, provenance):
    """Writes one day. Refuses unlabelled data, overwriting, and mixed days."""
    pa, pq = _pa()
    prov = dict(provenance or {})
    kind = prov.get("kind")
    synthetic = kind == "synthetic"
    if not synthetic and kind not in ACCEPTED:
        raise StoreError("data kind %r is not stored (historical, recorded, or synthetic for tests)" % kind)
    if not prov.get("source"):
        raise StoreError("no source: stored data must say where it came from")
    if not records:
        raise StoreError("no records")
    path = path_for(root, dataset, schema, symbol, day, synthetic)
    if os.path.exists(path):
        raise StoreError("%s exists; stored days are never overwritten (delete it by hand to replace it)" % path)
    arrays, names = [], []
    for c in _columns(records):
        vals = [r.get(c) for r in records]
        if c in PRICE_COLUMNS:
            typ = pa.decimal128(*PRICE_TYPE)
            vals = [None if v is None else Decimal(v) for v in vals]
        elif c in INT_COLUMNS:
            typ = pa.int64()
        else:
            typ = pa.string()
            vals = [None if v is None else str(v) for v in vals]
        arrays.append(pa.array(vals, type=typ))
        names.append(c)
    table = pa.Table.from_arrays(arrays, names=names)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    pq.write_table(table, tmp)
    os.replace(tmp, path)
    manifest = {"schema": "tradercore.parquet/1", "dataset": dataset, "data_schema": schema, "symbol": symbol,
                "day": str(day), "records": len(records), "columns": names, "sha256": _sha(path),
                "provenance": prov}
    F.atomic_write_json(path[:-len(".parquet")] + ".manifest.json", manifest)
    return path


QUARANTINE = "_quarantine"


def in_quarantine(path):
    return QUARANTINE in os.path.normpath(os.path.abspath(path)).split(os.sep)


def quarantine(root, src_path, reason, report=None, provenance=None, now_iso=None):
    """Phase 2A.1: put a rejected input file aside, byte for byte, with the
    reason and the quality report. Nothing is converted, fixed or filled; no
    tool reads from the quarantine (read() refuses it, days() never lists it).
    Needs no pyarrow. Returns the quarantined path."""
    if not (reason or "").strip():
        raise StoreError("a quarantine needs a reason")
    sha = _sha(src_path)
    day = (now_iso or datetime.datetime.now(datetime.timezone.utc).isoformat())[:10]
    folder = os.path.join(root, QUARANTINE, day)
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, "%s_%s" % (sha[:16], os.path.basename(src_path)))
    if not os.path.exists(dest):
        tmp = dest + ".tmp"
        with open(src_path, "rb") as a, open(tmp, "wb") as b:
            for chunk in iter(lambda: a.read(1 << 16), b""):
                b.write(chunk)
        os.replace(tmp, dest)
    F.atomic_write_json(dest + ".quarantine.json",
                        {"schema": "tradercore.quarantine/1", "source_file": os.path.basename(src_path),
                         "sha256": sha, "reason": reason, "quarantined_at": now_iso, "provenance": provenance,
                         "report": report})
    return dest


def quarantined(root):
    base = os.path.join(root, QUARANTINE)
    out = []
    if os.path.isdir(base):
        for day in sorted(os.listdir(base)):
            for name in sorted(os.listdir(os.path.join(base, day))):
                if name.endswith(".quarantine.json"):
                    out.append(os.path.join(base, day, name))
    return out


def read(path):
    """-> (records, manifest). Refuses a file whose hash or count does not
    match, and anything in the quarantine."""
    if in_quarantine(path):
        raise StoreError("%s is quarantined: rejected data is never read" % path)
    pa, pq = _pa()
    mpath = path[:-len(".parquet")] + ".manifest.json"
    if not os.path.exists(mpath):
        raise StoreError("no manifest for %s: unverifiable data is not read" % path)
    with open(mpath) as fh:
        manifest = json.load(fh)
    if _sha(path) != manifest.get("sha256"):
        raise StoreError("%s does not match its manifest hash: damaged or replaced" % path)
    rows = pq.read_table(path).to_pylist()
    if len(rows) != manifest.get("records"):
        raise StoreError("%s holds %d records, the manifest says %s" % (path, len(rows), manifest.get("records")))
    return rows, manifest


def days(root, dataset, schema, symbol, synthetic=False):
    base = os.path.join(os.path.join(root, "_synthetic") if synthetic else root, dataset, schema, symbol)
    out = []
    if not os.path.isdir(base):
        return out
    for year in sorted(os.listdir(base)):
        for name in sorted(os.listdir(os.path.join(base, year))):
            if name.endswith(".parquet"):
                out.append(os.path.join(base, year, name))
    return out
