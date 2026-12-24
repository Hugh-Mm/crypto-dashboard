"""python3 test_fresh.py：备用更新该不该跳过。时间都是 UTC。"""
import datetime as dt, unittest
import fresh

T = lambda s: dt.datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc)


class Fresh(unittest.TestCase):
    def test_slot(self):
        for now, want in (("2026-12-24 08:05", "2026-12-24 08:05"), ("2026-12-24 08:04", "2026-12-24 00:05"), ("2026-12-24 23:59", "2026-12-24 16:05"), ("2026-12-25 00:04", "2026-12-24 16:05")):
            self.assertEqual(fresh.slot(T(now)), T(want))

    def test_skip(self):
        self.assertFalse(fresh.skip("2026-12-24 06:43", T("2026-12-24 09:27")))     # 真实发生过：中间手动更新过，08:05 那档没跑，备用要补上
        self.assertTrue(fresh.skip("2026-12-24 08:08", T("2026-12-24 09:27")))      # 准点更新过，跳过
        self.assertTrue(fresh.skip("2026-12-23 08:08", T("2026-12-23 15:57")))      # 下一档还没到，不提前更新
        self.assertFalse(fresh.skip("2026-12-23 16:00", T("2026-12-23 16:43")))
        self.assertTrue(fresh.skip("2026-12-23 16:08", T("2026-12-24 00:02")))


if __name__ == "__main__":
    unittest.main()
