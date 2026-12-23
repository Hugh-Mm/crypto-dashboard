"""给 GitHub 备用更新用：数据不到 4 小时就输出 skip=true，避免和准点更新重复。"""
import datetime as dt, json, os

HOURS = 4


def skip(generated_utc, now):
    t = dt.datetime.strptime(generated_utc, "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc)
    return (now - t).total_seconds() < HOURS * 3600


if __name__ == "__main__":
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "latest.json")) as f:
        g = json.load(f)["generated_utc"]
    print("skip=" + str(skip(g, dt.datetime.now(dt.timezone.utc))).lower())
