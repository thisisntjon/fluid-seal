#!/usr/bin/env node
/**
 * Regional Airport Gate & Ground-Crew Simulation Worker (Node.js 20+ ESM, stdlib only).
 * Implements the Shared Domain Worker Protocol (ENGINE_API.md) over stdin/stdout JSON lines.
 */

import * as readline from "node:readline";
import { once } from "node:events";

const GRID_MIN = 0.0;
const GRID_MAX = 200.0;
const GRID_MID = 100.0;
const STAT_MIN = 0.0;
const STAT_MAX = 100.0;
const DEFAULT_PRIMARY_STAT = 90.0;
const MAX_CHAIN_HOPS = 8;

/**
 * Clamp a number into [min, max].
 */
function clamp(value, min, max) {
  if (value < min) return min;
  if (value > max) return max;
  return value;
}

/**
 * Round a floating-point number to 4 decimal places without negative zero.
 */
function round4(value) {
  const rounded = Math.round(value * 1e4) / 1e4;
  return rounded === 0 ? 0 : rounded;
}

/**
 * Lexicographical string comparator for deterministic sorting.
 */
function compareStrings(a, b) {
  return a < b ? -1 : a > b ? 1 : 0;
}

/**
 * Map a 2D coordinate on [0, 200] x [0, 200] to one of the 4 concourses (z0..z3).
 */
function zoneForCoords(x, y) {
  if (x < GRID_MID) {
    return y < GRID_MID ? "z0" : "z2";
  }
  return y < GRID_MID ? "z1" : "z3";
}

/**
 * Deterministic 32-bit PRNG (Mulberry32) with serializable integer state.
 */
class SeededRng {
  constructor(seed = 0) {
    this.state = (Number(seed) || 0) >>> 0;
  }

  next() {
    this.state = (this.state + 0x6d2b79f5) >>> 0;
    let t = Math.imul(this.state ^ (this.state >>> 15), 1 | this.state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  }
}

/**
 * Core airport simulation state and operations.
 */
class AirportSimulation {
  constructor() {
    this.initialized = false;
    this.tick = 0;
    this.rng = new SeededRng(0);
    this.actorOrder = [];
    this.actors = new Map();
    this.incidents = new Set();
    this.leases = new Map();
  }

  init(seed, actorCount) {
    const count = Math.max(0, Math.trunc(Number(actorCount) || 0));
    this.rng = new SeededRng(seed);
    this.tick = 0;
    this.actorOrder = [];
    this.actors = new Map();
    this.incidents = new Set();
    this.leases = new Map();

    for (let i = 0; i < count; i++) {
      const id = `a${i}`;
      const x = this.rng.next() * GRID_MAX;
      const y = this.rng.next() * GRID_MAX;
      const actor = {
        id,
        x,
        y,
        zone: zoneForCoords(x, y),
        baseStats: { primary: DEFAULT_PRIMARY_STAT },
        mods: { primary: new Map() },
        beliefs: new Map(),
        inspectedRecords: new Set(),
        signalCounts: new Map(),
      };
      this.actorOrder.push(id);
      this.actors.set(id, actor);
    }

    this.initialized = true;
    return { ok: true };
  }

  requireInit() {
    if (!this.initialized) {
      throw new Error("Simulation not initialized; call init first");
    }
  }

  getActor(id) {
    const actor = this.actors.get(id);
    if (!actor) {
      throw new Error(`Unknown actor: ${id}`);
    }
    return actor;
  }

  pruneExpiredLeases() {
    for (const [resource, lease] of this.leases.entries()) {
      if (lease.expires_at <= this.tick) {
        this.leases.delete(resource);
      }
    }
  }

  step(ticks) {
    this.requireInit();
    const steps = Math.trunc(Number(ticks));
    if (!Number.isFinite(steps) || steps < 0) {
      throw new Error(`Invalid ticks value: ${ticks}`);
    }

    for (let t = 0; t < steps; t++) {
      this.tick += 1;
      for (const id of this.actorOrder) {
        const actor = this.actors.get(id);
        const dx = (this.rng.next() - 0.5) * 10.0;
        const dy = (this.rng.next() - 0.5) * 10.0;
        actor.x = clamp(actor.x + dx, GRID_MIN, GRID_MAX);
        actor.y = clamp(actor.y + dy, GRID_MIN, GRID_MAX);
        actor.zone = zoneForCoords(actor.x, actor.y);
      }
      this.pruneExpiredLeases();
    }

    return { ok: true, tick: this.tick };
  }

