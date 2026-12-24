# Replaying the Unusual Whales full option tape

Two scripts let the engine run on real OPRA print-level tape from Unusual
Whales' public bucket, with no paid feed and no synthetic data:

- `scripts/uw-tape-ingest.py` — parquet → NDJSON tape rows
- `scripts/uw-replay-run.mjs` — NDJSON tape → live-mode engine → flight recorder

## 1. Ingest

```sh
curl -s -o uw.parquet \
  "https://storage.googleapis.com/uwassets/<YYYY-MM-DD>-option_trades.parquet"
python3 scripts/uw-tape-ingest.py uw.parquet tape.ndjson --market-hours-only
```

Each output row is one real print: timestamp, OCC contract, price, size,
exchange participant, OPRA sale condition (mapped to the engine's
`NormalizedCondition` vocabulary), NBBO at the print, underlying spot, open
interest. Rows with a zero price/size or a missing contract are dropped and
counted.

Flags: `--max-rows N`, `--underlyings SPY,QQQ`, `--skip-cancel`,
`--market-hours-only`, `--seq-start N`.

## 2. Replay

```sh
node scripts/uw-replay-run.mjs tape.ndjson recorder.db
```

The runner calls `runEngine` in live mode: normalize → classify
(sweep/block/split) → score with historical baselines → flight recorder
(ticks + events) → alerts.

**Retention matters.** `runEngine`'s last step calls `store.prune()` and the
defaults (`ticksRetentionDays` 7 / `eventsRetentionDays` 90) delete every row a
historical replay just wrote, because the replay's wall clock is now. The
runner therefore resolves config with `ticksRetentionDays: 4000,
eventsRetentionDays: 4000`. Without that override the run reports ticks
processed but leaves `ticks_raw` and `events` empty.

## 3. Audit

```sh
whale audit --db recorder.db --horizon 1h
```

`audit` reports, per score bucket, how often the underlying moved in the
event's direction over the horizon, against the base rate for the same window.
It excludes events with a mid/missing side or no forward price and reports the
exclusions.

### Reference run (2025-12-05, one session)

| | |
|---|---|
| prints | 8,808,606 |
| events | 129,325 |
| underlyings with events | 1,559 |
| ticks dropped | 0 |
| runtime | ~75 min |

Audit 1h: 78,551 events with an outcome (excluded 33,115 mid, 684 unknown
side, 16,975 no price data), base rate 49.0% aligned, median forward return
−0.028%. Score buckets 60–70 → 49.0%, 70–80 → 49.2%, 80–90 → 48.4%,
90–100 → 49.8%. The 15m and EOD horizons are equally flat: on this single
session the score has no measurable directional edge. That is the audit
speaking, not a claim.
