// Minimal standalone Node.js ESM emitter for `fluid-seal check --adapter ... --knockout` (zero deps).
import { createHash } from "node:crypto";

const argv = process.argv.slice(2);
const getArg = (flag, fallback = "") => {
  const i = argv.indexOf(flag);
  return i >= 0 && i + 1 < argv.length ? argv[i + 1] : fallback;
};

const seed = Number(getArg("--seed", "42")) || 42;
const mutant = getArg("--mutant", "");
const contHash = createHash("sha256").update(`node-demo:${seed}`).digest("hex").slice(0, 16);
const resumedHash = mutant === "fm002_drop_prng_on_save" ? "drifted000000000" : contHash;

const trace = {
  schema: "fluid-trace/v1",
  target: "fluid-seal-example-node",
  language: "javascript",
  seed,
  ticks_executed: mutant === "fm001_inert_loop" ? 0 : 20,
  final_state_hash: contHash,
  save_resume_checks: [
    { tick: 7, continuous_hash: contHash, resumed_hash: resumedHash, prng_steps_after_reload: 13 },
  ],
  work_counters: {
    actors: 12,
    los_checks_per_tick: mutant === "fm006_unwired_spatial_hash" ? 180 : 28,
    baseline_max_los_checks: 100,
    spatial_index_hits: mutant === "fm006_unwired_spatial_hash" ? 0 : 12,
  },
  events: [
    { tick: 1, kind: "action", actor: "sim", state_delta: mutant !== "fm001_inert_loop" },
    { tick: 2, kind: "conflict_resolution", conflict_id: "c1", resolved: true, query_view_active: mutant === "fm003_split_read_model_drift", state_delta: true },
    { tick: 3, kind: "stat_roundtrip", actor: "a0", stat: "primary", base_value: 90.0, clamped_peak: 100.0, after_remove: 90.0, state_delta: true },
    { tick: 4, kind: "secret_action", actor: "a0", witnesses: [], belief_deltas: mutant === "fm004_omniscient_leak" ? { a1: 1.0 } : {}, state_delta: true },
    { tick: 5, kind: "secret_action", actor: "a0", witnesses: ["a1"], belief_deltas: { a1: 1.0 }, state_delta: true },
    { tick: 6, kind: "lease_acquire", resource: "stove", actor: "a0", ttl: 5, granted: true, state_delta: true },
    { tick: 7, kind: "lease_acquire", resource: "stove", actor: "a1", ttl: 5, granted: mutant === "fm005_drop_lease_exclusivity", state_delta: false },
    { tick: 12, kind: "lease_expire", resource: "stove", actor: "a0" },
    { tick: 13, kind: "clue_pickup", actor: "a0", clue_id: "ash_1", clue_count_after: 1, state_delta: true },
    { tick: 14, kind: "clue_pickup", actor: "a0", clue_id: "ash_1", clue_count_after: mutant === "fm007_repeatable_clue_exploit" ? 2 : 1, state_delta: false },
    { tick: 15, kind: "reaction_cascade", max_allowed_depth: 8, observed_depth: 8, terminated: true, state_delta: true },
    { tick: 16, kind: "social_stimulus", actor: "a0", stimulus: "greet", delta: 10.0, state_delta: true },
    { tick: 17, kind: "social_stimulus", actor: "a0", stimulus: "greet", delta: 5.0, state_delta: true },
  ],
  end_active_leases: 0,
};

process.stdout.write(JSON.stringify(trace) + "\n");
