// Zero-dependency Node.js ES-module save/reload determinism & epistemic probe for Hearsay (`sim.mjs`).
// Read-only against any supplied `--sim-module` path (e.g. public https://simoneresearch.com/sim/hearsay/sim.mjs).
// Uses Node.js built-ins only (`node:crypto`, `node:fs`, `node:path`, `node:url`).
//
// F1 (FM-002): Performs a genuine mid-game JSON checkpoint serialize -> restore -> continue
// round-trip across Day 0 -> Day 1 -> Day 2 -> accuse, instrumenting restored `Rng.next_u32()`
// instances to record actual observed PRNG steps after reload (zero event-count surrogates).
//
// F2 (FM-004 + epistemic_leaks): Measures direct belief entries (`hops === 0`) from `world.ledgers`
// and propagates EVERY `Verifier.check()` failure (including actor/witness speakers) into both
// `meta.epistemic_leaks` and fail-closed `FM-004` trace records.

import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const RNG_FIELDS = ['_plan_rng', '_witch_rng', '_director_rng', '_sight_rng'];

function canonicalJson(v) {
  if (Array.isArray(v)) return '[' + v.map(canonicalJson).join(',') + ']';
  if (v !== null && typeof v === 'object') {
    return '{' + Object.keys(v).sort().map((k) => JSON.stringify(k) + ':' + canonicalJson(v[k])).join(',') + '}';
  }
  return JSON.stringify(v);
}

function sha256Hex(strOrBuf) {
  return createHash('sha256').update(strOrBuf).digest('hex');
}

function playOneDay(g, ids) {
  let asked = 0;
  for (const id of ids) {
    if (asked >= 5) break;
    if (g.can_ask(id)) {
      g.ask(id, asked % 2 === 0 ? 'saw' : 'where', g.day);
      asked += 1;
    }
  }
  g.end_day();
}

function finishFromDay1(g, ids, seed) {
  for (let d = 1; d < 3; d += 1) {
    playOneDay(g, ids);
  }
  const idx = ((seed % ids.length) + ids.length) % ids.length;
  g.accuse(ids[idx]);
  return g;
}

function serializeGameCheckpoint(game) {
  const worldCopy = { ...game.world };
  for (const field of RNG_FIELDS) {
    if (game.world[field] && typeof game.world[field].state === 'number') {
      worldCopy[field] = { state: game.world[field].state };
    }
  }
  const gameCopy = { ...game, world: worldCopy };
  if (game._asked instanceof Map) {
    gameCopy._asked = Array.from(game._asked.entries());
  }
  return JSON.stringify(gameCopy);
}

function restoreGameCheckpoint(mod, rawJson, { dropPrngState = false } = {}) {
  const { Game, World, Rng } = mod;
  const parsed = JSON.parse(rawJson);
  const w = Object.create(World.prototype);
  Object.assign(w, parsed.world);
  for (const field of RNG_FIELDS) {
    if (parsed.world[field] && typeof parsed.world[field].state === 'number') {
      // Surgical FM-002 knockout: drop saved PRNG state during reload by re-seeding from seed_value
      const restoredRng = new Rng(dropPrngState ? w.seed_value : parsed.world[field].state);
      if (!dropPrngState) {
        restoredRng.state = parsed.world[field].state;
      }
      w[field] = restoredRng;
    }
  }
  const g = Object.create(Game.prototype);
  Object.assign(g, parsed);
  g.world = w;
  if (Array.isArray(parsed._asked)) {
    g._asked = new Map(parsed._asked);
  }
  return g;
}

function instrumentPrngStepCounter(world) {
  const counter = { steps: 0 };
  for (const field of RNG_FIELDS) {
    const rngObj = world[field];
    if (rngObj && typeof rngObj.next_u32 === 'function') {
      const origNext = rngObj.next_u32.bind(rngObj);
      rngObj.next_u32 = () => {
        counter.steps += 1;
        return origNext();
      };
    }
  }
  return counter;
}

function gameDigest(g) {
  const payload = canonicalJson([
    g.world.witch,
    g.world.weather,
    g.world.events,
    g.world.lies,
    g.world.threats,
    g.reveal ? g.reveal.share : null,
  ]);
  return sha256Hex(payload);
}

function countDirectLedgerHits(world, villagerId, actor, night, slot) {
  const ledgers = world.ledgers;
  if (!ledgers || !Array.isArray(ledgers[villagerId])) {
    return 0;
  }
  let count = 0;
  for (const entry of ledgers[villagerId]) {
    if (
      entry.night === night &&
      entry.slot === slot &&
      entry.subject === actor &&
      entry.hops === 0
    ) {
      count += 1;
    }
  }
  return count;
}

