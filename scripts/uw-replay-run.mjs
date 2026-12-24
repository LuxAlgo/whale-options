#!/usr/bin/env node
/*
  Replay a real Unusual Whales full-tape NDJSON file through the whale engine
  in *live* mode: every print is normalized, classified, scored with baselines,
  persisted to the flight recorder (ticks + events), and alerts fire exactly as
  they would against a vendor feed. Nothing here is synthetic: the tape rows
  come from uw-tape-ingest.py (OPRA prints, NBBO, spot, OI as published by UW).

  Usage:
    node scripts/uw-replay-run.mjs <tape.ndjson> <db.sqlite> [--limit N]

  Then:
    node packages/cli/dist/index.js audit --db <db.sqlite> --horizon 1h
    node packages/cli/dist/index.js audit --db <db.sqlite> --horizon 1d
*/
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import * as core from "../packages/core/dist/index.js";

const args = process.argv.slice(2);
const tapePath = args[0];
const dbPath = args[1];
let limit = 0;
for (let i = 2; i < args.length; i++) {
  if (args[i] === "--limit") limit = Number(args[i + 1]);
}
if (!tapePath || !dbPath) {
  console.error("usage: node uw-replay-run.mjs <tape.ndjson> <db.sqlite> [--limit N]");
  process.exit(2);
}

// The whale tape retention defaults (ticks 7 days, events 90 days) prune
// everything a historical replay just wrote — the run's last step is prune().
// Retention must exceed the age of the recorded tape (2025-12-05).
const config = core.resolveConfig({
  store: { ticksRetentionDays: 4000, eventsRetentionDays: 4000 },
});
// Baselines never exist for a single recorded session — minBaselineDays 1
// still marks coldStart when baselineDays=0. Keep the default: the audit
// reports coldStart events honestly; the score math already renormalizes
// missing components.
const store = new core.SqliteFlightRecorder(resolve(dbPath));
const adapter = new core.ReplayFeed(resolve(tapePath));

let ticks = 0;
let events = 0;
const t0 = Date.now();

const reader = new core.ReplayFeed(resolve(tapePath));
// Live-mode run (not replayMode): persists ticks and events, dispatches alerts
// from config (none configured by default), hydrates baselines from the store.
let count = 0;
const skip = {
  async *subscribeOptionTrades(filter, signal) {
    for await (const raw of reader.subscribeOptionTrades(filter, signal)) {
      if (limit && ++count > limit) return;
      yield raw;
    }
  },
  getNbbo: (c) => reader.getNbbo(c),
  getChainSnapshot: (u) => reader.getChainSnapshot(u),
  normalizeCondition: (c) => reader.normalizeCondition(c),
  id: "replay",
  capabilities: () => reader.capabilities(),
};

const summary = await core.runEngine({
  config,
  adapter: skip,
  store,
  onTick: () => {
    ticks++;
  },
  onEvent: (e) => {
    events++;
    if (events <= 5) {
      console.log(
        `  ${new Date(e.ts).toISOString()} ${e.kind} ${e.side} ${e.underlying} ` +
          `${e.contract} x${e.size} @${e.price}  $${(e.premium || 0).toLocaleString()} ` +
          `score ${e.score?.total ?? "?"}`,
      );
    }
  },
});

store.close();
console.log(
  JSON.stringify(
    {
      tape: resolve(tapePath),
      db: resolve(dbPath),
      ticks,
      events,
      alertsMatched: summary.alertsMatched,
      droppedTicks: summary.droppedTicks,
      seconds: Math.round((Date.now() - t0) / 100) / 10,
    },
    null,
    2,
  ),
);
