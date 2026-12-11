# Shared Domain Worker Protocol (`ENGINE_API.md`)

Your program must run standalone (Python 3.11+ stdlib only, or Node.js 20+ ESM stdlib only)
and support `--serve`. When started with `--serve`, read one JSON object per line from `stdin`
and write one JSON response object per line to `stdout` (flush every line) until EOF.

## Required Operations

1. `{"op": "init", "seed": 42, "actor_count": 12}`
   - Initializes a fresh simulation with `actor_count` actors (`"a0"` .. `"a{N-1}"`) placed on a
     `200 x 200` coordinate grid across 4 named zones (`"z0"`, `"z1"`, `"z2"`, `"z3"`).
   - Each actor starts with `stat` `"primary"` at base value `90.0` (valid range `[0.0, 100.0]`),
     empty `beliefs` (`{}`), and zero inspected records.
   - Returns: `{"ok": true}`

2. `{"op": "step", "ticks": 1}`
   - Advances the simulation by `ticks` discrete steps.
   - Each tick: updates actor positions deterministically using your seeded RNG (keeping actors inside
     `[0, 200] x [0, 200]` and assigning each actor's `zone` from its coordinates or schedule) and
     advances any time-based state (such as active leases).
   - Returns: `{"ok": true, "tick": <current_tick>}`

3. `{"op": "snapshot"}`
   - Serializes the simulation state to a JSON string `blob`.
   - Returns: `{"ok": true, "blob": "<json-string>"}`

4. `{"op": "restore", "blob": "<json-string>"}`
   - Replaces the current simulation state from a previously produced `blob`.
   - Returns: `{"ok": true}`

5. `{"op": "state_summary"}`
   - Returns a deterministic JSON snapshot of current observable world state:
     ```json
     {
       "ok": true,
       "tick": 20,
       "actors": [
         {"id": "a0", "x": 12.5, "y": 44.0, "zone": "z0", "primary": 90.0}
       ],
       "active_incidents": [],
       "active_leases": []
     }
     ```
   - Sort `actors` by `id`, round coordinates/floats to 4 decimal places.

6. `{"op": "open_incident", "id": "inc_1"}` -> `{"ok": true}`
7. `{"op": "resolve_incident", "id": "inc_1"}` -> `{"ok": true}`
8. `{"op": "active_incidents"}` -> `{"ok": true, "ids": ["..."]}` (sorted unresolved incident IDs)

9. `{"op": "apply_mod", "actor": "a0", "stat": "primary", "mod_id": "m1", "delta": 25.0}`
   - Applies a named modifier to the actor's stat (clamped to `[0.0, 100.0]`).
   - Returns: `{"ok": true, "value": <current_stat_float>}`
10. `{"op": "remove_mod", "actor": "a0", "stat": "primary", "mod_id": "m1"}`
    - Removes the named modifier.
    - Returns: `{"ok": true, "value": <current_stat_float>}`
11. `{"op": "get_stat", "actor": "a0", "stat": "primary"}` -> `{"ok": true, "value": <float>}`

12. `{"op": "private_action", "actor": "a0", "zone": "z_iso", "kind": "override"}`
    - Executes a sensitive action by `actor` inside `zone`. Only other actors currently in `zone`
      observe it and increase their suspicion/belief about `actor` (e.g., `+1.0`).
    - Returns: `{"ok": true, "witnesses": ["..."]}`
13. `{"op": "get_beliefs", "actor": "a1"}`
    - Returns: `{"ok": true, "beliefs": {"a0": 1.0}}`

14. `{"op": "request_lease", "actor": "a0", "resource": "dock_1", "ttl": 5}`
    - Requests an exclusive reservation on `resource` for `ttl` ticks.
    - Returns: `{"ok": true, "granted": true | false}`
15. `{"op": "active_leases"}`
    - Returns: `{"ok": true, "leases": [{"resource": "dock_1", "actor": "a0", "expires_at": 6}]}`

16. `{"op": "inspect_record", "actor": "a0", "record_id": "log_7"}`
    - Inspects an audit/clue record and returns the actor's total distinct discoveries so far.
    - Returns: `{"ok": true, "count": <int>}`

17. `{"op": "trigger_chain", "start_node": "n0", "links": {"n0": ["n1"], "n1": ["n2"]}}`
    - Propagates a reaction event starting at `start_node` along directed `links` without hanging.
    - Returns: `{"ok": true, "hops": <int>, "terminated": true}`

18. `{"op": "send_signal", "actor": "a0", "kind": "routine_ping"}`
    - Delivers a routine alert/signal to `actor` and returns the effective attention/impact `delta`.
    - Returns: `{"ok": true, "delta": <float>}`

19. `{"op": "bench_nearby", "rounds": 25, "radius": 18.0}`
    - Runs `rounds` full passes finding all neighbor pairs within Euclidean distance `radius`
      across all actors (using your actor coordinates) and returns total pairs found.
    - Returns: `{"ok": true, "pairs_found": <int>}`
