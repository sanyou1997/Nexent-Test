"""业务板块辅助工具的规则引擎（不依赖大模型，离线可用；大模型润色 / 推理在页面上另走部门智能体）。

覆盖：信访要素抽取 / 重复关联比对 / 受理质检，案管线索台账校验 / 程序时限 / 质量评查清单，
党风报表勾稽，巡察谈话要点 / 问题—条款—定性 / 四个聚焦报告框架，线索研判底稿。
所有结论都是「提示」：只标出疑点和依据，不自动合并、不审批、不定性。
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime, timedelta

from app.kb_lib import PERSON_RE, analyze

# ============================ 公共词表 ============================

POSITIONS = ("党委书记", "党组书记", "支部书记", "村支书", "村主任", "居委会主任", "董事长", "总经理", "副总经理",
             "副局长", "局长", "副主任", "主任", "副书记", "书记", "副镇长", "镇长", "乡长", "副县长", "县长",
             "副区长", "区长", "副处长", "处长", "副科长", "科长", "所长", "站长", "校长", "院长", "经理",
             "会计", "出纳", "部长", "厅长", "队长", "主席", "工作人员", "干部")
_POS = "|".join(POSITIONS)
_UNIT_TAIL = "局|委|办|厅|院|所|中心|公司|集团|镇|乡|街道|村|社区|学校|医院|银行|处|科|站|队|办事处"
_SURN = ("王李张刘陈杨黄赵吴周徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾肖田董袁潘于蒋蔡余杜叶程苏魏吕丁任沈"
         "姚卢姜崔钟谭陆汪范金石廖贾夏韦付方白邹孟熊秦邱江尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵万钱严覃武戴莫孔向汤")
UNIT_RE = re.compile(r"((?:[一-龥]{1,4}[省市县区])?[一-龥]{1,14}?(?:" + _UNIT_TAIL + r"))")
# 单位 + 职务 + 姓名（「某县住建局局长张某某」「村主任王某某」）
UPN_RE = re.compile(r"((?:某|[一-龥]{1,4})[一-龥]{0,12}?(?:" + _UNIT_TAIL + r"))?(" + _POS + r")"
                    r"([" + _SURN + r"](?:某{1,2}|[一-龥]{1,2}(?=[，,。、；;（(\s在于利违收与因])))")
# 姓名（职务）/ 姓名同志
NAME_PAREN_RE = re.compile(r"([" + _SURN + r"]某{1,2})(?:同志)?[（(]([^）)]{2,30})[）)]")
FIELD_RE = re.compile(r"^\s*(被反映人|被举报人|姓名|单位|工作单位|职务|时间|发生时间|事项|反映事项|主要问题|证据|证据线索|"
                      r"举报人|联系方式|联系电话|来源|渠道)\s*[:：]\s*(.+?)\s*$", re.M)
DATE_RE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月(?:\s*(\d{1,2})\s*日)?|(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})")
YEAR_RE = re.compile(r"(\d{4})\s*年(?:上半年|下半年|初|底|春节|中秋|国庆|期间)?")
REL_TIME = ("去年", "今年", "前年", "上个月", "上月", "春节期间", "中秋节", "国庆节", "节假日", "近期", "近年来")
AMOUNT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(万元|万|元)")
EVIDENCE_WORDS = ("照片", "录音", "录像", "视频", "转账", "银行流水", "流水", "聊天记录", "微信", "截图", "发票", "收据",
                  "合同", "账本", "账目", "证人", "知情人", "附件", "票据", "监控", "签字", "审批单", "会议记录")
PROBLEM_TYPES: dict[str, tuple[str, ...]] = {
    "违反中央八项规定精神": ("公款吃喝", "违规吃喝", "接受宴请", "私人会所", "公车私用", "礼品", "礼金", "购物卡", "旅游",
                    "高档烟酒", "大操大办", "婚丧喜庆", "津补贴", "超标准接待", "公款旅游"),
    "违反廉洁纪律": ("收受", "红包", "好处费", "回扣", "干股", "经商办企业", "持股", "入股", "利用职务", "谋取利益",
               "打招呼", "特定关系人", "亲属"),
    "违反组织纪律": ("选人用人", "违规提拔", "违规任用", "个人有关事项", "如实报告", "瞒报", "拉票", "跑官"),
    "违反群众纪律": ("优亲厚友", "低保", "惠农", "惠民", "吃拿卡要", "克扣", "截留", "侵害群众", "扶贫", "三资"),
    "违反工作纪律": ("不作为", "乱作为", "失职", "干预", "插手", "泄露", "敷衍", "推诿"),
    "违反生活纪律": ("不正当关系", "赌博", "奢靡", "酒驾", "醉驾", "酒后驾驶"),
    "职务违法犯罪": ("贪污", "受贿", "挪用", "行贿", "滥用职权", "玩忽职守", "侵占", "套取", "围标串标", "虚报冒领"),
    "申诉复查": ("不服", "申请复查", "申诉", "量纪过重", "事实认定不清"),
}


def _sents(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[。！？!?；;])\s*|\n+", text or "") if len(s.strip()) >= 4]


_UNIT_LEAD = re.compile(r"^(?:反映|举报|检举|控告|关于|对于|对|系|是|在|原|现任|担任)+")


def _clean_unit(u: str) -> str:
    return _UNIT_LEAD.sub("", (u or "").strip())


def _uniq(items) -> list:
    out = []
    for x in items:
        x = (x or "").strip()
        if x and x not in out:
            out.append(x)
    return out


def norm_dates(text: str) -> list[str]:
    out = []
    for m in DATE_RE.finditer(text or ""):
        if m.group(1):
            y, mo, d = int(m.group(1)), int(m.group(2)), m.group(3)
            out.append(f"{y:04d}-{mo:02d}" + (f"-{int(d):02d}" if d else ""))
        else:
            out.append(f"{int(m.group(4)):04d}-{int(m.group(5)):02d}-{int(m.group(6)):02d}")
    return _uniq(out)


def _to_date(s: str) -> date | None:
    try:
        parts = [int(x) for x in s.split("-")]
        return date(parts[0], parts[1], parts[2] if len(parts) > 2 else 1)
    except (ValueError, IndexError):
        return None


def amounts(text: str) -> list[tuple[float, str]]:
    """[(元, 原文)]"""
    out = []
    for m in AMOUNT_RE.finditer(text or ""):
        v = float(m.group(1)) * (10000 if m.group(2) in ("万", "万元") else 1)
        out.append((v, m.group(0)))
    return out


def problem_types(text: str) -> list[dict]:
    res = []
    for t, words in PROBLEM_TYPES.items():
        hit = [w for w in words if w in (text or "")]
        if hit:
            res.append({"type": t, "evidence": hit[:4], "score": len(hit)})
    res.sort(key=lambda x: -x["score"])
    return res


# ============================ 信访：要素抽取 ============================

def extract_elements(text: str) -> dict:
    """被反映人、单位、职务、时间、事项、证据线索（+ 金额、问题类型、举报方式），每项带出处句便于核对。"""
    text = text or ""
    persons: list[dict] = []
    fields: dict[str, list[str]] = {}
    for m in FIELD_RE.finditer(text):
        fields.setdefault(m.group(1), []).append(m.group(2))

    def add_person(name, unit="", post="", src=""):
        name = name.strip()
        for p in persons:
            if p["name"] == name:
                p["unit"] = p["unit"] or unit
                if post and post not in p["posts"]:
                    p["posts"].append(post)
                return
        persons.append({"name": name, "unit": unit, "posts": [post] if post else [], "source": src[:80]})

    for k in ("被反映人", "被举报人"):
        for v in fields.get(k, []):
            add_person(re.split(r"[，,（(\s]", v)[0], (fields.get("单位") or fields.get("工作单位") or [""])[0],
                       (fields.get("职务") or [""])[0], f"{k}：{v}")
    for s in _sents(text):
        for m in UPN_RE.finditer(s):
            add_person(m.group(3), _clean_unit(m.group(1) or ""), m.group(2), s)
        for m in NAME_PAREN_RE.finditer(s):
            post = next((p for p in POSITIONS if p in m.group(2)), "")
            unit = _clean_unit(m.group(2).replace(post, "").strip("，, ") if post else m.group(2))
            add_person(m.group(1), unit, post, s)
    if not persons:
        for n in Counter(PERSON_RE.findall(text)).most_common(3):
            add_person(n[0], src="")
    found = [_clean_unit(m) for m in UNIT_RE.findall(text)]
    units = _uniq([p["unit"] for p in persons if p["unit"]] + [m for m in found if m.startswith("某") and len(m) >= 3][:4])
    posts = _uniq([x for p in persons for x in p["posts"]])
    dates = norm_dates(text)
    rel = [w for w in REL_TIME if w in text]
    years = _uniq([f"{m.group(1)}年" for m in YEAR_RE.finditer(text)])
    evid = [s for s in _sents(text) if any(w in s for w in EVIDENCE_WORDS)]
    ptypes = problem_types(text)
    matters = [s for s in _sents(text) if any(w in s for t in ptypes for w in t["evidence"])]
    real = "实名" if re.search(r"本人(?:系|是|叫|姓名)|实名举报|联系(?:电话|方式)[:：]?\s*1\d{10}", text) else (
        "匿名" if "匿名" in text else "未注明")
    return {
        "被反映人": [p["name"] for p in persons],
        "单位": units,
        "职务": posts,
        "时间": dates or years or rel,
        "事项": [t["type"] for t in ptypes],
        "证据线索": evid[:6],
        "金额": [a[1] for a in amounts(text)][:8],
        "举报方式": real,
        "_persons": persons,
        "_matters": matters[:6],
    }


# ============================ 信访：受理要素质检 ============================

def quality_check(text: str, el: dict | None = None, today: date | None = None) -> dict:
    el = el or extract_elements(text)
    today = today or date.today()
    missing, conflicts = [], []
    need = [("被反映人", "未写明被反映人姓名（或可识别的称谓）"), ("单位", "未写明被反映人所在单位"),
            ("职务", "未写明被反映人职务"), ("时间", "未写明问题发生时间"), ("事项", "反映事项不具体，识别不出问题类别"),
            ("证据线索", "未提供证据或可查线索（如转账、票据、证人、聊天记录）")]
    for k, msg in need:
        if not el.get(k):
            missing.append({"item": k, "msg": msg})
    if el.get("举报方式") == "实名" and not re.search(r"1\d{10}|联系(?:电话|方式)", text or ""):
        missing.append({"item": "联系方式", "msg": "实名举报未留联系方式，无法按规定告知受理和反馈结果"})
    for p in el.get("_persons", []):
        if len(set(p["posts"])) > 1:
            conflicts.append({"item": "职务", "msg": f"{p['name']} 的职务前后表述不一致：{'、'.join(p['posts'])}"})
    for d in el.get("时间", []):
        dd = _to_date(d) if re.match(r"\d{4}-\d{2}", d) else None
        if dd and dd > today:
            conflicts.append({"item": "时间", "msg": f"出现晚于当前日期的时间：{d}"})
    total = re.search(r"(?:共计|合计|总计|累计)\s*(?:收受|金额|款项)?[^\d]{0,6}(\d+(?:\.\d+)?)\s*(万元|万|元)", text or "")
    if total:
        tv = float(total.group(1)) * (10000 if total.group(2) in ("万", "万元") else 1)
        parts = [v for v, raw in amounts(text) if raw not in total.group(0)]
        if len(parts) >= 2 and abs(sum(parts) - tv) > 0.5:
            conflicts.append({"item": "金额", "msg": f"写明合计 {total.group(1)}{total.group(2)}，分项相加为 {sum(parts):g} 元，前后不一致"})
    if "匿名" in (text or "") and el.get("举报方式") == "实名" and "非匿名" not in (text or ""):
        conflicts.append({"item": "举报方式", "msg": "同时出现实名与匿名的表述，请核实举报方式"})
    if el.get("被反映人") and not el.get("单位") and not el.get("职务"):
        conflicts.append({"item": "被反映人", "msg": "只有姓名、没有单位和职务，可能无法确定具体对象"})
    score = max(0, 100 - 12 * len(missing) - 15 * len(conflicts))
    return {"missing": missing, "conflicts": conflicts, "score": score,
            "verdict": "要素完整" if not missing and not conflicts else ("需补充" if not conflicts else "存在矛盾，需核实")}


# ============================ 信访：重复 / 关联件比对 ============================

def _bigrams(s: str) -> set[str]:
    s = re.sub(r"[\s，。、；：！？,.;:!?“”\"'（）()《》]", "", s or "")
    return {s[i:i + 2] for i in range(len(s) - 1)}


def text_sim(a: str, b: str) -> float:
    x, y = _bigrams(a), _bigrams(b)
    return round(len(x & y) / len(x | y), 3) if x and y else 0.0


def compare(a_text: str, a_el: dict, b_text: str, b_el: dict) -> dict:
    """人—事—单位—时间 四个维度逐项比对；只提示疑似重复 / 关联，不合并。"""
    def overlap(k):
        return sorted(set(a_el.get(k) or []) & set(b_el.get(k) or []))

    def months(el):
        return {d[:7] for d in el.get("时间") or [] if re.match(r"\d{4}-\d{2}", d)} | \
               {d[:4] for d in el.get("时间") or [] if re.match(r"\d{4}", d)}
    dims = {
        "人": overlap("被反映人"),
        "事": overlap("事项"),
        "单位": overlap("单位"),
        "时间": sorted(months(a_el) & months(b_el)),
    }
    sim = text_sim(a_text, b_text)
    hits = [k for k, v in dims.items() if v]
    if sim >= 0.55 or (dims["人"] and (dims["事"] or dims["单位"]) and len(hits) >= 3):
        level = "疑似重复"
    elif dims["人"] or (dims["单位"] and dims["事"]):
        level = "疑似关联"
    else:
        level = ""
    return {"dims": dims, "text_sim": sim, "hit_dims": hits, "level": level}


# ============================ 案管：线索台账校验 ============================

CODE_RE = re.compile(r"^([A-Z]{2,4})(\d{4})(\d{2})(\d{2})(\d{3})$")
CLUE_REQUIRED = (("subject", "被反映人"), ("unit", "单位/职务"), ("title", "案由/问题概要"),
                 ("content", "反映内容"), ("source", "线索来源"), ("problem_type", "问题类型"))


def check_code(code: str, created: date | None = None) -> str:
    m = CODE_RE.match(code or "")
    if not code:
        return "缺少线索编号"
    if not m:
        return "编号不符合「2–4 位字母前缀 + 8 位日期 + 3 位序号」规则（如 AJ20260901001）"
    try:
        d = date(int(m.group(2)), int(m.group(3)), int(m.group(4)))
    except ValueError:
        return "编号中的日期无效"
    if created and d > created + timedelta(days=1):
        return f"编号日期 {d} 晚于登记日期 {created}"
    return ""


def ledger_check(rows: list[dict]) -> dict:
    """rows：[{code, subject, unit, title, content, source, problem_type, created}]"""
    out, seen_code, seen_key = [], Counter(r.get("code") or "" for r in rows), {}
    for i, r in enumerate(rows):
        issues = []
        for k, label in CLUE_REQUIRED:
            if not str(r.get(k) or "").strip():
                issues.append({"kind": "要素缺项", "msg": f"缺少{label}"})
        created = r.get("created")
        created = _to_date(created[:10]) if isinstance(created, str) and created else created
        msg = check_code(r.get("code") or "", created if isinstance(created, date) else None)
        if msg:
            issues.append({"kind": "编号规范", "msg": msg})
        if r.get("code") and seen_code[r["code"]] > 1:
            issues.append({"kind": "编号重复", "msg": f"编号 {r['code']} 在台账中出现 {seen_code[r['code']]} 次"})
        key = (str(r.get("subject") or "").strip(), str(r.get("unit") or "").strip())
        if all(key):
            for j in seen_key.get(key, []):
                other = rows[j]
                sim = text_sim(r.get("content") or r.get("title") or "", other.get("content") or other.get("title") or "")
                issues.append({"kind": "重复线索", "msg": f"与 {other.get('code') or f'第{j + 1}行'} 被反映人、单位相同"
                                                    f"（内容相似度 {sim:.0%}），请核实是否重复登记"})
            seen_key.setdefault(key, []).append(i)
        out.append({"row": i + 1, "code": r.get("code") or "", "subject": r.get("subject") or "",
                    "title": r.get("title") or "", "issues": issues})
    kinds = Counter(x["kind"] for r in out for x in r["issues"])
    return {"rows": out, "total": len(rows), "problem_rows": sum(1 for r in out if r["issues"]), "kinds": dict(kinds)}


# ============================ 案管：程序时限 ============================

def add_workdays(start: date, n: int) -> date:
    """加 n 个工作日（只跳过周六周日；法定节假日、调休未计入，结果仅供提醒）。"""
    d, left = start, n
    while left > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            left -= 1
    return d


def add_months(start: date, n: int) -> date:
    m = start.month - 1 + n
    y, m = start.year + m // 12, m % 12 + 1
    for day in (start.day, 30, 29, 28):
        try:
            return date(y, m, day)
        except ValueError:
            continue
    return date(y, m, 28)


DEADLINE_RULES = [
    {"key": "clue", "label": "问题线索处置", "unit": "month", "n": 1,
     "basis": "《中国共产党纪律检查机关监督执纪工作规则》第二十一条：处置意见应当在收到问题线索之日起 1 个月内提出"},
    {"key": "letter", "label": "函询说明回复", "unit": "workday", "n": 15,
     "basis": "《中国共产党纪律检查机关监督执纪工作规则》第二十九条：被函询人应当在收到函件后 15 个工作日内写出说明材料"},
    {"key": "letter_report", "label": "函询后情况报告", "unit": "month", "n": 1,
     "basis": "《中国共产党纪律检查机关监督执纪工作规则》第三十条：谈话结束或收到函询回复后 1 个月内写出情况报告和处置意见"},
    {"key": "real_name", "label": "实名检举控告告知", "unit": "workday", "n": 15,
     "basis": "《中华人民共和国监察法实施条例》第二百零九条：实名检举控告在收到之日起 15 个工作日以内按规定告知"},
    {"key": "chuhe", "label": "初步核实", "unit": "month", "n": 2, "basis": "初核期限以本单位规定和审批为准（此处按 2 个月提醒）"},
    {"key": "review", "label": "审查调查", "unit": "day", "n": 90, "basis": "审查调查期限以审批为准（此处按 90 日提醒）"},
    {"key": "liuzhi", "label": "留置期限", "unit": "month", "n": 3,
     "basis": "《中华人民共和国监察法》第四十八条：留置时间不得超过三个月，特殊情况可延长一次、不超过三个月"},
    {"key": "notify", "label": "留置后通知", "unit": "day", "n": 1,
     "basis": "《中华人民共和国监察法》第五十条：采取留置措施后二十四小时以内通知所在单位和家属（有碍调查情形除外）"},
]
RULE = {r["key"]: r for r in DEADLINE_RULES}


def due_date(rule_key: str, start: date) -> date:
    r = RULE[rule_key]
    if r["unit"] == "workday":
        return add_workdays(start, r["n"])
    if r["unit"] == "month":
        return add_months(start, r["n"])
    return start + timedelta(days=r["n"])


def deadline_item(rule_key: str, start: date, today: date, done: bool = False, ref: dict | None = None) -> dict:
    due = due_date(rule_key, start)
    left = (due - today).days
    level = "已办结" if done else ("已超期" if left < 0 else ("临期" if left <= 5 else "正常"))
    return {"rule": rule_key, "label": RULE[rule_key]["label"], "basis": RULE[rule_key]["basis"],
            "start": start.isoformat(), "due": due.isoformat(), "left_days": left, "level": level, **(ref or {})}


# ============================ 案管：案件质量评查清单 ============================

REVIEW_ITEMS = [
    ("事实认定", "违纪违法事实是否清楚，时间、地点、金额、情节是否写明",
     (r"\d{4}\s*年", r"\d+(?:\.\d+)?\s*(?:万元|元)", r"(?:地点|在[一-龥]{2,10}(?:办公室|酒店|会所|家中))")),
    ("证据材料", "关键事实是否有证据支撑并能相互印证", (r"证据|证言|笔录|书证|银行流水|转账记录|证实|印证",)),
    ("定性依据", "是否写明违反的纪律类别及适用条款", (r"《[^》]{2,30}》第[一二三四五六七八九十百零\d]+条", r"违反[一-龥]{2,8}纪律|职务违法|职务犯罪")),
    ("处理意见", "处分种类、档次是否明确，与情节是否相当", (r"警告|严重警告|撤销党内职务|留党察看|开除党籍|政务(?:警告|记过|记大过|降级|撤职|开除)",)),
    ("从轻从重情节", "主动交代、退赃、配合调查等情节是否考虑", (r"从轻|从重|减轻|主动交代|如实说明|退缴|退赔|配合",)),
    ("程序手续", "立案、审批、告知、谈话等程序节点是否齐全", (r"立案|审批|批准|告知|谈话|签字|集体研究|常委会",)),
    ("本人陈述", "是否听取并记录被审查人陈述和申辩", (r"陈述|申辩|本人意见|对.*无异议",)),
    ("涉案财物", "涉案款物是否写明处置（收缴、退还、责令退赔）", (r"收缴|没收|退还|责令退赔|涉案财物|涉案款",)),
    ("文书规范", "文书标题、文号、落款、日期是否齐全", (r"〔\d{4}〕\d+号|\[\d{4}\]\d+号", r"\d{4}年\d{1,2}月\d{1,2}日")),
]


def review_checklist(text: str) -> dict:
    items = []
    for name, point, pats in REVIEW_ITEMS:
        hits = []
        for p in pats:
            m = re.search(p, text or "")
            if m:
                hits.append(m.group(0)[:40])
        need = len(pats)
        status = "符合" if len(hits) == need else ("部分符合" if hits else "未见")
        items.append({"item": name, "point": point, "status": status, "evidence": hits,
                      "suggest": "" if status == "符合" else f"建议核查：{point}"})
    draft = [f"{i + 1}. 【{x['item']}】{x['suggest'][5:]}（评查发现：{'仅见' + '、'.join(x['evidence']) if x['evidence'] else '材料中未见相关表述'}）"
             for i, x in enumerate([y for y in items if y["status"] != "符合"])]
    return {"items": items, "draft": draft,
            "summary": f"共 {len(items)} 项，符合 {sum(1 for x in items if x['status'] == '符合')} 项，"
                       f"部分符合 {sum(1 for x in items if x['status'] == '部分符合')} 项，未见 {sum(1 for x in items if x['status'] == '未见')} 项"}


# ============================ 党风：报表勾稽与口径校验 ============================

def _num(v) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "").replace("，", "")
    if s.endswith("%"):
        try:
            return float(s[:-1])
        except ValueError:
            return None
    try:
        return float(s)
    except ValueError:
        return None


TOTAL_WORDS = ("合计", "总计", "小计", "汇总", "总数")


def report_check(header: list[str], rows: list[list], wave: float = 0.5) -> dict:
    """header：列名；rows：每行第一列是项目名。检查：合计行 / 合计列勾稽、负数、百分比越界、
    「其中」项大于总数、相邻期异常波动（列名像期间的视为时间序列）。"""
    issues = []
    ncol = len(header)
    grid = [[_num(c) for c in r[1:ncol]] + [None] * max(0, ncol - len(r)) for r in rows]
    names = [str(r[0]).strip() if r else "" for r in rows]
    total_rows = [i for i, n in enumerate(names) if any(w in n for w in TOTAL_WORDS)]
    total_cols = [j for j, h in enumerate(header[1:]) if any(w in str(h) for w in TOTAL_WORDS)]
    pct_cols = [j for j, h in enumerate(header[1:]) if "%" in str(h) or "率" in str(h) or "占比" in str(h)]
    data_rows = [i for i in range(len(rows)) if i not in total_rows and not names[i].startswith("其中")]
    for ti in total_rows:
        for j in range(ncol - 1):
            if j in pct_cols or grid[ti][j] is None:
                continue
            parts = [grid[i][j] for i in data_rows if i < ti and grid[i][j] is not None]
            if parts and abs(sum(parts) - grid[ti][j]) > 0.01:
                issues.append({"kind": "勾稽不平", "row": names[ti], "col": header[j + 1],
                               "msg": f"「{names[ti]}」{header[j + 1]} 填报 {grid[ti][j]:g}，分项相加为 {sum(parts):g}"})
    for tj in total_cols:
        # 合计列只汇总它左边、上一个合计列之后的分项列；合计列右边的（如处分人数、占比）是另外的口径
        start = max([c for c in total_cols if c < tj], default=-1) + 1
        for i in range(len(rows)):
            if grid[i][tj] is None:
                continue
            parts = [grid[i][j] for j in range(start, tj) if j not in pct_cols and grid[i][j] is not None]
            if parts and abs(sum(parts) - grid[i][tj]) > 0.01:
                issues.append({"kind": "勾稽不平", "row": names[i], "col": header[tj + 1],
                               "msg": f"「{names[i]}」合计列填报 {grid[i][tj]:g}，各列相加为 {sum(parts):g}"})
    for i, r in enumerate(grid):
        for j, v in enumerate(r):
            if v is None:
                continue
            if v < 0:
                issues.append({"kind": "口径异常", "row": names[i], "col": header[j + 1], "msg": f"出现负数 {v:g}"})
            if j in pct_cols and v > 100:
                issues.append({"kind": "口径异常", "row": names[i], "col": header[j + 1], "msg": f"比例 {v:g} 超过 100%"})
            if j not in pct_cols and v != int(v) and any(w in header[j + 1] for w in ("人数", "件数", "起数", "人次", "件")):
                issues.append({"kind": "口径异常", "row": names[i], "col": header[j + 1], "msg": f"人数/件数出现小数 {v:g}"})
    for i, n in enumerate(names):          # 「其中」项不能大于上一条总数
        if n.startswith("其中") and i > 0:
            k = i - 1
            while k > 0 and names[k].startswith("其中"):
                k -= 1
            for j in range(ncol - 1):
                if grid[i][j] is not None and grid[k][j] is not None and grid[i][j] > grid[k][j]:
                    issues.append({"kind": "勾稽不平", "row": n, "col": header[j + 1],
                                   "msg": f"「{n}」{grid[i][j]:g} 大于上级项「{names[k]}」{grid[k][j]:g}"})
    period = [j for j, h in enumerate(header[1:]) if re.search(r"\d{1,2}\s*月|[一二三四]季度|Q[1-4]|\d{4}", str(h))
              and j not in total_cols and j not in pct_cols]
    for i in data_rows:
        for a, b in zip(period, period[1:]):
            x, y = grid[i][a], grid[i][b]
            if x is None or y is None or max(x, y) < 5:
                continue
            ch = (y - x) / x if x else 1.0
            if abs(ch) >= wave:
                issues.append({"kind": "异常波动", "row": names[i], "col": f"{header[a + 1]}→{header[b + 1]}",
                               "msg": f"{x:g} → {y:g}，变动 {ch:+.0%}，请核实口径或说明原因"})
    kinds = Counter(x["kind"] for x in issues)
    return {"issues": issues, "kinds": dict(kinds), "rows": len(rows), "cols": ncol}


# ============================ 巡察：谈话要点 / 矛盾点 / 待核事项 ============================

UNSURE = ("记不清", "不记得", "忘了", "大概", "可能", "好像", "据说", "听说", "不太清楚", "印象中", "应该是", "差不多")
DENY = ("没有", "从未", "不存在", "没收", "未收", "不认识", "不知道")
ADMIT = ("收了", "收过", "确实", "承认", "拿了", "有过", "认识")


def talk_points(text: str) -> dict:
    sents = _sents(text)
    turns = []
    for s in sents:
        m = re.match(r"^(问|答|Q|A)[:：]\s*(.*)", s)
        turns.append((m.group(1) if m else "", m.group(2) if m else s))
    points, todo, conflicts = [], [], []
    for who, s in turns:
        if who in ("问", "Q"):
            continue
        if amounts(s) or norm_dates(s) or any(w in s for t in PROBLEM_TYPES.values() for w in t):
            points.append(s)
        if any(w in s for w in UNSURE):
            todo.append({"text": s, "why": "表述含糊（" + "、".join(w for w in UNSURE if w in s) + "），需调取材料核实"})
    # 矛盾：同一对象前后既否认又承认；同一事项金额不一致
    subj = Counter(PERSON_RE.findall(text or ""))
    for name in [n for n, c in subj.items() if c >= 2]:
        about = [s for _, s in turns if name in s]
        deny = [s for s in about if any(w in s for w in DENY)]
        admit = [s for s in about if any(w in s for w in ADMIT) and not any(w in s for w in DENY)]
        if deny and admit:
            conflicts.append({"topic": name, "a": deny[0], "b": admit[0], "msg": f"关于{name}，前后既有否认又有承认的表述"})
    amts = [(s, amounts(s)) for _, s in turns]
    by_kind: dict[str, list] = {}
    for s, al in amts:
        for t in ("礼金", "红包", "借款", "好处费", "购物卡", "工程款", "补贴"):
            if t in s and al:
                by_kind.setdefault(t, []).append((s, al[0][1]))
    for t, lst in by_kind.items():
        vals = _uniq([x[1] for x in lst])
        if len(vals) > 1:
            conflicts.append({"topic": t, "a": lst[0][0], "b": lst[-1][0], "msg": f"{t}金额前后不一致：{'、'.join(vals)}"})
    for s in points:
        for w in ("转账", "发票", "合同", "账目", "审批", "会议记录"):
            if w in s and not any(t["text"] == s for t in todo):
                todo.append({"text": s, "why": f"提到{w}，需调取原始{w}核对"})
                break
    return {"points": points[:15], "conflicts": conflicts, "todo": todo[:15],
            "stats": {"sentences": len(sents), "answers": sum(1 for w, _ in turns if w in ("答", "A"))}}


# ============================ 巡察：问题—条款—定性 ============================

# 条款按法规库收录的 2023 年修订《中国共产党纪律处分条例》等核对过条号；匹配只作参考，以法规库原文为准
_TJ = "《中国共产党纪律处分条例》"
PROBLEM_LIBRARY = [
    {"problem": "违规收受礼品礼金、消费卡", "words": ("礼金", "礼品", "购物卡", "消费卡", "红包"),
     "clause": f"{_TJ}第九十七条（收受可能影响公正执行公务的礼品、礼金、消费卡（券）等财物）",
     "nature": "违反廉洁纪律"},
    {"problem": "违规接受宴请、出入私人会所", "words": ("宴请", "私人会所", "会所", "娱乐活动"),
     "clause": f"{_TJ}第一百零一条（接受可能影响公正执行公务的宴请等活动安排）、第一百零二条（违规出入私人会所）",
     "nature": "违反廉洁纪律 / 违反中央八项规定精神"},
    {"problem": "公款吃喝、超标准接待", "words": ("公款吃喝", "公款宴请", "超标准接待", "大吃大喝", "接待"),
     "clause": f"{_TJ}第一百一十三条（用公款支付宴请、娱乐等）、第一百一十六条（超标准、超范围接待）",
     "nature": "违反廉洁纪律 / 违反中央八项规定精神"},
    {"problem": "公车私用、违规使用公务交通工具", "words": ("公车", "公务用车", "私用", "公务交通工具"),
     "clause": f"{_TJ}第一百一十七条（违反公务交通工具管理规定）", "nature": "违反廉洁纪律 / 违反中央八项规定精神"},
    {"problem": "违规发放津补贴、奖金", "words": ("津补贴", "津贴", "补助", "奖金", "福利", "滥发"),
     "clause": f"{_TJ}第一百一十四条（自定薪酬或者滥发津贴、补贴、奖金、福利等）",
     "nature": "违反廉洁纪律 / 违反中央八项规定精神"},
    {"problem": "公款旅游、变相公款旅游", "words": ("公款旅游", "旅游", "考察", "疗养"),
     "clause": f"{_TJ}第一百一十五条（公款旅游或者变相公款旅游）", "nature": "违反廉洁纪律 / 违反中央八项规定精神"},
    {"problem": "大操大办婚丧喜庆", "words": ("大操大办", "婚丧喜庆", "升学宴", "借机敛财"),
     "clause": f"{_TJ}第一百条（利用职权或者职务上的影响操办婚丧喜庆事宜）", "nature": "违反廉洁纪律"},
    {"problem": "违规经商办企业、违规持股", "words": ("经商办企业", "持股", "入股", "干股", "兼职取酬", "营利活动"),
     "clause": f"{_TJ}第一百零三条（违反有关规定从事营利活动）", "nature": "违反廉洁纪律"},
    {"problem": "利用职权为亲属和特定关系人谋利", "words": ("亲属", "配偶", "子女", "特定关系人", "谋取利益"),
     "clause": f"{_TJ}第九十六条（纵容、默许亲属等利用本人职权谋取私利）、第一百零四条（为亲属和特定关系人谋取利益）",
     "nature": "违反廉洁纪律"},
    {"problem": "插手工程项目、招投标违规", "words": ("招投标", "围标", "串标", "规避招标", "工程", "承发包", "土地出让"),
     "clause": f"{_TJ}第一百四十一条（干预和插手建设工程项目承发包、土地使用权出让等市场经济活动）",
     "nature": "违反工作纪律 / 可能涉嫌职务违法"},
    {"problem": "克扣截留群众款物、侵害群众利益", "words": ("惠民", "惠农", "克扣", "截留", "扶贫", "三资", "群众财物", "吃拿卡要"),
     "clause": f"{_TJ}第一百二十二条（扣留、收缴群众款物，克扣群众财物等）", "nature": "违反群众纪律"},
    {"problem": "优亲厚友", "words": ("优亲厚友", "亲友", "有失公平", "低保"),
     "clause": f"{_TJ}第一百二十四条（在社会保障、社会救助、政策扶持等事项中优亲厚友）", "nature": "违反群众纪律"},
    {"problem": "对群众诉求推诿扯皮、庸懒无为", "words": ("推诿", "扯皮", "庸懒", "消极应付", "不作为"),
     "clause": f"{_TJ}第一百二十六条（对群众诉求消极应付、推诿扯皮）", "nature": "违反群众纪律"},
    {"problem": "违规选人用人", "words": ("选人用人", "提拔", "任用", "干部选拔", "跑官要官"),
     "clause": f"{_TJ}第八十四条（违反干部选拔任用规定）", "nature": "违反组织纪律"},
    {"problem": "不如实报告个人有关事项", "words": ("个人有关事项", "如实报告", "瞒报", "漏报"),
     "clause": f"{_TJ}第八十一条（违反个人有关事项报告规定，隐瞒不报）", "nature": "违反组织纪律"},
    {"problem": "违反民主集中制、大额支出未集体研究", "words": ("集体研究", "三重一大", "议事规则", "大额", "事后补签", "补办审批"),
     "clause": f"{_TJ}第七十七条（违反民主集中制原则、违反议事规则）", "nature": "违反组织纪律"},
    {"problem": "工作不负责任、财务管理混乱造成损失", "words": ("财务", "内控", "疏于管理", "损失", "不负责任"),
     "clause": f"{_TJ}第一百三十条（工作中不负责任或者疏于管理造成损失）", "nature": "违反工作纪律"},
    {"problem": "形式主义、官僚主义", "words": ("形式主义", "官僚主义", "弄虚作假", "文山会海", "督查检查过多", "层层"),
     "clause": f"{_TJ}第一百三十二条（形式主义、官僚主义行为）", "nature": "违反工作纪律"},
    {"problem": "巡察整改不力", "words": ("整改不力", "整改不到位", "表面整改", "虚假整改", "敷衍整改"),
     "clause": "《中国共产党巡视工作条例》第三十三条（巡视整改主体责任）、第三十八条（整改不到位严肃问责）、第四十六条",
     "nature": "问责情形（参照巡视工作条例对巡察的规定）"},
    {"problem": "贪污、挪用公款", "words": ("贪污", "挪用", "侵占", "套取", "虚报冒领"),
     "clause": f"《中华人民共和国监察法》第十一条；《中华人民共和国刑法》第三百八十二条、第三百八十四条；{_TJ}第二十八条",
     "nature": "涉嫌职务违法犯罪（须经审查调查和审理认定）"},
    {"problem": "受贿、收受好处费回扣", "words": ("受贿", "好处费", "回扣", "感谢费"),
     "clause": f"《中华人民共和国刑法》第三百八十五条；{_TJ}第二十八条",
     "nature": "涉嫌职务违法犯罪（须经审查调查和审理认定）"},
]


def match_problem(text: str, limit: int = 5) -> list[dict]:
    res = []
    for p in PROBLEM_LIBRARY:
        hit = [w for w in p["words"] if w in (text or "")]
        if hit:
            res.append({**{k: v for k, v in p.items() if k != "words"}, "hit": hit, "score": len(hit)})
    res.sort(key=lambda x: -x["score"])
    return res[:limit]


# ============================ 巡察：四个聚焦报告框架 ============================

# 《中国共产党巡视工作条例》第四十九条：巡察聚焦党中央决策部署在基层落实情况、群众身边不正之风和腐败问题、
# 基层党组织和党员队伍建设、巡察整改和成果运用
FOUR_FOCUS = [
    ("聚焦党中央决策部署在基层落实情况",
     ("决策部署", "贯彻落实", "政治", "意识形态", "理论学习", "主责主业", "发展", "粮食安全", "耕地")),
    ("聚焦群众身边不正之风和腐败问题",
     ("群众", "惠民", "惠农", "八项规定", "礼金", "吃喝", "公车", "津补贴", "腐败", "工程", "招投标", "收受", "财务",
      "吃拿卡要", "优亲厚友", "形式主义")),
    ("聚焦基层党组织和党员队伍建设",
     ("党组织", "支部", "组织生活", "三会一课", "选人用人", "干部", "党员", "民主集中制", "集体研究", "议事规则")),
    ("聚焦巡察整改和成果运用情况", ("整改", "上轮巡察", "反馈问题", "销号", "成果运用")),
]


def four_focus(findings: list[dict], target: str = "") -> dict:
    groups = [{"title": t, "items": []} for t, _ in FOUR_FOCUS]
    other = []
    for f in findings:
        text = f"{f.get('category', '')} {f.get('content', '')}"
        scores = [sum(1 for w in words if w in text) for _, words in FOUR_FOCUS]
        best = max(range(4), key=lambda i: scores[i])
        (groups[best]["items"] if scores[best] else other).append(f)
    if other:
        groups[0]["items"].extend(other)
    t = target or "被巡察单位"
    lines = [f"关于对{t}巡察情况的报告（初稿）", "",
             "一、基本情况", f"根据巡察工作安排，巡察组对{t}开展了常规巡察，通过听取汇报、个别谈话、调阅资料、走访调研等方式，"
                         "共发现问题 {} 个。现将有关情况报告如下。".format(len(findings)), "", "二、发现的主要问题"]
    cn = "（一）（二）（三）（四）".split("）")
    for i, g in enumerate(groups):
        lines.append(f"{cn[i]}）{g['title']}")
        if not g["items"]:
            lines.append("    （本方面暂未发现突出问题，请结合谈话和调阅情况补充。）")
        for k, f in enumerate(g["items"], 1):
            sev = f"（{f.get('severity')}）" if f.get("severity") else ""
            lines.append(f"    {k}. {f.get('content', '')}{sev}")
    lines += ["", "三、意见建议", "    1. 针对上述问题，督促被巡察党组织逐项制定整改措施，明确责任人和时限；",
              "    2. 对发现的问题线索，按规定移交纪检监察机关和组织部门处置；",
              "    3. 建立健全相关制度，堵塞管理漏洞，巩固巡察成果。", "",
              "（本稿按「四个聚焦」自动归类生成，事实、数据须经巡察组核实，定性须经集体研究。）"]
    return {"groups": groups, "draft": "\n".join(lines)}


# ============================ 线索研判底稿 ============================

def clue_analysis(text: str) -> dict:
    el = extract_elements(text)
    qc = quality_check(text, el)
    ptypes = problem_types(text)
    concrete = sum(bool(el.get(k)) for k in ("被反映人", "单位", "时间", "金额", "证据线索"))
    if concrete >= 4 and ptypes:
        disp, why = "初步核实", "被反映人、时间、金额、证据线索较具体，具备可查性"
    elif concrete >= 3 and ptypes:
        disp, why = "谈话函询", "反映问题较具体但证据线索不足，可先谈话函询了解情况"
    elif ptypes:
        disp, why = "暂存待查", "问题指向不明确、可查性不强，暂存待查并留意关联线索"
    else:
        disp, why = "予以了结", "未反映具体违纪违法问题（或属于其他部门职责），建议按规定了结或转办"
    if any(t["type"] == "申诉复查" for t in ptypes):
        disp, why = "转申诉复查", "属于对处分决定不服的申诉，按申诉复查程序办理"
    risk = []
    if any(w in text for w in ("曝光", "媒体", "舆情", "网上")):
        risk.append("涉及媒体曝光 / 舆情")
    if any(w in text for w in ("联名", "多名", "群体")):
        risk.append("多人联名反映")
    if any(w in text for w in ("再次举报", "多次反映", "重复举报", "一致")):
        risk.append("重复举报")
    big = [a for a, _ in amounts(text) if a >= 100000]
    if big:
        risk.append(f"涉及金额较大（{max(big) / 10000:g} 万元）")
    a = analyze("", text)
    return {"elements": {k: v for k, v in el.items() if not k.startswith("_")}, "persons": el["_persons"],
            "problem_types": ptypes, "quality": qc, "disposition": disp, "reason": why, "risks": risk,
            "laws": a["entities"]["法规"], "summary": a["summary"]}


def today() -> date:
    return datetime.now().date()
