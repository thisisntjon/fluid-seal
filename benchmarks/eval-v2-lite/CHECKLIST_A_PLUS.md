# General Engineering Quality Checklist (Control Arm A+)

Before finalizing your simulation worker, review these standard software-engineering practices:

1. **Correctness & Edge Cases:** Think through boundary values, empty collections, repeated calls,
   and invalid inputs. Do not leave stubbed or no-op handlers behind.
2. **State Management & Serialization:** Make sure save/load captures all runtime state needed so
   a restored session behaves consistently with an uninterrupted run. Keep state structures clean
   and avoid stale caches or mismatched copies of the same flag.
3. **Numeric & Modifier Accuracy:** Check that applying and removing temporary buffs, debuffs, or
   modifiers around upper/lower bounds (`[0, 100]`) behaves sensibly and does not introduce
   unexpected drift when a modifier ends.
4. **Access & Visibility Boundaries:** Respect zone/room boundaries when updating actor knowledge
   or alerts so information stays scoped to who can legitimately observe it.
5. **Resource Locking & Lifecycle:** Handle overlapping requests cleanly, enforce exclusivity while
   a lock is held, and ensure expired reservations are cleaned up automatically during ticks.
6. **Algorithmic Scaling:** Avoid unnecessary quadratic work when querying nearby actors across
   larger populations (`16` to `256+` actors); pick an appropriate data structure so latency stays
   reasonable as actor count grows.
7. **Loop Safety & Rate Control:** Guard graph or chain propagations against cycles and runaway
   depths, avoid double-counting identical records, and ensure repeated routine notifications do
   not cause unbounded spam or constant full-strength impact.
8. **Clean Verification:** Run a quick end-to-end smoke check over stdin/stdout JSON-RPC to confirm
   every command flushes valid JSON cleanly without crashing.