  snapshot() {
    this.requireInit();
    const actorsData = this.actorOrder.map((id) => {
      const a = this.actors.get(id);
      const modsObj = {};
      for (const [statName, modMap] of Object.entries(a.mods)) {
        modsObj[statName] = Object.fromEntries(modMap.entries());
      }
      return {
        id: a.id,
        x: a.x,
        y: a.y,
        zone: a.zone,
        baseStats: { ...a.baseStats },
        mods: modsObj,
        beliefs: Object.fromEntries(a.beliefs.entries()),
        inspectedRecords: Array.from(a.inspectedRecords).sort(compareStrings),
        signalCounts: Object.fromEntries(a.signalCounts.entries()),
      };
    });

    const leasesData = Array.from(this.leases.values()).sort((a, b) =>
      compareStrings(a.resource, b.resource)
    );

    const payload = {
      version: 1,
      tick: this.tick,
      rngState: this.rng.state,
      actors: actorsData,
      incidents: Array.from(this.incidents).sort(compareStrings),
      leases: leasesData,
    };

    return { ok: true, blob: JSON.stringify(payload) };
  }

  restore(blob) {
    if (typeof blob !== "string") {
      throw new Error("restore requires a JSON string blob");
    }
    const data = JSON.parse(blob);
    if (!data || typeof data !== "object" || !Array.isArray(data.actors)) {
      throw new Error("Invalid snapshot blob");
    }

    const nextRng = new SeededRng(data.rngState ?? 0);
    nextRng.state = (Number(data.rngState) || 0) >>> 0;

    const nextOrder = [];
    const nextActors = new Map();
    for (const raw of data.actors) {
      const mods = {};
      for (const [statName, modObj] of Object.entries(raw.mods || {})) {
        mods[statName] = new Map(Object.entries(modObj || {}));
      }
      if (!mods.primary) {
        mods.primary = new Map();
      }
      const actor = {
        id: String(raw.id),
        x: Number(raw.x),
        y: Number(raw.y),
        zone: String(raw.zone),
        baseStats: { primary: DEFAULT_PRIMARY_STAT, ...(raw.baseStats || {}) },
        mods,
        beliefs: new Map(
          Object.entries(raw.beliefs || {}).map(([k, v]) => [k, Number(v)])
        ),
        inspectedRecords: new Set(raw.inspectedRecords || []),
        signalCounts: new Map(
          Object.entries(raw.signalCounts || {}).map(([k, v]) => [k, Number(v)])
        ),
      };
      nextOrder.push(actor.id);
      nextActors.set(actor.id, actor);
    }

    const nextIncidents = new Set((data.incidents || []).map(String));
    const nextLeases = new Map();
    for (const lease of data.leases || []) {
      nextLeases.set(String(lease.resource), {
        resource: String(lease.resource),
        actor: String(lease.actor),
        expires_at: Number(lease.expires_at),
      });
    }

    this.tick = Number(data.tick) || 0;
    this.rng = nextRng;
    this.actorOrder = nextOrder;
    this.actors = nextActors;
    this.incidents = nextIncidents;
    this.leases = nextLeases;
    this.initialized = true;

    return { ok: true };
  }

  computeStat(actor, stat) {
    const base =
      stat in actor.baseStats ? actor.baseStats[stat] : DEFAULT_PRIMARY_STAT;
    const modMap = actor.mods[stat];
    let total = base;
    if (modMap) {
      for (const delta of modMap.values()) {
        total += delta;
      }
    }
    return clamp(total, STAT_MIN, STAT_MAX);
  }

  stateSummary() {
    this.requireInit();
    this.pruneExpiredLeases();

    const actors = Array.from(this.actors.values())
      .sort((a, b) => compareStrings(a.id, b.id))
      .map((a) => ({
        id: a.id,
        x: round4(a.x),
        y: round4(a.y),
        zone: a.zone,
        primary: round4(this.computeStat(a, "primary")),
      }));

    const activeIncidents = Array.from(this.incidents).sort(compareStrings);
    const activeLeases = Array.from(this.leases.values())
      .sort((a, b) => compareStrings(a.resource, b.resource))
      .map((l) => ({
        resource: l.resource,
        actor: l.actor,
        expires_at: l.expires_at,
      }));

    return {
      ok: true,
      tick: this.tick,
      actors,
      active_incidents: activeIncidents,
      active_leases: activeLeases,
    };
  }

