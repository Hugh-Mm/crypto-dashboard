"""python3 test_collect.py：检查采集里的缓存规则（不联网）。"""
import json, os, tempfile, time, unittest
import collect as C


class T(unittest.TestCase):
    def setUp(self):
        self.old = C.STATE, C.cg, C.log
        C.STATE, C.log = tempfile.mkdtemp(), lambda *a: None
        self.path = os.path.join(C.STATE, "excluded_ids.json")
        C.save_json(self.path, {"ts": 0, "ids": ["pax-gold", "tether"]})

    def tearDown(self):
        C.STATE, C.cg, C.log = self.old

    def age(self):
        return (time.time() - C.load_json(self.path, {})["ts"]) / 86400

    def test_partial_failure_keeps_old_ids(self):
        """有一类没取到：旧名单要留着，并且一天后再试，不是 7 天。"""
        def cg(p):
            if "tokenized-gold" in p:
                raise RuntimeError("429")
            return [{"id": "usd-coin"}]
        C.cg = cg
        self.assertEqual(C.excluded_ids(), {"pax-gold", "tether", "usd-coin"})
        self.assertAlmostEqual(self.age(), 6, 2)

    def test_success_replaces(self):
        C.cg = lambda p: [{"id": "usd-coin"}]
        self.assertEqual(C.excluded_ids(), {"usd-coin"})
        self.assertAlmostEqual(self.age(), 0, 2)


if __name__ == "__main__":
    unittest.main()