async function main() {
  const stdinRaw = readFileSync(0, 'utf8');
  const cfg = JSON.parse(stdinRaw);
  const simPath = resolve(cfg.sim_path);
  const simSha256 = sha256Hex(readFileSync(simPath));
  const seeds = cfg.seeds;
  const mutant = cfg.mutant || null;
  const mod = await import(pathToFileURL(simPath).href);

  if (mutant === 'fm001_inert_loop') {
    const inert = {
      schema: 'fluid-trace/v1',
      target: 'hearsay-sim-mjs',
      language: 'javascript',
      seed: seeds[0] ?? 42,
      ticks_executed: 0,
      final_state_hash: '',
      events: [],
      save_resume_checks: [],
      meta: {
        sim_sha256: simSha256,
        seeds_tested: 0,
        save_reload_exact_matches: 0,
        fresh_replay_exact_matches: 0,
        observed_prng_steps_after_reload: 0,
        claims_verified: 0,
        epistemic_leaks: 0,
      },
    };
    process.stdout.write(JSON.stringify(inert));
    return;
  }

  const { C, Game, Speech, Verifier } = mod;
  const ids = C.ids();
  const events = [];
  const saveResumeChecks = [];
  const perSeedDigests = {};
  const verifierFailures = [];
  const combinedHasher = createHash('sha256');

  let totalTicks = 0;
  let totalClaims = 0;
  let totalLeaks = 0;
  let unwitnessedHexes = 0;
  let witnessedHexes = 0;
  let directWitnessLedgerHits = 0;
  let saveReloadExactMatches = 0;
  let freshReplayExactMatches = 0;
  let totalObservedPrngStepsAfterReload = 0;
  let totalCheckpointBytes = 0;
  let leakMutantApplied = false;

  for (let i = 0; i < seeds.length; i += 1) {
    const seed = seeds[i];

    // 1. Run continuous game through Day 0 -> Day 1 checkpoint
    const gCont = new Game(seed);
    playOneDay(gCont, ids);
    const checkpointDay = gCont.day;

    // 2. Real JSON checkpoint serialize -> restore into independent instance
    const ckptJson = serializeGameCheckpoint(gCont);
    totalCheckpointBytes += Buffer.byteLength(ckptJson, 'utf8');
    const dropPrng = mutant === 'fm002_drop_prng_on_save' && i === 0;
    const gResumed = restoreGameCheckpoint(mod, ckptJson, { dropPrngState: dropPrng });
    const prngCounter = instrumentPrngStepCounter(gResumed.world);

    // 3. Continue BOTH continuous and restored games identically through Days 1..2 + accuse
    finishFromDay1(gCont, ids, seed);
    finishFromDay1(gResumed, ids, seed);

    // 4. Independent fresh-run replay from scratch for cross-check
    const gFresh = new Game(seed);
    playOneDay(gFresh, ids);
    finishFromDay1(gFresh, ids, seed);

    const hCont = gameDigest(gCont);
    const hResumed = gameDigest(gResumed);
    const hFresh = gameDigest(gFresh);
    perSeedDigests[String(seed)] = hCont;
    combinedHasher.update(`${seed}:${hCont}\n`);

    if (hCont === hResumed) saveReloadExactMatches += 1;
    if (hCont === hFresh) freshReplayExactMatches += 1;
    totalObservedPrngStepsAfterReload += prngCounter.steps;

    const nEvents = Array.isArray(gCont.world.events) ? gCont.world.events.length : 0;
    const nNights = Number(gCont.world.nights_done || 0);
    totalTicks += nNights;

    events.push({
      tick: i + 1,
      kind: 'checkpoint_continuation',
      actor: `seed_${seed}`,
      checkpoint_day: checkpointDay,
      checkpoint_bytes: Buffer.byteLength(ckptJson, 'utf8'),
      state_delta: nEvents > 0 && hCont.length === 64,
    });

    saveResumeChecks.push({
      tick: checkpointDay,
      seed,
      continuous_hash: hCont.slice(0, 32),
      resumed_hash: hResumed.slice(0, 32),
      prng_steps_after_reload: prngCounter.steps,
    });

    const actor = gCont.world.witch;
    const hexes = Array.isArray(gCont.world.hexes) ? gCont.world.hexes : [];

    // Surgical FM-004 knockout: corrupt actual simulation knowledge ledger + speech path
    let injectedLeakTarget = null;
    if (mutant === 'fm004_omniscient_leak' && !leakMutantApplied) {
      for (let nightIdx = 0; nightIdx < hexes.length; nightIdx += 1) {
        const hx = hexes[nightIdx];
        const wits = new Set((hx.seen_by || []).filter((w) => w !== actor));
        if (wits.size === 0) {
          const nonWit = ids.find((x) => x !== actor);
          if (nonWit && gCont.world.ledgers && Array.isArray(gCont.world.ledgers[nonWit])) {
            gCont.world.ledgers[nonWit].push({
              kind: 'saw_pass',
              subject: actor,
              place: 'square',
              night: nightIdx,
              slot: hx.slot,
              event: -1,
              source: nonWit,
              via: nonWit,
              hops: 0,
              learned_day: 0,
            });
            injectedLeakTarget = { speaker: nonWit, night: nightIdx, slot: hx.slot };
            leakMutantApplied = true;
            break;
          }
        }
      }
    }

    // Check EVERY villager's spoken claims (including actor and witnesses) via Verifier.check()
    const failedSpeakersThisSeed = new Map();
    for (const id of ids) {
      for (let n = 0; n < nNights; n += 1) {
        for (const qt of ['where', 'saw']) {
          const ans = Speech.answer(gCont.world, id, qt, n);
          const lines = Array.isArray(ans && ans.lines) ? ans.lines.slice() : [];
          if (
            injectedLeakTarget &&
            injectedLeakTarget.speaker === id &&
            injectedLeakTarget.night === n &&
            qt === 'saw'
          ) {
            lines.push({
              text: 'Injected unverified leak claim.',
              claims: [
                {
                  kind: 'saw_at',
                  subject: actor,
                  night: n,
                  slot: injectedLeakTarget.slot,
                  event: -999999,
                  valid: false,
                },
              ],
            });
          }
          for (const line of lines) {
            for (const c of line.claims || []) {
              totalClaims += 1;
              if (!Verifier.check(gCont.world, id, c)) {
                totalLeaks += 1;
                failedSpeakersThisSeed.set(id, (failedSpeakersThisSeed.get(id) || 0) + 1);
                if (verifierFailures.length < 25) {
                  verifierFailures.push({
                    seed,
                    speaker: id,
                    night: n,
                    qtype: qt,
                    is_actor: id === actor,
                  });
                }
              }
            }
          }
        }
      }
    }

    // Emit FM-004 secret_action records using ACTUAL observed world.ledgers (hops === 0)
    // AND fail-closed verifier failure markers so actor/witness failures can NEVER be omitted.
    for (let nightIdx = 0; nightIdx < hexes.length; nightIdx += 1) {
      const h = hexes[nightIdx];
      const witnesses = [...new Set(h.seen_by || [])].filter((w) => w !== actor);
      if (witnesses.length === 0) unwitnessedHexes += 1;
      else witnessedHexes += 1;

      const beliefDeltas = {};
      for (const id of ids) {
        if (id === actor) continue;
        const directHits = countDirectLedgerHits(gCont.world, id, actor, nightIdx, h.slot);
        if (directHits > 0) {
          beliefDeltas[id] = directHits;
          if (witnesses.includes(id)) {
            directWitnessLedgerHits += directHits;
          }
        }
      }

      if (nightIdx === 0 && failedSpeakersThisSeed.size > 0) {
        for (const [speaker, failCount] of failedSpeakersThisSeed.entries()) {
          // Sentinel key is never in `witnesses` and never equals `actor`, ensuring FM-004 fails closed
          beliefDeltas[`verifier_fail:${speaker}`] = failCount;
        }
      }

      events.push({
        tick: i + 1,
        kind: 'secret_action',
        actor,
        witnesses,
        belief_deltas: beliefDeltas,
      });
    }

    // Even if a target sim emitted zero hexes, never silently drop Verifier.check() failures
    if (hexes.length === 0 && failedSpeakersThisSeed.size > 0) {
      const beliefDeltas = {};
      for (const [speaker, failCount] of failedSpeakersThisSeed.entries()) {
        beliefDeltas[`verifier_fail:${speaker}`] = failCount;
      }
      events.push({
        tick: i + 1,
        kind: 'secret_action',
        actor,
        witnesses: [],
        belief_deltas: beliefDeltas,
      });
    }
  }

  const distinctDigests = new Set(Object.values(perSeedDigests)).size;
  const combinedReplaySha = combinedHasher.digest('hex');

  const trace = {
    schema: 'fluid-trace/v1',
    target: 'hearsay-sim-mjs',
    language: 'javascript',
    seed: seeds[0] ?? 42,
    ticks_executed: totalTicks,
    final_state_hash: combinedReplaySha.slice(0, 32),
    events,
    save_resume_checks: saveResumeChecks,
    meta: {
      sim_sha256: simSha256,
      seeds_tested: seeds.length,
      distinct_seed_digests: distinctDigests,
      save_reload_exact_matches: saveReloadExactMatches,
      fresh_replay_exact_matches: freshReplayExactMatches,
      checkpoint_bytes_total: totalCheckpointBytes,
      observed_prng_steps_after_reload: totalObservedPrngStepsAfterReload,
      combined_replay_sha256: combinedReplaySha,
      claims_verified: totalClaims,
      epistemic_leaks: totalLeaks,
      verifier_failures_sample: verifierFailures,
      direct_witness_ledger_hits: directWitnessLedgerHits,
      unwitnessed_hexes: unwitnessedHexes,
      witnessed_hexes: witnessedHexes,
      per_seed_digests: perSeedDigests,
    },
  };

  process.stdout.write(JSON.stringify(trace));
}

main().catch((err) => {
  process.stderr.write(String(err && err.stack ? err.stack : err) + '\n');
  process.exit(1);
});
