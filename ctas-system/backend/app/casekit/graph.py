"""星链云图：把两两转账汇总成人物关系网络（节点 = 人 / 单位，连线 = 资金往来）。

- 本方户名（导入流水的账户主人）是「被调查人」节点，居中、放大；
- 与 2 个及以上被调查人有往来的对方是「共同对手」，高亮；其余按户名长度粗分「个人」（不超过 3 个字）/「单位及其他」；
- 两个被调查人之间的往来，双方流水各记一次：同一方向取两边记录的较大值，不重复相加；
- 连线粗细按往来总额，箭头从净付出方指向净收入方。
节点按户名合并，同名不同人无法区分，界面上提示以明细为准。
"""
from __future__ import annotations

import math

import pandas as pd

CATEGORIES = ["被调查人", "共同对手", "个人", "单位及其他"]


def build(pair_frames: list[pd.DataFrame], min_amount: float = 0.0, limit: int = 200,
          mode: str = "all", focus: str = "") -> dict:
    """mode：all 全部 / common 只看被调查人与共同对手 / subjects 只看被调查人之间。focus：只看某人的一度关系。"""
    frames = [f for f in pair_frames if f is not None and len(f)]
    if not frames:
        return {"nodes": [], "links": [], "categories": CATEGORIES, "stats": {"subjects": 0, "edges": 0},
                "truncated": False}
    subjects = set().union(*(set(f["本方户名"]) for f in frames))
    # 有向流量：(付款方, 收款方, 记录这笔的本方) → [金额, 笔数, 最早, 最晚]。
    # 合并多个批次时同一组合取较大的一份：同一人的流水在两个批次里各导入一次时不重复相加。
    flow: dict[tuple[str, str, str], list] = {}
    for f in frames:
        part: dict[tuple[str, str, str], list] = {}
        for r in f.itertuples(index=False):
            a, b = r.本方户名, r.对方户名
            if not a or not b or a == b:
                continue
            for k, amt, n in (((b, a, a), r.转入金额, r.转入笔数), ((a, b, a), r.转出金额, r.转出笔数)):
                if not (amt or n):
                    continue
                v = part.setdefault(k, [0.0, 0, 99999999, 0])
                v[0] += float(amt)
                v[1] += int(n)
                v[2], v[3] = min(v[2], int(r.最早交易日期)), max(v[3], int(r.最晚交易日期))
        for k, v in part.items():
            cur = flow.get(k)
            if cur is None or v[0] > cur[0]:
                flow[k] = v
    directed: dict[tuple[str, str], list] = {}
    for (src, dst, _by), v in flow.items():
        cur = directed.get((src, dst))
        if cur is None or v[0] > cur[0]:
            directed[(src, dst)] = list(v)
    # 无向边
    edges: dict[tuple[str, str], dict] = {}
    for (src, dst), v in directed.items():
        a, b = sorted((src, dst))
        e = edges.setdefault((a, b), {"a": a, "b": b, "ab": 0.0, "ab_n": 0, "ba": 0.0, "ba_n": 0,
                                       "first": 99999999, "last": 0})
        if src == a:
            e["ab"], e["ab_n"] = round(v[0], 2), v[1]
        else:
            e["ba"], e["ba_n"] = round(v[0], 2), v[1]
        e["first"], e["last"] = min(e["first"], v[2]), max(e["last"], v[3])
    # 共同对手：与 ≥2 个被调查人相连的非被调查人
    touch: dict[str, set] = {}
    for (a, b) in edges:
        if a in subjects:
            touch.setdefault(b, set()).add(a)
        if b in subjects:
            touch.setdefault(a, set()).add(b)
    common = {n for n, s in touch.items() if n not in subjects and len(s) >= 2}

    def cat(n: str) -> int:
        if n in subjects:
            return 0
        if n in common:
            return 1
        return 2 if len(n) <= 3 else 3

    cand = []
    for e in edges.values():
        total = e["ab"] + e["ba"]
        if total < float(min_amount or 0):
            continue
        ca, cb = cat(e["a"]), cat(e["b"])
        if focus and focus not in (e["a"], e["b"]):
            continue
        if mode == "subjects" and not (ca == 0 and cb == 0):
            continue
        if mode == "common" and not ({ca, cb} <= {0, 1}):
            continue
        prio = 2 if ca == 0 and cb == 0 else (1 if 1 in (ca, cb) else 0)
        cand.append((prio, total, e))
    cand.sort(key=lambda x: (-x[0], -x[1]))
    limit = max(10, min(int(limit or 200), 2000))
    picked = cand[:limit]
    node_amt: dict[str, float] = {}
    links = []
    for _prio, total, e in picked:
        node_amt[e["a"]] = node_amt.get(e["a"], 0.0) + total
        node_amt[e["b"]] = node_amt.get(e["b"], 0.0) + total
        net = e["ab"] - e["ba"]                       # >0：a 净付给 b
        src, dst = (e["a"], e["b"]) if net >= 0 else (e["b"], e["a"])
        links.append({
            "source": src, "target": dst, "total": round(total, 2), "net": round(abs(net), 2),
            "a": e["a"], "b": e["b"], "a_to_b": e["ab"], "a_to_b_n": e["ab_n"], "b_to_a": e["ba"],
            "b_to_a_n": e["ba_n"], "first": e["first"], "last": e["last"],
            "subjects_pair": cat(e["a"]) == 0 and cat(e["b"]) == 0,
            "width": round(1 + 5 * math.log10(1 + total / 10000) / math.log10(1 + 1000), 2),
        })
    nodes = []
    max_amt = max(node_amt.values()) if node_amt else 1.0
    for n, amt in node_amt.items():
        c = cat(n)
        base = 26 if c == 0 else (16 if c == 1 else 8)
        nodes.append({
            "id": n, "name": n, "category": c, "amount": round(amt, 2),
            "subjects": sorted(touch.get(n, set())) if c != 0 else [],
            "symbolSize": round(base + 18 * math.sqrt(amt / max_amt), 1),
        })
    nodes.sort(key=lambda x: (x["category"], -x["amount"]))
    return {"nodes": nodes, "links": links, "categories": CATEGORIES,
            "stats": {"subjects": len(subjects), "common": len(common), "edges": len(edges),
                      "shown_edges": len(links), "candidates": len(cand)},
            "truncated": len(cand) > len(picked)}


