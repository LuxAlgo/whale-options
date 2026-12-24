#!/usr/bin/env python3
"""Convert a real Unusual Whales full-tape parquet file into whale-options NDJSON tape rows.

Every row is a real OPRA option print (executed_at, price, size, exchange,
sale condition, NBBO at print, underlying spot, open interest) as published by
Unusual Whales in their sample/daily full-tape parquet.

Output: one JSON object per line, the TapeRow shape the whale ReplayFeed reads:
  {seq, ts, underlying, contract, price, size, exchange, conditions[], nbbo, spot, oi}

Contract symbols are the vendor's OCC ids (`SPY251218C00687000`) which the
engine's parseOcc accepts directly.
"""
import argparse
import json
import sys

import pyarrow.parquet as pq

# OPRA / Unusual Whales `upstream_condition_detail` -> whale NormalizedCondition
# vocabulary. Values come from the vendor's own tape and mirror the OPRA PILLAR
# sale-condition codes the engine's Massive adapter maps (MASSIVE_CONDITIONS).
CONDITION = {
    "auto": "auto",
    "isoi": "iso",
    "slan": "auction",       # Single Leg Auction Non ISO
    "slai": "auction",       # Single Leg Auction ISO
    "slcn": "cross",
    "slci": "cross",
    "slft": "floor",
    "mlet": "spread-leg",    # Multi Leg auto-electronic
    "mlat": "spread-leg",    # Multi Leg Auction
    "mlct": "spread-leg",    # Multi Leg Cross
    "mlft": "spread-leg",    # Multi Leg Floor
    "mesl": "spread-leg",    # Multi Leg vs single leg(s)
    "masl": "spread-leg",
    "mfsl": "spread-leg",
    "tlat": "spread-leg-equity",
    "tlet": "spread-leg-equity",
    "tlct": "spread-leg-equity",
    "tlft": "spread-leg-equity",
    "tesl": "spread-leg-equity",
    "tasl": "spread-leg-equity",
    "tfsl": "spread-leg-equity",
    "cbmo": "spread-leg",
    "mctp": "cross",         # Multilateral Compression Trade
    "reop": "reopening",
    "opnl": "late",
    "late": "late",
    "oseq": "out-of-sequence",
    "canc": "cancel",
    "cncl": "cancel",
    "cnco": "cancel",
    "cnol": "cancel",
    "exht": "late",          # Extended hours trade
}

# The tape's `exchange` column is an OPRA participant code (XCBO, ARCO, ...);
# whale's sweep detection only needs distinct venue identity, and their own
# Massive adapter passes a single letter. Keep the vendor code verbatim —
# distinct venues stay distinct.
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("parquet")
    ap.add_argument("out")
    ap.add_argument("--max-rows", type=int, default=0,
                    help="stop after this many rows (0 = all)")
    ap.add_argument("--underlyings", default="",
                    help="comma separated underlyings to keep (default all)")
    ap.add_argument("--skip-cancel", action="store_true",
                    help="drop vendor-canceled prints")
    ap.add_argument("--market-hours-only", action="store_true",
                    help="keep only 09:30-16:00 ET prints (UTC 14:30-21:00)")
    ap.add_argument("--seq-start", type=int, default=0)
    args = ap.parse_args()

    keep = [s.strip().upper() for s in args.underlyings.split(",") if s.strip()]
    pf = pq.ParquetFile(args.parquet)
    out = open(args.out, "w")
    seq = args.seq_start
    written = 0
    dropped = 0
    cols = [
        "executed_at", "underlying_symbol", "option_chain_id", "price", "size",
        "exchange", "upstream_condition_detail", "nbbo_bid", "nbbo_ask",
        "underlying_price", "open_interest", "canceled", "report_flags",
    ]
    # Row groups are time-descending within a day; reverse to time order.
    groups = list(range(pf.metadata.num_row_groups))
    groups.reverse()
    for gi in groups:
        t = pf.read_row_group(gi, columns=cols)
        d = t.to_pydict()
        rows = zip(*(d[c] for c in cols))
        for (at, und, chain, price, size, exch, cond, bid, ask, spot,
             oi, canceled, flags) in rows:
            if keep and und not in keep:
                continue
            if args.skip_cancel and canceled:
                continue
            if at is None or price is None or size is None or chain is None:
                dropped += 1
                continue
            if args.market_hours_only:
                # executed_at is naive UTC in the vendor's file; US session is
                # 14:30-21:00 UTC (EST) / 13:30-20:00 (EDT). Same-day scan below.
                hh = at.hour * 60 + at.minute
                if not (13 * 60 + 30 <= hh <= 21 * 60 + 5):
                    continue
            if price <= 0 or size <= 0:
                dropped += 1
                continue
            conditions = []
            code = (cond or "").strip().lower()
            if code:
                conditions.append(CONDITION.get(code, "unknown"))
            if canceled:
                conditions.append("cancel")
            if flags and "intermarket_sweep" in flags:
                conditions.append("iso")
            if flags and "cross_trade" in flags and "spread-leg" not in conditions:
                conditions.append("cross")
            now_ms = int(at.timestamp() * 1000)
            row = {
                "seq": seq,
                "ts": now_ms,
                "underlying": und,
                "contract": chain,
                "price": float(price),
                "size": int(size),
                "exchange": exch or "?",
                "conditions": conditions,
                "nbbo": {"bid": float(bid), "ask": float(ask)} if bid is not None and ask is not None else None,
                "spot": float(spot) if spot is not None else None,
                "oi": int(oi) if oi is not None else None,
            }
            out.write(json.dumps(row) + "\n")
            seq += 1
            written += 1
            if args.max_rows and written >= args.max_rows:
                out.close()
                print(f"wrote {written} rows (seq up to {seq - 1}), dropped {dropped}", file=sys.stderr)
                return 0
    out.close()
    print(f"wrote {written} rows (seq up to {seq - 1}), dropped {dropped}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