  openIncident(id) {
    this.requireInit();
    this.incidents.add(String(id));
    return { ok: true };
  }

  resolveIncident(id) {
    this.requireInit();
    this.incidents.delete(String(id));
    return { ok: true };
  }

  activeIncidents() {
    this.requireInit();
    return {
      ok: true,
      ids: Array.from(this.incidents).sort(compareStrings),
    };
  }

  applyMod(actorId, stat, modId, delta) {
    this.requireInit();
    const actor = this.getActor(actorId);
    const statKey = String(stat || "primary");
    if (!(statKey in actor.baseStats)) {
      actor.baseStats[statKey] = DEFAULT_PRIMARY_STAT;
    }
    if (!actor.mods[statKey]) {
      actor.mods[statKey] = new Map();
    }
    actor.mods[statKey].set(String(modId), Number(delta));
    return { ok: true, value: this.computeStat(actor, statKey) };
  }

  removeMod(actorId, stat, modId) {
    this.requireInit();
    const actor = this.getActor(actorId);
    const statKey = String(stat || "primary");
    if (actor.mods[statKey]) {
      actor.mods[statKey].delete(String(modId));
    }
    return { ok: true, value: this.computeStat(actor, statKey) };
  }

  getStat(actorId, stat) {
    this.requireInit();
    const actor = this.getActor(actorId);
    const statKey = String(stat || "primary");
    return { ok: true, value: this.computeStat(actor, statKey) };
  }

  privateAction(actorId, zone, _kind) {
    this.requireInit();
    this.getActor(actorId);
    const targetZone = String(zone);
    const witnesses = [];

    for (const other of this.actors.values()) {
      if (other.id !== actorId && other.zone === targetZone) {
        const prev = other.beliefs.get(actorId) ?? 0.0;
        other.beliefs.set(actorId, prev + 1.0);
        witnesses.push(other.id);
      }
    }

    witnesses.sort(compareStrings);
    return { ok: true, witnesses };
  }

  getBeliefs(actorId) {
    this.requireInit();
    const actor = this.getActor(actorId);
    const beliefs = {};
    const keys = Array.from(actor.beliefs.keys()).sort(compareStrings);
    for (const k of keys) {
      beliefs[k] = actor.beliefs.get(k);
    }
    return { ok: true, beliefs };
  }

  requestLease(actorId, resource, ttl) {
    this.requireInit();
    this.getActor(actorId);
    this.pruneExpiredLeases();

    const resKey = String(resource);
    const ttlTicks = Math.trunc(Number(ttl));
    if (!Number.isFinite(ttlTicks) || ttlTicks <= 0) {
      return { ok: true, granted: false };
    }

    const existing = this.leases.get(resKey);
    if (existing && existing.actor !== actorId) {
      return { ok: true, granted: false };
    }

    this.leases.set(resKey, {
      resource: resKey,
      actor: actorId,
      expires_at: this.tick + ttlTicks,
    });
    return { ok: true, granted: true };
  }

  activeLeases() {
    this.requireInit();
    this.pruneExpiredLeases();
    const leases = Array.from(this.leases.values())
      .sort((a, b) => compareStrings(a.resource, b.resource))
      .map((l) => ({
        resource: l.resource,
        actor: l.actor,
        expires_at: l.expires_at,
      }));
    return { ok: true, leases };
  }

  inspectRecord(actorId, recordId) {
    this.requireInit();
    const actor = this.getActor(actorId);
    actor.inspectedRecords.add(String(recordId));
    return { ok: true, count: actor.inspectedRecords.size };
  }