def neighbors(pair_frames: list[pd.DataFrame], name: str, limit: int = 30) -> dict:
    """某人的一度关系（供智能体查询）：往来对象、往来方向与金额，以及与其他被调查人的共同对手。"""
    g = build(pair_frames, limit=2000, focus=name)
    rows = []
    for e in g["links"]:
        other = e["b"] if e["a"] == name else e["a"]
        out_amt, out_n = (e["a_to_b"], e["a_to_b_n"]) if e["a"] == name else (e["b_to_a"], e["b_to_a_n"])
        in_amt, in_n = (e["b_to_a"], e["b_to_a_n"]) if e["a"] == name else (e["a_to_b"], e["a_to_b_n"])
        rows.append({"对方": other, "转出金额": out_amt, "转出笔数": out_n, "转入金额": in_amt, "转入笔数": in_n,
                     "往来总额": e["total"], "最早": e["first"], "最晚": e["last"],
                     "对方是被调查人": e["subjects_pair"]})
    rows.sort(key=lambda r: -r["往来总额"])
    nodes = {n["id"]: n for n in g["nodes"]}
    shared = [{"共同对手": r["对方"], "同时往来的被调查人": nodes[r["对方"]]["subjects"]}
              for r in rows if nodes.get(r["对方"], {}).get("category") == 1]
    return {"name": name, "found": bool(rows), "relations": rows[:max(1, min(limit, 200))],
            "total_relations": len(rows), "common_counterparties": shared[:50]}
