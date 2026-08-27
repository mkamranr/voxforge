"""Measured numbers for the M4 section of docs/benchmarks.md.

Run by hand, not in CI: these are wall-clock measurements and a shared runner
would produce numbers that say more about the runner than about the code.

    uv run python scripts/bench-m4.py
"""

import os
import statistics
import tempfile
import time
from pathlib import Path

from voxforge_core.config import Settings
from voxforge_core.db.base import Base, create_database_engine
from voxforge_core.db.jobs import Base as JobsBase
from voxforge_core.jobs.checkpoints import durable_bytes
from voxforge_core.jobs.maintenance import recover_abandoned
from voxforge_core.jobs.records import StageSpec
from voxforge_core.jobs.store import JobStore

tmp = Path(tempfile.mkdtemp())
s = Settings(_env_file=None, data_dir=tmp)
s.ensure_data_dirs()
e = create_database_engine(s.database_path)
Base.metadata.create_all(e)
JobsBase.metadata.create_all(e)
store = JobStore(e)

# 1. Job creation
t0 = time.perf_counter()
ids = [
    store.create("synthesize", {"text": "x"}, [StageSpec("a"), StageSpec("b", 100)])
    for _ in range(50)
]
create_ms = (time.perf_counter() - t0) / 50 * 1000

# 2. Per-item checkpoint cost (the hot path in a long render)
jid = ids[0]
store.claim_next(worker_pid=os.getpid())
store.stages.begin(jid, 0)
store.stages.complete(jid, 0, {})
store.stages.begin(jid, 1, items_total=100)
samples = []
for i in range(100):
    t = time.perf_counter()
    store.stages.progress(jid, 1, i + 1)
    samples.append((time.perf_counter() - t) * 1000)
prog_ms = statistics.median(samples)

# 3. Event replay
t0 = time.perf_counter()
events = store.events_after(jid, after_seq=-1, limit=1000)
replay_ms = (time.perf_counter() - t0) * 1000

# 4. Durable file write vs plain write
payload = b"\0" * 200_000  # ~200 KB, about one second of 22 kHz mono float32
target = tmp / "d.bin"
t0 = time.perf_counter()
for _ in range(20):
    durable_bytes(target, payload)
durable_ms = (time.perf_counter() - t0) / 20 * 1000
t0 = time.perf_counter()
for _ in range(20):
    (tmp / "p.bin").write_bytes(payload)
plain_ms = (time.perf_counter() - t0) / 20 * 1000

# 5. Recovery scan over a populated store
t0 = time.perf_counter()
recover_abandoned(e, is_alive=lambda _p: False)
recover_ms = (time.perf_counter() - t0) * 1000

print(f"job creation (incl. stages + event)  {create_ms:6.2f} ms")
print(f"per-item progress commit (median)    {prog_ms:6.2f} ms")
print(f"replay {len(events):>3} events                    {replay_ms:6.2f} ms")
print(f"durable 200 KB write (fsync+rename)  {durable_ms:6.2f} ms")
print(f"plain 200 KB write                   {plain_ms:6.2f} ms")
overhead = durable_ms - plain_ms
ratio = durable_ms / plain_ms
print(f"durability overhead                  {overhead:6.2f} ms ({ratio:.1f}x)")
print(f"recovery scan (50 jobs)              {recover_ms:6.2f} ms")