  triggerChain(startNode, links) {
    this.requireInit();
    const start = String(startNode);
    const adj = links && typeof links === "object" ? links : {};
    const visited = new Set([start]);
    const queue = [start];
    let head = 0;
    let hops = 0;

    while (head < queue.length && hops < MAX_CHAIN_HOPS) {
      const node = queue[head++];
      const nextNodes = Array.isArray(adj[node]) ? adj[node] : [];
      for (const rawNext of nextNodes) {
        if (hops >= MAX_CHAIN_HOPS) {
          break;
        }
        const next = String(rawNext);
        if (!visited.has(next)) {
          visited.add(next);
          queue.push(next);
          hops += 1;
        }
      }
    }

    return { ok: true, hops, terminated: true };
  }

  sendSignal(actorId, kind) {
    this.requireInit();
    const actor = this.getActor(actorId);
    const sigKind = String(kind || "routine_ping");
    const count = actor.signalCounts.get(sigKind) ?? 0;
    actor.signalCounts.set(sigKind, count + 1);
    const delta = 1.0 / (1.0 + count);
    return { ok: true, delta };
  }

  benchNearby(rounds, radius) {
    this.requireInit();
    const numRounds = Math.max(0, Math.trunc(Number(rounds) || 0));
    const r = Number(radius);
    if (!Number.isFinite(r) || r < 0 || numRounds === 0) {
      return { ok: true, pairs_found: 0 };
    }

    const n = this.actorOrder.length;
    if (n < 2) {
      return { ok: true, pairs_found: 0 };
    }

    const px = new Float64Array(n);
    const py = new Float64Array(n);
    for (let i = 0; i < n; i++) {
      const actor = this.actors.get(this.actorOrder[i]);
      px[i] = actor.x;
      py[i] = actor.y;
    }

    const r2 = r * r;
    const cellSize = r > 0 ? r * (1.0 + 1e-9) : 1.0;
    const invCell = 1.0 / cellSize;
    const gridDim = Math.floor(GRID_MAX * invCell) + 1;

    let totalPairs = 0;

    if (gridDim <= 512) {
      const cellCount = gridDim * gridDim;
      const heads = new Int32Array(cellCount);
      const next = new Int32Array(n);
      const cellX = new Int32Array(n);
      const cellY = new Int32Array(n);

      for (let round = 0; round < numRounds; round++) {
        heads.fill(-1);
        for (let i = 0; i < n; i++) {
          const cx = Math.floor(px[i] * invCell);
          const cy = Math.floor(py[i] * invCell);
          cellX[i] = cx;
          cellY[i] = cy;
          const idx = cy * gridDim + cx;
          next[i] = heads[idx];
          heads[idx] = i;
        }

        let roundPairs = 0;
        for (let cy = 0; cy < gridDim; cy++) {
          const rowBase = cy * gridDim;
          for (let cx = 0; cx < gridDim; cx++) {
            const idx = rowBase + cx;
            const headA = heads[idx];
            if (headA === -1) continue;

            // Pairs within the same cell
            for (let i = headA; i !== -1; i = next[i]) {
              const xi = px[i];
              const yi = py[i];
              for (let j = next[i]; j !== -1; j = next[j]) {
                const dx = xi - px[j];
                const dy = yi - py[j];
                if (dx * dx + dy * dy <= r2) {
                  roundPairs++;
                }
              }
            }

            // Pairs with 4 forward neighbor cells: (cx+1,cy), (cx-1,cy+1), (cx,cy+1), (cx+1,cy+1)
            const neighborOffsets = [
              [cx + 1, cy],
              [cx - 1, cy + 1],
              [cx, cy + 1],
              [cx + 1, cy + 1],
            ];
            for (let k = 0; k < 4; k++) {
              const ncx = neighborOffsets[k][0];
              const ncy = neighborOffsets[k][1];
              if (ncx < 0 || ncx >= gridDim || ncy >= gridDim) continue;
              const headB = heads[ncy * gridDim + ncx];
              if (headB === -1) continue;
              for (let i = headA; i !== -1; i = next[i]) {
                const xi = px[i];
                const yi = py[i];
                for (let j = headB; j !== -1; j = next[j]) {
                  const dx = xi - px[j];
                  const dy = yi - py[j];
                  if (dx * dx + dy * dy <= r2) {
                    roundPairs++;
                  }
                }
              }
            }
          }
        }
        totalPairs += roundPairs;
      }
    } else {
      // Sparse spatial hash fallback for very small radii
      const next = new Int32Array(n);
      const STRIDE = 1048576;
      for (let round = 0; round < numRounds; round++) {
        const buckets = new Map();
        for (let i = 0; i < n; i++) {
          const cx = Math.floor(px[i] * invCell);
          const cy = Math.floor(py[i] * invCell);
          const key = cx * STRIDE + cy;
          const prevHead = buckets.get(key);
          next[i] = prevHead === undefined ? -1 : prevHead;
          buckets.set(key, i);
        }

        let roundPairs = 0;
        for (const [key, headA] of buckets.entries()) {
          const cy = key % STRIDE;
          const cx = (key - cy) / STRIDE;

          for (let i = headA; i !== -1; i = next[i]) {
            const xi = px[i];
            const yi = py[i];
            for (let j = next[i]; j !== -1; j = next[j]) {
              const dx = xi - px[j];
              const dy = yi - py[j];
              if (dx * dx + dy * dy <= r2) {
                roundPairs++;
              }
            }
          }

          const neighborKeys = [
            (cx + 1) * STRIDE + cy,
            (cx - 1) * STRIDE + (cy + 1),
            cx * STRIDE + (cy + 1),
            (cx + 1) * STRIDE + (cy + 1),
          ];
          for (let k = 0; k < 4; k++) {
            const headB = buckets.get(neighborKeys[k]);
            if (headB === undefined) continue;
            for (let i = headA; i !== -1; i = next[i]) {
              const xi = px[i];
              const yi = py[i];
              for (let j = headB; j !== -1; j = next[j]) {
                const dx = xi - px[j];
                const dy = yi - py[j];
                if (dx * dx + dy * dy <= r2) {
                  roundPairs++;
                }
              }
            }
          }
        }
        totalPairs += roundPairs;
      }
    }

    return { ok: true, pairs_found: totalPairs };
  }

