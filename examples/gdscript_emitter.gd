extends SceneTree

## Minimal Godot 4 headless emitter template for `fluid-seal check --trace trace.json`.
## Usage: godot --headless --path <project> -s res://gdscript_emitter.gd -- trace.json

func _initialize() -> void:
	var args: PackedStringArray = OS.get_cmdline_user_args()
	var out_path: String = args[0] if args.size() >= 1 else ""
	# Replace the placeholder trace dictionary with real calls into your simulation runtime.
	var trace: Dictionary = {
		"schema": "fluid-trace/v1",
		"target": "my-godot-sim",
		"language": "gdscript",
		"seed": 42,
		"ticks_executed": 20,
		"final_state_hash": "replace_with_canonical_sha256",
		"save_resume_checks": [
			{"tick": 7, "continuous_hash": "h", "resumed_hash": "h", "prng_steps_after_reload": 13},
		],
		"work_counters": {
			"actors": 12,
			"los_checks_per_tick": 28,
			"baseline_max_los_checks": 100,
			"spatial_index_hits": 12,
		},
		"events": [
			{"tick": 1, "kind": "action", "actor": "sim", "state_delta": true},
			{"tick": 2, "kind": "conflict_resolution", "conflict_id": "c1", "resolved": true, "query_view_active": false, "state_delta": true},
			{"tick": 3, "kind": "stat_roundtrip", "actor": "a0", "stat": "primary", "base_value": 90.0, "clamped_peak": 100.0, "after_remove": 90.0, "state_delta": true},
			{"tick": 4, "kind": "secret_action", "actor": "a0", "witnesses": [], "belief_deltas": {}, "state_delta": true},
			{"tick": 5, "kind": "secret_action", "actor": "a0", "witnesses": ["a1"], "belief_deltas": {"a1": 1.0}, "state_delta": true},
			{"tick": 6, "kind": "lease_acquire", "resource": "stove", "actor": "a0", "ttl": 5, "granted": true, "state_delta": true},
			{"tick": 7, "kind: "lease_acquire", "resource": "stove", "actor": "a1", "ttl": 5, "granted": false, "state_delta": false},
			{"tick": 12, "kind": "lease_expire", "resource": "stove", "actor": "a0"},
			{"tick": 13, "kind": "clue_pickup", "actor": "a0", "clue_id": "ash_1", "clue_count_after": 1, "state_delta": true},
			{"tick": 14, "kind": "clue_pickup", "actor": "a0", "clue_id": "ash_1", "clue_count_after": 1, "state_delta": false},
			{"tick": 15, "kind": "reaction_cascade", "max_allowed_depth": 8, "observed_depth": 8, "terminated": true, "state_delta": true},
			{"tick": 16, "kind": "social_stimulus", "actor": "a0", "stimulus": "greet", "delta": 10.0, "state_delta": true},
			{"tick": 17, "kind": "social_stimulus", "actor": "a0", "stimulus": "greet", "delta": 5.0, "state_delta": true},
		],
		"end_active_leases": 0,
	}
	var payload: String = JSON.stringify(trace, "  ") + "\n"
	if not out_path.is_empty():
		var f := FileAccess.open(out_path, FileAccess.WRITE)
		f.store_string(payload)
		f.close()
	else:
		print(payload)
	quit(0)
