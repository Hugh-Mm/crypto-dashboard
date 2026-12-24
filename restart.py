"""所有纸上账户清零，从同一起跑线重新开始：python3 restart.py

先确认没有正在运行的更新，跑完就提交，再触发一次更新：所有账户在那次更新里按同一份价格、按各自的规则重新开仓。
旧状态移到 state/archive/<日期>/。仓位编号接着旧的往下排：手机提醒按“账户 + 编号 + 动作”去重，从 1 重排会被当成已经发过。
"""
import json, os, time

import paper

STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state")


def fresh(old, now, start=paper.START_EQUITY):
    """空仓的新状态，曲线第一个点就是起始资金，各账户比收益时起点完全一样。"""
    st = paper.new_state(now, start)
    st["seq"] = (old or {}).get("seq", 0)
    st["curve"].append({"t": paper.iso(now), "equity": start, "balance": start})
    return st


def main(now):
    old = os.path.join(STATE, "archive", paper.iso(now)[:10])
    os.makedirs(old, exist_ok=True)
    for _, f, name, *_ in paper.ACCOUNTS:
        path, st = os.path.join(STATE, f), paper.load(os.path.join(STATE, f))
        if st:
            os.replace(path, os.path.join(old, f))
        new = fresh(st, now)
        with open(path, "w") as g:
            json.dump(new, g, ensure_ascii=False, indent=1)
        print(f"{name}：原来 ${st['curve'][-1]['equity'] if st else 0:,.2f}、平仓 {len(st['closed']) if st else 0} 笔 → ${new['balance']:,.0f}，下一个编号 {new['seq'] + 1}")


if __name__ == "__main__":
    main(int(time.time() * 1000))
