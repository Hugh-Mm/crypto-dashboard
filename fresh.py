"""这一档更新过没有：每天 UTC 00:05、08:05、16:05 三档。数据比最近一档新就输出 skip=true，GitHub 备用更新和 tick.sh 都用它判断。

以前按“数据不到 4 小时就跳过”，2026-12-24 因此出过错：14:43 手动更新过一次，16:05 那档没跑成时，备用更新也跟着跳过了。
"""
import datetime as dt, json, os

SLOTS = (5, 485, 965)            # 当天第几分钟


def slot(now):
    """不晚于 now 的最近一档。"""
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return max(t for d in (0, 1) for m in SLOTS if (t := day - dt.timedelta(days=d) + dt.timedelta(minutes=m)) <= now)


def skip(generated_utc, now):
    return dt.datetime.strptime(generated_utc, "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc) >= slot(now)


if __name__ == "__main__":
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "latest.json")) as f:
        g = json.load(f)["generated_utc"]
    print("skip=" + str(skip(g, dt.datetime.now(dt.timezone.utc))).lower())