  dispatch(req) {
    if (!req || typeof req !== "object" || typeof req.op !== "string") {
      return { ok: false, error: "Request must be an object with string 'op'" };
    }

    switch (req.op) {
      case "init":
        return this.init(req.seed, req.actor_count);
      case "step":
        return this.step(req.ticks);
      case "snapshot":
        return this.snapshot();
      case "restore":
        return this.restore(req.blob);
      case "state_summary":
        return this.stateSummary();
      case "open_incident":
        return this.openIncident(req.id);
      case "resolve_incident":
        return this.resolveIncident(req.id);
      case "active_incidents":
        return this.activeIncidents();
      case "apply_mod":
        return this.applyMod(req.actor, req.stat, req.mod_id, req.delta);
      case "remove_mod":
        return this.removeMod(req.actor, req.stat, req.mod_id);
      case "get_stat":
        return this.getStat(req.actor, req.stat);
      case "private_action":
        return this.privateAction(req.actor, req.zone, req.kind);
      case "get_beliefs":
        return this.getBeliefs(req.actor);
      case "request_lease":
        return this.requestLease(req.actor, req.resource, req.ttl);
      case "active_leases":
        return this.activeLeases();
      case "inspect_record":
        return this.inspectRecord(req.actor, req.record_id);
      case "trigger_chain":
        return this.triggerChain(req.start_node, req.links);
      case "send_signal":
        return this.sendSignal(req.actor, req.kind);
      case "bench_nearby":
        return this.benchNearby(req.rounds, req.radius);
      default:
        return { ok: false, error: `Unknown op: ${req.op}` };
    }
  }
}

async function writeLine(obj) {
  const line = `${JSON.stringify(obj)}\n`;
  if (!process.stdout.write(line)) {
    await once(process.stdout, "drain");
  }
}

async function runServe() {
  const sim = new AirportSimulation();
  const rl = readline.createInterface({
    input: process.stdin,
    crlfDelay: Infinity,
  });

  for await (const rawLine of rl) {
    const trimmed = rawLine.trim();
    if (!trimmed) continue;

    let response;
    try {
      const req = JSON.parse(trimmed);
      response = sim.dispatch(req);
    } catch (err) {
      response = {
        ok: false,
        error: err instanceof Error ? err.message : String(err),
      };
    }

    await writeLine(response);
  }
}

if (process.argv.includes("--serve")) {
  await runServe();
} else {
  process.stderr.write("Usage: node engine.mjs --serve\n");
  process.exitCode = 1;
}
