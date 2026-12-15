import math
import unittest
from typing import get_args, get_type_hints

from momo_player.core import jobs
from momo_player.core.media import ProbeResult


class TestJobContracts(unittest.TestCase):
    def test_job_state_literals_and_snapshot_keys(self):
        self.assertEqual(set(get_args(jobs.JobState)),
                         {"queued", "running", "canceling", "done", "failed", "canceled"})
        self.assertEqual(set(jobs.JobSnapshot.__annotations__), {
            "id", "kind", "key", "state", "stage", "error", "error_code",
            "result", "since", "updated", "committing"})

    def test_runtime_snapshot_hides_private_controls(self):
        jobs._jobs.clear()
        snap = jobs.start("contract", "key", lambda: {"ok": True})
        got = jobs.get(snap["id"])
        self.assertIsNotNone(got)
        self.assertTrue(all(not key.startswith("_") for key in got))

    def test_probe_contract_shape(self):
        self.assertEqual(set(ProbeResult.__annotations__), {"duration", "sampleRate", "channels"})
        self.assertTrue(all(annotation is not None for annotation in get_type_hints(ProbeResult).values()))
        self.assertTrue(math.isfinite(1.0))


if __name__ == "__main__":
    unittest.main()
