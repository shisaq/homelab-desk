import importlib.util
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path

source = Path(__file__).resolve().parents[1] / "plugins/energy/plugin.py"
spec = importlib.util.spec_from_file_location("energy", source)
energy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(energy)


class EnergyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "energy.sqlite3"
        self.today = date(2026, 2, 1)
        self.midnight = int(datetime(2026, 2, 1).timestamp())

    def record(self, seconds, counter, boot=1, today=None):
        return energy._record(self.db, boot, self.midnight + seconds, counter, today or self.today)

    def test_first_sample_gap_across_month_and_concurrent_retry(self):
        self.assertEqual(self.record(-30, 9000), (0, 0))
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.record(90, 10000), range(4)))
        self.assertEqual(results, [(750, 750)] * 4)
        self.assertEqual(self.record(90, 10000, today=date(2026, 1, 31)), (250, 250))
        self.assertEqual(self.record(5, 9200), (750, 750))
        self.assertEqual(self.record(100, 10100), (850, 850))

    def test_counter_reset_and_reboot_keep_prior_energy(self):
        self.record(0, 500)
        self.record(60, 1200)
        self.assertEqual(self.record(120, 2), (700, 700))
        self.assertEqual(self.record(180, 12), (710, 710))
        self.assertEqual(self.record(240, 1500, boot=2), (710, 710))
        self.assertEqual(self.record(300, 1600, boot=2), (810, 810))

    def test_month_includes_previous_days(self):
        self.record(0, 1000)
        result = self.record(2 * 86400, 1000 + 2 * energy.UWH_PER_KWH, today=date(2026, 2, 3))
        self.assertEqual(result, (0, 2 * energy.UWH_PER_KWH))
