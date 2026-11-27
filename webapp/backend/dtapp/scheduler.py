"""One scheduler process runs market jobs. Duplicates are prevented two ways: a lease (only one worker ticks)
and an atomic UNIQUE claim per job slot (a restart or a second worker cannot run the same slot twice)."""
import os
import socket
import time

from . import clock


class Scheduler:
    def __init__(self, app, owner=None):
        self.app = app
        self.owner = owner or "%s:%d" % (socket.gethostname(), os.getpid())

    def tick(self, now=None):
        """Run whatever is due at `now`. Returns [{job, key, result}] for the jobs this call actually ran."""
        app = self.app
        now = now or app.now()
        if not app.store.acquire_lease(self.owner):
            return []
        day = now.date().isoformat()
        claimed = app.store.claimed_keys()
        ran = []
        for job in clock.due_jobs(now, app.settings, app.entry_cutoff(), claimed):
            if not app.store.claim_job(job["key"], job["name"], clock.iso(job["slot"])):
                continue            # another process claimed it between our check and now
            ran.append({"job": job["name"], "key": job["key"], "result": app.run_job(job["name"], job["key"])})
        return ran

    def loop(self, every=30, stop=lambda: False):
        while not stop():
            try:
                self.tick()
            except Exception as e:       # never die on one bad tick
                print("scheduler tick failed: %s: %s" % (type(e).__name__, str(e)[:200]), flush=True)
            time.sleep(every)
