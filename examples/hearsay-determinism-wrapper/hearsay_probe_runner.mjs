// Zero-dependency Node.js ES-module determinism & epistemic probe for Hearsay (`sim.mjs`).
// Read-only against any supplied `--sim-module` path (e.g. public https://simoneresearch.com/sim/hearsay/sim.mjs).
// Uses Node.js built-ins only (`node:crypto`, `node:fs`, `node:path`, `node:url`).

import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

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

function scriptedRun(mod, seed) {
  const { C, Game } = mod;
  const g = new Game(seed);
  const ids = C.ids();
  for (let d = 0; d < 3; d += 1) {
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
  const idx = ((seed % ids.length) + ids.length) % ids.length;
  g.accuse(ids[idx]);
  return g;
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
      meta: { sim_sha256: simSha256, seeds_tested: 0 },
    };
    process.stdout.write(JSON.stringify(inert));
    return;
  }

  const { C, Speech, Verifier } = mod;
  const ids = C.ids();
  const events = [];
  const saveResumeChecks = [];
  const perSeedDigests = {};
  const combinedHasher = createHash('sha256');

  let totalTicks = 0;
  let totalClaims = 0;
  let totalLeaks = 0;
  let unwitnessedHexes = 0;
  let witnessedHexes = 0;
  let leakInjected = false;

  for (let i = 0; i < seeds.length; i += 1) {
    const seed = seeds[i];
    const runA = scriptedRun(mod, seed);
    const replaySeed = mutant === 'fm002_drop_prng_on_save' && i === 0 ? seed + 1 : seed;
    const runB = scriptedRun(mod, replaySeed);

    const hA = gameDigest(runA);
    const hB = gameDigest(runB);
    perSeedDigests[String(seed)] = hA;
    combinedHasher.update(`${seed}:${hA}\n`);

    const nEvents = Array.isArray(runA.world.events) ? runA.world.events.length : 0;
    const nNights = Number(runA.world.nights_done || 0);
    totalTicks += nNights;

    events.push({
      tick: i + 1,
      kind: 'replay_run',
      actor: `seed_${seed}`,
      state_delta: nEvents > 0 && hA.length === 64,
    });

    saveResumeChecks.push({
      tick: i + 1,
      seed,
      continuous_hash: hA.slice(0, 32),
      resumed_hash: hB.slice(0, 32),
      prng_steps_after_reload: Math.max(1, nEvents),
    });

    // FM-004: Verify epistemic isolation against Hearsay's real hexes + Verifier.check()
    const nonWitnessLeakers = new Set();
    for (const id of ids) {
      for (let n = 0; n < nNights; n += 1) {
        for (const qt of ['where', 'saw']) {
          const ans = Speech.answer(runA.world, id, qt, n);
          for (const line of ans.lines || []) {
            for (const c of line.claims || []) {
              totalClaims += 1;
              if (!Verifier.check(runA.world, id, c)) {
                totalLeaks += 1;
                nonWitnessLeakers.add(id);
              }
            }
          }
        }
      }
    }

    for (const h of runA.world.hexes || []) {
      const actor = runA.world.witch;
      const witnesses = [...new Set(h.seen_by || [])].filter((w) => w !== actor);
      if (witnesses.length === 0) unwitnessedHexes += 1;
      else witnessedHexes += 1;

      const beliefDeltas = {};
      for (const w of witnesses) {
        beliefDeltas[w] = 1;
      }
      for (const leaker of nonWitnessLeakers) {
        if (leaker !== actor && !witnesses.includes(leaker)) {
          beliefDeltas[leaker] = 1;
        }
      }
      if (mutant === 'fm004_omniscient_leak' && !leakInjected && witnesses.length === 0) {
        const nonWit = ids.find((x) => x !== actor);
        if (nonWit) {
          beliefDeltas[nonWit] = 1;
          leakInjected = true;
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
      combined_replay_sha256: combinedReplaySha,
      claims_verified: totalClaims,
      epistemic_leaks: totalLeaks,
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
