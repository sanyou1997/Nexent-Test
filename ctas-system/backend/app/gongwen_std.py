"""公文规范化引擎：导入素材 → 要素识别 → 确定性规范修正 → 结构校验 → GB/T 9704—2012 版式 Word。

设计取舍
- 只做确定性、可解释的修正（标点、层次序数、成文日期、空格、全角数字等），每处修正记录原因，
  界面上可逐段还原。错别字 / 语病这类需要理解上下文的问题交给 Nexent「文书审查」场景智能体，
  以「原文片段 → 改文」的锚定建议返回，由用户逐条采纳（见 routers/verify.py）。
- 版式参数取自 GB/T 9704—2012《党政机关公文格式》：A4；天头（上白边）37mm、订口（左白边）28mm，
  版心 156mm×225mm（推得下 35mm、右 26mm）；一般每页 22 行、每行 28 字；标题二号小标宋，
  正文三号仿宋，结构层次第一层黑体、第二层楷体、第三四层仿宋；页码四号半角宋体、左右各一条一字线，
  单页码居右空一字、双页码居左空一字；落款区分加盖印章 / 不加盖印章两种编排（7.3.5）。
- 不生成印章，不补造文号、成文日期、签发人；红头版头只在有发文机关标志时生成。
"""
from __future__ import annotations

import hashlib
import io
import re
from collections import Counter

# ------------------------------------------------------------------ 要素（段落角色）

ROLE_LABELS: dict[str, str] = {
    "mark": "份号 / 密级 / 紧急程度",
    "org_mark": "发文机关标志",
    "doc_no": "发文字号",
    "signer": "签发人",
    "title": "标题",
    "recipient": "主送机关",
    "body": "正文",
    "h1": "一级标题（一、）",
    "h2": "二级标题（（一））",
    "h3": "三级标题（1.）",
    "h4": "四级标题（（1））",
    "attachment": "附件说明",
    "signature": "发文机关署名",
    "date": "成文日期",
    "note": "附注",
    "attach_head": "附件标识（附件1）",
    "attach_title": "附件标题",
    "cc": "抄送机关",
    "imprint": "印发机关和印发日期",
    "table": "表格",
}
HEAD_ROLES = {"mark", "org_mark", "doc_no", "signer"}
BODY_ROLES = {"body", "h1", "h2", "h3", "h4"}
HEADING_ROLES = {"h1", "h2", "h3", "h4"}

# 常见文种（标题以文种结尾即视为完整标题）
WENZHONG = (
    "决议", "决定", "命令", "公报", "公告", "通告", "意见", "通知", "通报", "报告", "请示", "批复",
    "议案", "函", "纪要", "方案", "办法", "规定", "细则", "要点", "规划", "计划", "总结", "讲话",
    "说明", "决定书", "通知书", "意见书", "建议书", "报告书", "笔录", "呈批表", "审批表", "答复",
    "实施意见", "工作要点", "情况报告", "情况说明", "倡议书", "规则", "制度", "守则", "章程",
)

# ------------------------------------------------------------------ 版式常数（GB/T 9704—2012）

MM = 72 / 25.4                    # 1mm = 2.835pt
LINE_PT = 28.95                   # 版心 225mm ÷ 22 行（取 28.95 磅，22 行不溢出版心）
LINE_TWIPS = 579
CHAR_PT = 156 * MM / 28           # 版心 156mm ÷ 28 字 ≈ 15.79pt（三号字 16pt 经文档网格压到每行 28 字）
BODY_PT, TITLE_PT, SMALL_PT = 16, 22, 14   # 三号 / 二号 / 四号
RED = "FF0000"

FONTSETS = {
    # 党政机关常用字体；未安装时 Word 会自动替换，文档里仍保留规范字体名
    "gb2312": {"title": "方正小标宋简体", "body": "仿宋_GB2312", "h1": "黑体", "h2": "楷体_GB2312",
               "page": "宋体", "label": "公文标准字体（方正小标宋简体、仿宋_GB2312、楷体_GB2312、黑体）"},
    "system": {"title": "方正小标宋简体", "body": "仿宋", "h1": "黑体", "h2": "楷体",
               "page": "宋体", "label": "Windows 自带字体（仿宋、楷体、黑体；标题仍用方正小标宋简体）"},
}

FORMAT_SUMMARY = [
    "纸张 A4（210mm×297mm），上白边 37mm、下白边 35mm、左白边 28mm、右白边 26mm，版心 156mm×225mm。",
    "文档网格每页 22 行、每行 28 字，正文行距固定值 28.95 磅。",
    "标题二号方正小标宋简体，居中；标题下空一行编排主送机关，主送机关顶格、后标全角冒号。",
    "正文三号仿宋，首行缩进二字；结构层次第一层「一、」黑体，第二层「（一）」楷体，第三层「1.」、第四层「（1）」仿宋。",
    "附件说明在正文下空一行左空二字编排，多个附件按「1.」「2.」编号，名称回行与上一行名称首字对齐，名称后不加标点。",
    "发文机关署名与成文日期按 GB/T 9704—2012 7.3.5 编排；成文日期用阿拉伯数字标全年月日，月、日不编虚位。",
    "页码四号半角宋体阿拉伯数字，左右各一条一字线，单页码居右空一字，双页码居左空一字。",
]

CAVEATS = [
    "本稿未加盖印章，未补造发文字号、成文日期、签发人；盖章时请核对印章与署名、成文日期的相对位置。",
    "红头版头（发文机关标志字号、颜色、间距）、版记位置及信函、命令、纪要等特定格式，须按本单位模板最终核定。",
    "方正小标宋简体、仿宋_GB2312 等字体须在打开文档的电脑上安装，未安装时 Word 会自动替换字体，版面会有差异。",
    "分页、标题回行、末页版记位置请在 Word 中预览确认；本工具不代替人工校读与签发审核。",
]

# ------------------------------------------------------------------ 识别用正则

_CN_NUM = "一二三四五六七八九十"
H1_RE = re.compile(rf"^([{_CN_NUM}]{{1,3}})\s*[、.．,，]\s*")
H2_RE = re.compile(rf"^[（(]\s*([{_CN_NUM}]{{1,3}})\s*[)）]\s*[、.．,，]?\s*")
H3_RE = re.compile(r"^(\d{1,2})\s*(?:[.．](?!\d)|、)\s*")
H4_RE = re.compile(r"^(?:[（(]\s*(\d{1,2})\s*[)）]|(\d{1,2})\s*[)）])\s*[、.．]?\s*")
DATE_CN_RE = re.compile(
    r"^(\d{4}|[〇零○ОO一二三四五六七八九]{4})\s*年\s*(\d{1,2}|[一二三四五六七八九十]{1,2})\s*月\s*"
    r"(\d{1,2}|[一二三四五六七八九十]{1,3})\s*日$")
DATE_SEP_RE = re.compile(r"^(\d{4})\s*[.\-/／．]\s*(\d{1,2})\s*[.\-/／．]\s*(\d{1,2})\s*日?$")
DOC_NO_RE = re.compile(r"^[一-龥A-Za-z]{1,16}\s*[〔\[［(（【]\s*\d{4}\s*[〕\]］)）】]\s*第?\s*\d{1,5}\s*号")
SIGNER_RE = re.compile(r"签\s*发\s*人\s*[:：]\s*(\S.*)$")
ORG_MARK_RE = re.compile(r"^.{2,40}文\s*件$")
MARK_RE = re.compile(r"^(\d{6}|(绝密|机密|秘密)\s*(★\s*\S{1,8})?|特急|加急|特提|平急)$")
ATTACH_NOTE_RE = re.compile(r"^附\s*件\s*[:：]")
ATTACH_HEAD_RE = re.compile(r"^附\s*件\s*\d{0,2}$")
CC_RE = re.compile(r"^抄\s*送\s*[:：]")
IMPRINT_RE = re.compile(r"^(.{2,40}?)\s*(\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)\s*印\s*发$")
NOTE_RE = re.compile(r"^[（(].{2,80}[)）]$")
PAGE_NO_RE = re.compile(r"^(?:[-—–－~\s]*\d{1,4}[-—–－~\s]*|第\s*\d+\s*页(?:\s*[,，/]?\s*共\s*\d+\s*页)?|\d+\s*/\s*\d+|此页无正文)$")

_END_PUNCT = "。！？；：…”’」』）)"


def text_width(s: str) -> float:
    """按字计宽：汉字、全角符号 1 字，半角字符 0.5 字。"""
    return sum(0.5 if ord(c) < 0x2E80 and c not in "—…“”‘’" else 1.0 for c in s)


def heading_level(t: str) -> str | None:
    t = t.strip()
    if H2_RE.match(t):
        return "h2"
    if H4_RE.match(t):
        return "h4"
    if H1_RE.match(t):
        return "h1"
    if H3_RE.match(t):
        return "h3"
    return None


def is_date_line(t: str) -> bool:
    t = t.strip()
    return bool(DATE_CN_RE.match(t) or DATE_SEP_RE.match(t))


# ------------------------------------------------------------------ 文本清理与规范修正

_SP = r"[ \t 　    ]"
_CJK = r"⺀-〿぀-鿿＀-￯—…‘’“”"
_FW_TABLE = {0xFF10 + i: 0x30 + i for i in range(10)}
_FW_TABLE.update({0xFF21 + i: 0x41 + i for i in range(26)})
_FW_TABLE.update({0xFF41 + i: 0x61 + i for i in range(26)})


def clean_spaces(t: str) -> str:
    s = t.replace("​", "").replace("﻿", "").replace("　", " ")
    s = re.sub(rf"^{_SP}+|{_SP}+$", "", s)
    s = re.sub(rf"(?<=[{_CJK}]){_SP}+", "", s)
    s = re.sub(rf"{_SP}+(?=[{_CJK}])", "", s)
    s = re.sub(rf"{_SP}{{2,}}", " ", s)
    return s


def _sub(pat, repl, s, fixes, cat, desc, flags=0):
    new, n = re.subn(pat, repl, s, flags=flags)
    if n and new != s:
        fixes.append((cat, desc, n))
    return new


def fix_punct(s: str, fixes: list) -> str:
    """标点（GB/T 15834—2011）：只做确定性修正。"""
    C = r"一-鿿"
    table = {",": "，", ";": "；", ":": "：", "?": "？", "!": "！"}
    s = _sub(rf"(?<=[{C}）》”」])[ \t]*([,;:?!])[ \t]*(?=[{C}（《“「])", lambda m: table[m.group(1)], s,
             fixes, "标点", "中文语句中的英文标点（, ; : ? !）改为中文标点")
    s = _sub(rf"(?<=[{C}）》”])[ \t]*([,;:?!])[ \t]*$", lambda m: table[m.group(1)], s,
             fixes, "标点", "中文语句中的英文标点（, ; : ? !）改为中文标点")
    # 省略号放在句点替换之前，避免 "..." 被逐个改成 "。"
    s = _sub(r"\.{3,}|。{3,}|[·•]{3,}|…{3,}|(?<!…)…(?!…)", "……", s, fixes, "标点", "省略号统一为「……」")
    s = _sub(rf"(?<=[{C}])\.(?=[{C}]|$)", "。", s, fixes, "标点", "中文语句中的英文句点「.」改为「。」")
    if s.count('"') and s.count('"') % 2 == 0 and re.search(rf"[{C}]", s):
        parts = s.split('"')
        s2 = parts[0] + "".join(("“" if i % 2 else "”") + p for i, p in enumerate(parts[1:], 1))
        fixes.append(("标点", "英文双引号改为中文引号“”", s.count('"') // 2))
        s = s2
    s = _sub(rf"'([^'\n]{{0,40}}[{C}][^'\n]{{0,40}})'", r"‘\1’", s, fixes, "标点", "英文单引号改为中文引号‘’")
    s = _sub(rf"\(([^()（）\n]*[{C}][^()（）\n]*)\)", r"（\1）", s, fixes, "标点", "中文语句中的英文括号改为中文括号（）")
    s = _sub(r"（([^()（）\n]*)\)|\(([^()（）\n]*)）", lambda m: "（" + (m.group(1) if m.group(1) is not None else m.group(2)) + "）",
             s, fixes, "标点", "中英文括号混用，统一为中文括号（）")
    s = _sub(r"<<([^<>\n]{1,60})>>", r"《\1》", s, fixes, "标点", "「<< >>」改为书名号《》")
    s = _sub(r"([，。；：、！？])\1+", r"\1", s, fixes, "标点", "删除重复标点")
    s = _sub(r"[，、]([。；：！？])|([。；：！？])[，、]", lambda m: m.group(1) or m.group(2), s,
             fixes, "标点", "删除叠用的逗号 / 顿号（如「，。」）")
    s = _sub(r"》\s*、\s*《", "》《", s, fixes, "标点", "并列的书名号之间不用顿号（GB/T 15834 4.5.3.5）")
    s = _sub(r"”\s*、\s*“", "”“", s, fixes, "标点", "并列的引号之间不用顿号（GB/T 15834 4.5.3.5）")
    s = _sub(r"(\d+\s*[年月日])\s*[-–~～]\s*(?=\d)", r"\1—", s, fixes, "标点", "时间起止用一字线「—」")
    return s


# 只收「上下文足以确定」的用词修正；的 / 地 / 得 等需要理解语义的，只作提示（见 suggest_checks）
_WORDING = [
    (r"截止(?=\s*(?:到)?\s*(?:\d{4}\s*年|\d{1,2}\s*月\s*\d{1,2}\s*日|今年|本年|目前|当前|发稿))", "截至",
     "表示到某一时间为止用「截至」"),
    (r"处于(?=(?:党内)?(?:警告|严重警告|记过|记大过|降级|撤职|开除|留党察看|罚款|拘留))", "处以", "处分表述用「处以」"),
    (r"反应(?=(?:情况|问题|意见|线索|诉求|群众呼声))", "反映", "报告情况、问题用「反映」"),
    (r"权利(?=(?:机关|部门|寻租|滥用|清单|运行|监督|集中))", "权力", "公权力表述用「权力」"),
    (r"必需(?=(?:坚持|加强|严格|认真|按照|依照|依法|做到|确保|履行|落实|遵守|提高|立即|及时|如实|高度))", "必须",
     "后接动词的「必需」改为「必须」"),
]


def fix_wording(s: str, fixes: list) -> str:
    for pat, repl, desc in _WORDING:
        s = _sub(pat, repl, s, fixes, "用词", desc)
    return s


_SUGGEST = [
    (re.compile(r"(?:做|办|干|执行|完成|处理|落实|开展|推进|抓|写|讲)的(?=很|较为|非常|十分|比较|相当|不够|还不够)"),
     "动词后接程度补语一般用「得」（如「落实得很好」），请核对"),
    (re.compile(r"(?:认真|仔细|深入|全面|切实|扎实|积极|主动|严肃|坚决|自觉|集中)的(?=开展|推进|落实|做好|抓好|贯彻|执行|整改|查处|部署|学习|对照)"),
     "修饰动词的状语一般用「地」（如「认真地开展」），请核对"),
]


def suggest_checks(full: str) -> list[dict]:
    out = []
    for pat, msg in _SUGGEST:
        for m in pat.finditer(full):
            out.append({"level": "info", "category": "规范表述", "pos": m.start(), "len": len(m.group(0)),
                        "message": f"「{m.group(0)}」{msg}"})
    return out


_CN_DIGIT = {"〇": 0, "零": 0, "○": 0, "О": 0, "O": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
             "六": 6, "七": 7, "八": 8, "九": 9}


def _cn_small(s: str) -> int | None:
    if s.isdigit():
        return int(s)
    try:
        if s == "十":
            return 10
        if s.startswith("十"):
            return 10 + _CN_DIGIT[s[1]]
        if "十" in s:
            a, _, b = s.partition("十")
            return _CN_DIGIT[a] * 10 + (_CN_DIGIT[b] if b else 0)
        return _CN_DIGIT[s] if len(s) == 1 else None
    except KeyError:
        return None


def std_date(t: str) -> str | None:
    """各种写法的日期 → 「2026年1月5日」（GB/T 9704 7.3.5：阿拉伯数字标全年月日，月、日不编虚位）。"""
    t = t.strip()
    m = DATE_CN_RE.match(t) or DATE_SEP_RE.match(t)
    if not m:
        return None
    y, mo, d = m.group(1), m.group(2), m.group(3)
    if not y.isdigit():
        try:
            y = "".join(str(_CN_DIGIT[c]) for c in y)
        except KeyError:
            return None
    mo_i, d_i = _cn_small(mo), _cn_small(d)
    if not mo_i or not d_i or not 1 <= mo_i <= 12 or not 1 <= d_i <= 31:
        return None
    return f"{int(y)}年{mo_i}月{d_i}日"


def normalize(text: str, role: str) -> tuple[str, list[tuple[str, str, int]]]:
    """单段规范修正。返回 (新文本, [(类别, 说明, 处数)])。

    顺序：全角数字 → 空格 → 本段角色的序数 / 前缀 → 标点 → 用词 → 本段角色的结尾规则。
    序数必须在标点之前处理，否则「一.总体要求」会先被当成句点改成「一。」。
    """
    fixes: list[tuple[str, str, int]] = []
    s = text
    fw = s.translate(_FW_TABLE)
    if fw != s:
        fixes.append(("数字", "全角数字 / 字母改为半角", sum(1 for a, b in zip(s, fw) if a != b)))
        s = fw
    if role == "imprint":
        m = IMPRINT_RE.match(clean_spaces(s))
        if m:
            raw_date = re.sub(r"\s", "", m.group(2))
            date = std_date(raw_date) or raw_date
            if date != raw_date:
                fixes.append(("版记", "印发日期用阿拉伯数字标全，月、日不编虚位", 1))
            return f"{clean_spaces(m.group(1))}\t{date}印发", fixes
    cs = clean_spaces(s)
    if cs != s:
        fixes.append(("空格", "删除多余空格（公文不用空格调整字距或缩进）", 1))
        s = cs
    if role == "table":
        return s, fixes

    def prefix(pat, repl, desc, cat="层次序数"):
        nonlocal s
        new = pat.sub(repl, s, count=1)
        if new != s:
            fixes.append((cat, desc, 1))
            s = new

    if role == "h1":
        prefix(H1_RE, lambda m: m.group(1) + "、", "第一层序数规范为「一、」")
    elif role == "h2":
        prefix(H2_RE, lambda m: f"（{m.group(1)}）", "第二层序数规范为「（一）」，序数后不加顿号")
    elif role == "h3":
        prefix(H3_RE, lambda m: f"{m.group(1)}.", "第三层序数规范为「1.」")
    elif role == "h4":
        prefix(H4_RE, lambda m: f"（{m.group(1) or m.group(2)}）", "第四层序数规范为「（1）」，序数后不加顿号")
    elif role == "attachment":
        prefix(re.compile(r"^附\s*件\s*[:：]\s*(?:(\d{1,2})\s*(?:[.．、](?!\d))\s*)?"),
               lambda m: "附件：" + (m.group(1) + "." if m.group(1) else ""),
               "附件说明规范为「附件：1.名称」", "附件说明")
        prefix(re.compile(r"^(\d{1,2})\s*(?:[.．、](?!\d))\s*"), lambda m: m.group(1) + ".",
               "附件顺序号用「1.」「2.」", "附件说明")
    elif role in ("title", "attach_title"):
        prefix(re.compile(r"\s*[。．.，,；;]+$"), "", "标题末尾不加标点", "标题")
    elif role == "cc":
        prefix(re.compile(r"^抄\s*送\s*[:：]\s*"), "抄送：", "「抄送」后标全角冒号", "版记")
    elif role == "signer":
        prefix(re.compile(r"签发人\s*:\s*"), "签发人：", "「签发人」后标全角冒号", "签发人")
    elif role == "doc_no":
        prefix(re.compile(r"[\[［(（【]\s*(\d{4})\s*[\]］)）】]"), r"〔\1〕",
               "发文字号年份用六角括号〔〕（GB/T 9704 7.2.4）", "发文字号")
        prefix(re.compile(r"〔(\d{4})〕\s*第\s*0*(\d+)\s*号|〔(\d{4})〕\s*0+(\d+)\s*号"),
               lambda m: f"〔{m.group(1) or m.group(3)}〕{m.group(2) or m.group(4)}号",
               "发文字号序号不编虚位、不加「第」字（GB/T 9704 7.2.4）", "发文字号")

    s = fix_punct(s, fixes)
    s = fix_wording(s, fixes)

    if role == "recipient":
        if not s.endswith("："):
            s = re.sub(r"[：:，,。；;]+$", "", s) + "："
            fixes.append(("主送机关", "主送机关后标全角冒号", 1))
    elif role == "date":
        d = std_date(s)
        if d and d != s:
            fixes.append(("成文日期", "成文日期用阿拉伯数字标全年月日，月、日不编虚位（GB/T 9704 7.3.5）", 1))
            s = d
    elif role == "attachment":
        s = _sub(r"[。；;，,、.]+$", "", s, fixes, "附件说明", "附件名称后不加标点")
    elif role == "cc":
        new = re.sub(r"[；;，,、.]+$", "", s)
        if not new.endswith("。"):
            new += "。"
        if new != s:
            fixes.append(("版记", "最后一个抄送机关后标句号", 1))
            s = new
    return s, fixes


# ------------------------------------------------------------------ 素材导入

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MC_NS = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"


def _decode_text(data: bytes) -> str:
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="ignore")


def _cn_numeral(n: int) -> str:
    d = "零一二三四五六七八九"
    if n <= 0:
        return str(n)
    if n < 10:
        return d[n]
    if n < 20:
        return "十" + (d[n - 10] if n > 10 else "")
    if n < 100:
        return d[n // 10] + "十" + (d[n % 10] if n % 10 else "")
    return str(n)


def _roman(n: int) -> str:
    vals = [(1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"), (50, "L"),
            (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")]
    out = ""
    for v, s in vals:
        while n >= v:
            out += s
            n -= v
    return out


class _Numbering:
    """把 Word 自动编号还原成文字（python-docx 读段落文本时不含自动编号）。"""

    def __init__(self, doc):
        self.levels: dict[str, dict[int, tuple[str, str, int]]] = {}
        self.counters: dict[str, dict[int, int]] = {}
        self.styles: dict[str, tuple[str | None, str | None, str | None]] = {}
        self.used = False
        try:
            st = doc.styles.element
            for s in st.findall(W_NS + "style"):
                sid = s.get(W_NS + "styleId")
                based = s.find(W_NS + "basedOn")
                np_ = s.find(f"{W_NS}pPr/{W_NS}numPr")
                nid = ilvl = None
                if np_ is not None:
                    n_el, l_el = np_.find(W_NS + "numId"), np_.find(W_NS + "ilvl")
                    nid = n_el.get(W_NS + "val") if n_el is not None else None
                    ilvl = l_el.get(W_NS + "val") if l_el is not None else None
                self.styles[sid] = (nid, ilvl, based.get(W_NS + "val") if based is not None else None)
        except Exception:
            pass
        try:
            el = doc.part.numbering_part.element
        except Exception:
            return
        abstract: dict[str, dict[int, tuple[str, str, int]]] = {}
        for an in el.findall(W_NS + "abstractNum"):
            lv = {}
            for l in an.findall(W_NS + "lvl"):
                il = int(l.get(W_NS + "ilvl", "0"))
                fmt, txt, start = l.find(W_NS + "numFmt"), l.find(W_NS + "lvlText"), l.find(W_NS + "start")
                lv[il] = (fmt.get(W_NS + "val") if fmt is not None else "decimal",
                          txt.get(W_NS + "val") if txt is not None else "",
                          int(start.get(W_NS + "val")) if start is not None else 1)
            abstract[an.get(W_NS + "abstractNumId")] = lv
        for n in el.findall(W_NS + "num"):
            a = n.find(W_NS + "abstractNumId")
            if a is None:
                continue
            lv = dict(abstract.get(a.get(W_NS + "val"), {}))
            for ov in n.findall(W_NS + "lvlOverride"):
                so = ov.find(W_NS + "startOverride")
                il = int(ov.get(W_NS + "ilvl", "0"))
                if so is not None and il in lv:
                    f, t, _ = lv[il]
                    lv[il] = (f, t, int(so.get(W_NS + "val")))
            self.levels[n.get(W_NS + "numId")] = lv

    def _style_num(self, sid, depth=0):
        if not sid or depth > 6 or sid not in self.styles:
            return None, None
        nid, ilvl, based = self.styles[sid]
        if nid:
            return nid, ilvl
        return self._style_num(based, depth + 1)

    @staticmethod
    def _fmt(n: int, fmt: str) -> str:
        if fmt in ("chineseCounting", "chineseCountingThousand", "ideographTraditional", "japaneseCounting",
                   "taiwaneseCounting", "taiwaneseCountingThousand", "chineseLegalSimplified"):
            return _cn_numeral(n)
        if fmt == "lowerLetter":
            return chr(0x60 + (n - 1) % 26 + 1)
        if fmt == "upperLetter":
            return chr(0x40 + (n - 1) % 26 + 1)
        if fmt == "lowerRoman":
            return _roman(n).lower()
        if fmt == "upperRoman":
            return _roman(n)
        if fmt in ("decimalEnclosedCircle", "decimalEnclosedCircleChinese") and 1 <= n <= 20:
            return chr(0x2460 + n - 1)
        return str(n)

    def label(self, p) -> str:
        ppr = p.find(W_NS + "pPr")
        nid = ilvl = None
        if ppr is not None:
            np_ = ppr.find(W_NS + "numPr")
            if np_ is not None:
                n_el, l_el = np_.find(W_NS + "numId"), np_.find(W_NS + "ilvl")
                nid = n_el.get(W_NS + "val") if n_el is not None else None
                ilvl = l_el.get(W_NS + "val") if l_el is not None else None
            if nid is None:
                ps = ppr.find(W_NS + "pStyle")
                if ps is not None:
                    nid, sl = self._style_num(ps.get(W_NS + "val"))
                    ilvl = ilvl or sl
        if not nid or nid == "0" or nid not in self.levels:
            return ""
        il = int(ilvl or 0)
        lv = self.levels[nid]
        if il not in lv:
            return ""
        fmt, txt, start = lv[il]
        if fmt in ("bullet", "none"):
            return ""
        cnt = self.counters.setdefault(nid, {})
        cnt[il] = cnt.get(il, start - 1) + 1
        for deeper in [k for k in cnt if k > il]:
            del cnt[deeper]
        out = txt
        for k in range(9):
            if f"%{k + 1}" in out:
                f2, _, s2 = lv.get(k, ("decimal", "", 1))
                out = out.replace(f"%{k + 1}", self._fmt(cnt.get(k, s2), f2))
        self.used = True
        return out


_SKIP_TAGS = {W_NS + "del", W_NS + "pPr", W_NS + "rPr", W_NS + "drawing", W_NS + "pict", W_NS + "object",
              MC_NS + "AlternateContent", W_NS + "txbxContent", W_NS + "moveFrom", W_NS + "commentReference"}


def _p_text(el, flags: dict) -> str:
    parts: list[str] = []

    def walk(e):
        for c in e:
            t = c.tag
            if t in _SKIP_TAGS:
                if t in (W_NS + "drawing", W_NS + "pict", MC_NS + "AlternateContent", W_NS + "object"):
                    flags["objects"] = flags.get("objects", 0) + 1
                if t == W_NS + "del":
                    flags["revisions"] = True
                continue
            if t == W_NS + "t":
                parts.append(c.text or "")
            elif t == W_NS + "tab":
                parts.append("\t")
            elif t in (W_NS + "br", W_NS + "cr"):
                if c.get(W_NS + "type") not in ("page", "column"):
                    parts.append("\n")
            elif t == W_NS + "noBreakHyphen":
                parts.append("-")
            else:
                if t == W_NS + "ins":
                    flags["revisions"] = True
                walk(c)

    walk(el)
    return "".join(parts)


def _docx_blocks(data: bytes) -> tuple[list[dict], list[str]]:
    from docx import Document as Docx
    d = Docx(io.BytesIO(data))
    num = _Numbering(d)
    flags: dict = {}
    blocks: list[dict] = []

    def add_para(p_el):
        text = num.label(p_el) + _p_text(p_el, flags)
        for line in text.split("\n"):
            blocks.append({"kind": "p", "text": line})

    def add_table(tbl):
        rows = []
        for tr in tbl.findall(W_NS + "tr"):
            cells = []
            for tc in tr.findall(W_NS + "tc"):
                vm = tc.find(f"{W_NS}tcPr/{W_NS}vMerge")
                if vm is not None and vm.get(W_NS + "val") in (None, "continue"):
                    cells.append("")
                    continue
                cells.append(clean_spaces(" ".join(_p_text(p, flags).replace("\n", " ")
                                                   for p in tc.iter(W_NS + "p"))))
            if any(c.strip() for c in cells):
                rows.append(cells)
        if rows:
            blocks.append({"kind": "table", "rows": rows, "text": ""})

    def walk_body(container):
        for child in container:
            if child.tag == W_NS + "p":
                add_para(child)
            elif child.tag == W_NS + "tbl":
                add_table(child)
            elif child.tag == W_NS + "sdt":
                content = child.find(W_NS + "sdtContent")
                if content is not None:
                    walk_body(content)

    walk_body(d.element.body)
    warns = []
    if num.used:
        warns.append("原稿使用了 Word 自动编号，已按编号格式还原为文字序号，请核对层次序数。")
    if flags.get("revisions"):
        warns.append("原稿含修订痕迹，已按「接受全部修订」后的文字导入。")
    if flags.get("objects"):
        warns.append(f"原稿含 {flags['objects']} 处图片 / 文本框 / 对象，其中的文字未导入，请人工核对。")
    try:
        if any(p.text.strip() for s in d.sections for h in (s.header, s.footer) for p in h.paragraphs):
            warns.append("原稿页眉页脚中的文字未导入（输出时按公文标准重新编排页码）。")
    except Exception:
        pass
    return blocks, warns


def _md_strip(line: str) -> str:
    s = re.sub(r"^\s{0,3}#{1,6}\s+", "", line)
    s = re.sub(r"^\s{0,3}>\s?", "", s)
    s = re.sub(r"^\s*[-*+]\s+(?=\S)", "", s)
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"(\*\*|__)(.+?)\1", r"\2", s)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    return s


def _looks_hard_wrapped(lines: list[str]) -> bool:
    ne = [l.strip() for l in lines if l.strip()]
    if len(ne) < 6:
        return False
    lens = sorted(len(l) for l in ne)
    width = lens[int(len(lens) * 0.8)]
    if width < 18:
        return False
    wrapped = sum(1 for l in ne if len(l) >= width * 0.85 and l[-1] not in _END_PUNCT)
    return wrapped / len(ne) >= 0.3


def _is_struct_line(s: str) -> bool:
    return bool(heading_level(s) or is_date_line(s) or ATTACH_NOTE_RE.match(s) or CC_RE.match(s)
                or ATTACH_HEAD_RE.match(s) or DOC_NO_RE.match(s))


def reflow(lines: list[str]) -> list[str]:
    """合并 PDF / 图片识别 / 网页复制造成的硬回行。"""
    ne = [l.strip() for l in lines if l.strip()]
    if not ne:
        return []
    lens = sorted(len(l) for l in ne)
    width = max(12, lens[int(len(lens) * 0.8)])
    out: list[str] = []
    buf, last = "", ""
    for l in lines:
        s = l.strip()
        if not s:
            if buf:
                out.append(buf)
            buf, last = "", ""
            continue
        if buf and len(last) >= width * 0.85 and last[-1] not in _END_PUNCT and not _is_struct_line(s):
            buf += s
        else:
            if buf:
                out.append(buf)
            buf = s
        last = s
    if buf:
        out.append(buf)
    return out


def text_blocks(text: str, *, markdown: bool = False, force_reflow: bool = False) -> tuple[list[dict], list[str]]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    warns: list[str] = []
    lines = [l for l in lines if not PAGE_NO_RE.match(l.strip()) or not l.strip()]
    blocks: list[dict] = []
    table: list[list[str]] = []

    def flush_table():
        if table:
            blocks.append({"kind": "table", "rows": [r[:] for r in table], "text": ""})
            table.clear()

    para_lines: list[str] = []
    do_reflow = force_reflow or _looks_hard_wrapped(lines)

    def flush_paras():
        if not para_lines:
            return
        for l in (reflow(para_lines) if do_reflow else para_lines):
            if l.strip():
                blocks.append({"kind": "p", "text": l})
        para_lines.clear()

    for raw in lines:
        s = raw.strip()
        if re.match(r"^\|.*\|$", s) and s.count("|") >= 3:
            flush_paras()
            if re.match(r"^\|[\s:|-]+\|$", s):
                continue
            table.append([clean_spaces(c) for c in s.strip("|").split("|")])
            continue
        flush_table()
        if markdown:
            if re.match(r"^\s*([-*_])\s*\1\s*\1[\s\-*_]*$", s):
                continue
            raw = _md_strip(raw)
        para_lines.append(raw)
    flush_table()
    flush_paras()
    if do_reflow and not force_reflow:
        warns.append("检测到按固定宽度断行的文本，已把被截断的行合并为段落，请核对段落划分。")
    return blocks, warns


def import_material(data: bytes | None, filename: str = "", text: str | None = None) -> dict:
    """素材 → 段落块。支持 .docx / .txt / .md / .pdf / 图片（经识别服务）/ 直接粘贴的文本。"""
    warnings: list[str] = []
    name = filename or "粘贴文本"
    ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    if data is None:
        raw = (text or "").encode("utf-8")
        blocks, w = text_blocks(text or "", markdown=bool(re.search(r"^\s{0,3}(#{1,6}\s|\|.*\|\s*$)", text or "", re.M)))
        ftype = "text"
    else:
        raw = data
        if ext in ("docx", "doc", "wps") and data[:2] == b"PK":
            blocks, w = _docx_blocks(data)
            ftype = "docx"
        elif ext in ("doc", "wps"):
            raise ValueError("暂不支持旧版 .doc / .wps 格式，请在 Word 或 WPS 中「另存为」.docx 后导入")
        elif ext in ("txt", "md", "markdown"):
            blocks, w = text_blocks(_decode_text(data), markdown=ext != "txt")
            ftype = ext
        elif ext == "pdf":
            from app.rag.pdf_extract import extract_pdf
            res = extract_pdf(data, name)
            if res.get("encrypted"):
                raise ValueError(res.get("note") or "PDF 已加密，请先解除密码")
            blocks, w = text_blocks(res.get("text") or "", force_reflow=True)
            ftype = "pdf"
            if any(p.get("ocr") for p in res.get("pages") or []):
                w.append("PDF 含扫描页，文字经识别服务识别，可能存在识别错字，请逐段核对。")
        elif ext in ("jpg", "jpeg", "png", "bmp", "tif", "tiff", "webp"):
            from app.routers.ocr import ocr_image_bytes
            blocks, w = text_blocks(ocr_image_bytes(data), force_reflow=True)
            ftype = "image"
            w.append("图片文字经识别服务识别，可能存在识别错字，请逐段核对。")
        else:
            raise ValueError("支持的素材格式：.docx、.pdf、.txt、.md、图片（.jpg / .png），或直接粘贴文本")
    warnings += w
    out = []
    for b in blocks:
        if b["kind"] == "table":
            out.append({"kind": "table", "rows": b["rows"], "text": "", "orig": ""})
        elif b["text"].strip() and not PAGE_NO_RE.match(b["text"].strip()):
            out.append({"kind": "p", "text": b["text"].rstrip(), "orig": b["text"].rstrip()})
    if len(out) > 3000:
        out = out[:3000]
        warnings.append("素材超过 3000 段，仅导入前 3000 段。")
    return {"blocks": out, "warnings": warnings,
            "source": {"name": name, "type": ftype, "sha256": hashlib.sha256(raw).hexdigest(),
                       "chars": sum(len(b.get("text") or "") for b in out)}}


# ------------------------------------------------------------------ 要素识别

def _is_recipient(t: str) -> bool:
    if not t.endswith(("：", ":")):
        return False
    core = t[:-1].strip()
    if not core or len(core) > 80 or re.search(r"[。；！？]", core):
        return False
    return not re.search(r"如下|现将|现就|根据|按照|为了|为进一步|经研究|特此|有关事项|情况|问题|时间|地点|事由", core)


def _is_sig_candidate(t: str) -> bool:
    t = t.strip()
    return (2 <= len(t) <= 40 and not re.search(r"[。；！？，：:,.;!?…）)”]$", t) and "：" not in t
            and not re.match(r"^(特此|此复|此致|妥否|当否|以上|请|附件|联系人|联系电话)", t)
            and not heading_level(t) and not is_date_line(t) and not ATTACH_NOTE_RE.match(t))


def classify(blocks: list[dict]) -> list[dict]:
    """逐段识别公文要素，写入 block['role'] / block['auto_role']。"""
    n = len(blocks)
    roles: list[str | None] = [None] * n
    txt = [(b.get("text") or "").strip() for b in blocks]
    for k, b in enumerate(blocks):
        if b.get("kind") == "table":
            roles[k] = "table"

    i = 0
    # 1) 版头：份号 / 密级 / 紧急程度、发文机关标志、发文字号、签发人
    while i < n and i < 8 and roles[i] is None:
        t = txt[i]
        if MARK_RE.match(t.replace(" ", "")):
            roles[i] = "mark"
        elif ORG_MARK_RE.match(t) and not t.startswith("关于") and len(t) <= 40:
            roles[i] = "org_mark"
        elif DOC_NO_RE.match(t):
            roles[i] = "doc_no"
        elif SIGNER_RE.match(t) and t.startswith("签"):
            roles[i] = "signer"
        else:
            break
        i += 1

    # 2) 标题：开头连续的短行，到文种为止
    title_idx: list[int] = []
    while i < n and roles[i] is None:
        t = txt[i]
        if (not t or len(t) > 60 or heading_level(t) or is_date_line(t) or t[-1] in "。；！？"
                or _is_recipient(t) or ATTACH_NOTE_RE.match(t)):
            break
        if title_idx:
            joined = "".join(txt[j] for j in title_idx)
            if joined.endswith(WENZHONG) or len(joined) + len(t) > 90:
                break
        title_idx.append(i)
        i += 1
        if len(title_idx) >= 4:
            break
    if len(title_idx) > 1 and not "".join(txt[j] for j in title_idx).endswith(WENZHONG):
        # 没以文种结尾：只把第一行当标题，其余回到正文（可在界面上调整）
        i = title_idx[0] + 1
        title_idx = title_idx[:1]
    for j in title_idx:
        roles[j] = "title"

    # 3) 主送机关：标题后的第一段
    if i < n and roles[i] is None and _is_recipient(txt[i]):
        roles[i] = "recipient"
        i += 1

    # 4) 正文、附件说明、落款、附注、附件、版记
    state = "body"
    k = i
    while k < n:
        if roles[k] is not None:
            k += 1
            continue
        t = txt[k]
        if CC_RE.match(t):
            roles[k], state = "cc", "body"
        elif IMPRINT_RE.match(clean_spaces(t)):
            roles[k], state = "imprint", "body"
        elif ATTACH_HEAD_RE.match(t.replace(" ", "")) and k > i:
            roles[k], state = "attach_head", "body"
            # 附件标识后紧跟的短行为附件标题
            m = k + 1
            got = 0
            while m < n and roles[m] is None and got < 3:
                tt = txt[m]
                if not tt or len(tt) > 60 or tt[-1] in "。；！？：" or heading_level(tt):
                    break
                roles[m] = "attach_title"
                got += 1
                m += 1
                if tt.endswith(WENZHONG):
                    break
            k = m
            continue
        elif ATTACH_NOTE_RE.match(t):
            roles[k], state = "attachment", "attach"
        elif state == "attach" and re.match(r"^\d{1,2}\s*[.．、](?!\d)", t) and len(t) <= 100 and not t.endswith("。"):
            roles[k] = "attachment"
        elif is_date_line(t):
            roles[k], state = "date", "body"
        elif NOTE_RE.match(t) and k > 0 and roles[k - 1] in ("date", "note"):
            roles[k], state = "note", "body"
        else:
            roles[k], state = (heading_level(t) or "body"), "body"
        k += 1

    # 5) 发文机关署名：成文日期之上的短行（联合行文时可有多行）
    for k in range(n):
        if roles[k] != "date":
            continue
        m = k - 1
        got = 0
        while m >= 0 and got < 3 and roles[m] == "body" and _is_sig_candidate(txt[m]):
            roles[m] = "signature"
            got += 1
            m -= 1

    for k, b in enumerate(blocks):
        b["role"] = roles[k] or "body"
        b["auto_role"] = b["role"]
    return blocks


def header_of(blocks: list[dict]) -> dict:
    h = {"org_mark": "", "doc_no": "", "signer": "", "marks": []}
    for b in blocks:
        r, t = b.get("role"), (b.get("text") or "").strip()
        if r == "org_mark" and not h["org_mark"]:
            h["org_mark"] = t
        elif r == "doc_no" and not h["doc_no"]:
            m = re.search(r"\s*(签\s*发\s*人\s*[:：].*)$", t)
            if m:
                h["signer"] = SIGNER_RE.search(m.group(1)).group(1).strip()
                t = t[:m.start()].strip()
            h["doc_no"] = t
        elif r == "signer" and not h["signer"]:
            m = SIGNER_RE.search(t)
            h["signer"] = m.group(1).strip() if m else t
        elif r == "mark":
            h["marks"].append(t)
    return h


def standardize(blocks: list[dict]) -> tuple[list[dict], list[dict]]:
    """对每段做规范修正；返回 (blocks, 修正汇总)。block['reasons'] 记录本段修正说明。"""
    summary: Counter = Counter()
    for b in blocks:
        if b.get("kind") == "table":
            rows = []
            for r in b.get("rows") or []:
                rows.append([normalize(c, "table")[0] for c in r])
            b["rows"] = rows
            b.setdefault("reasons", [])
            continue
        if b.get("locked"):
            continue
        new, fixes = normalize(b.get("text") or "", b.get("role") or "body")
        b["text"] = new
        reasons = list(b.get("reasons") or [])
        for cat, desc, cnt in fixes:
            summary[(cat, desc)] += cnt
            if desc not in reasons:
                reasons.append(desc)
        b["reasons"] = reasons
    return blocks, [{"type": c, "desc": d, "count": n} for (c, d), n in summary.most_common()]


# ------------------------------------------------------------------ 结构校验

def _seq_issues(blocks: list[dict]) -> list[dict]:
    """层次序数：每一层在上一层内从 1 起连续编号。"""
    items = []
    level_of = {"h1": 1, "h2": 2, "h3": 3, "h4": 4}
    counters = {1: 0, 2: 0, 3: 0, 4: 0}
    pats = {1: H1_RE, 2: H2_RE, 3: H3_RE, 4: H4_RE}
    for bi, b in enumerate(blocks):
        r = b.get("role")
        if r == "attach_head":
            counters = {1: 0, 2: 0, 3: 0, 4: 0}
            continue
        if r not in level_of:
            continue
        lv = level_of[r]
        m = pats[lv].match((b.get("text") or "").strip())
        if not m:
            items.append({"level": "warn", "category": "层次序数", "block": bi,
                          "message": f"该段设为「{ROLE_LABELS[r]}」，但开头不是对应的序数，请核对层级"})
            continue
        raw = next(g for g in m.groups() if g)
        val = int(raw) if raw.isdigit() else _cn_small(raw)
        expect = counters[lv] + 1
        if val is not None and val != expect:
            items.append({"level": "warn", "category": "层次序数", "block": bi,
                          "message": f"{ROLE_LABELS[r].split('（')[0]}序数疑似不连续：此处应为第 {expect} 项，实际为「{raw}」"})
        counters[lv] = val or expect
        for deeper in range(lv + 1, 5):
            counters[deeper] = 0
    return items


def check_structure(blocks: list[dict]) -> list[dict]:
    items: list[dict] = []
    roles = [b.get("role") for b in blocks]
    idx = {r: [i for i, x in enumerate(roles) if x == r] for r in set(roles)}
    titles = idx.get("title", [])
    title = "".join((blocks[i].get("text") or "") for i in titles)

    def add(level, cat, msg, block=-1):
        items.append({"level": level, "category": cat, "message": msg, "block": block})

    if not titles:
        add("error", "公文要素", "未识别到标题。请在左侧把标题所在段落设为「标题」，或补写标题（发文机关 + 事由 + 文种）")
    else:
        bad = re.findall(r"[。，；：！？,;:!?]", title)
        if bad:
            add("warn", "标题", f"标题中使用了「{''.join(dict.fromkeys(bad))}」。标题除法规、规章名称加书名号外，一般不用标点符号", titles[0])
        if not title.endswith(WENZHONG):
            add("info", "标题", "标题未以文种（通知、报告、请示、决定、意见、函等）结尾，请核对", titles[0])
        if len(title) > 80:
            add("warn", "标题", f"标题较长（{len(title)} 字），建议精简", titles[0])
    recips = idx.get("recipient", [])
    if title.endswith(("请示", "批复", "函")) and not recips:
        add("warn", "公文要素", "请示、批复、函一般应写明主送机关（标题下空一行顶格编排）", titles[0] if titles else -1)
    if title.endswith("请示") and recips:
        rt = blocks[recips[0]].get("text") or ""
        if re.search(r"[、，,]", rt):
            add("warn", "行文规则", "请示一般只写一个主送机关，需要同时送其他机关的，用抄送形式", recips[0])
    if title.endswith("报告"):
        body = "\n".join(blocks[i].get("text") or "" for i in range(len(blocks)) if roles[i] in BODY_ROLES)
        m = re.search(r"妥否，?请批示|请予批准|请审批|请批复|请予审批", body)
        if m:
            add("warn", "行文规则", f"报告中出现「{m.group(0)}」：报告中不得夹带请示事项，需要请示的应另行请示")
    items += _seq_issues(blocks)

    dates = idx.get("date", [])
    sigs = idx.get("signature", [])
    if not dates:
        add("warn", "落款", "未识别到成文日期（落款处应有「YYYY年M月D日」）；内部文书确无落款的可忽略")
    if dates and not sigs:
        add("info", "落款", "未识别到发文机关署名，请核对成文日期上方是否应写发文机关", dates[0])
    att = idx.get("attachment", [])
    heads = idx.get("attach_head", [])
    if att and dates and att[0] > dates[0] and (not heads or att[0] < heads[0]):
        add("warn", "附件说明", "附件说明应编排在正文之下、发文机关署名之上", att[0])
    if heads and not att:
        add("warn", "附件说明", "正文后附有附件，但正文下未写附件说明（附件：1.名称）", heads[0])
    if att and heads:
        n_listed = sum(1 for i in att if re.match(r"^(附件：)?\d{1,2}\.", (blocks[i].get("text") or ""))) or 1
        if n_listed != len(heads):
            add("warn", "附件说明", f"附件说明列了 {n_listed} 个附件，正文后附有 {len(heads)} 个附件，请核对附件顺序号与名称", att[0])
    for i in heads:
        t = (blocks[i].get("text") or "").replace(" ", "")
        if len(heads) > 1 and t == "附件":
            add("info", "附件", "有多个附件时，附件标识应带序号（如「附件1」）", i)
    if "cc" in idx and "imprint" not in idx:
        add("info", "版记", "有抄送机关但未写印发机关和印发日期（版记末行）", idx["cc"][0])
    return items


# ------------------------------------------------------------------ Word 生成

_PPR_SEQ = ["pStyle", "keepNext", "keepLines", "pageBreakBefore", "framePr", "widowControl", "numPr",
            "suppressLineNumbers", "pBdr", "shd", "tabs", "suppressAutoHyphens", "kinsoku", "wordWrap",
            "overflowPunct", "topLinePunct", "autoSpaceDE", "autoSpaceDN", "bidi", "adjustRightInd",
            "snapToGrid", "spacing", "ind", "contextualSpacing", "mirrorIndents", "suppressOverlap", "jc",
            "textDirection", "textAlignment", "textboxTightWrap", "outlineLvl", "divId", "cnfStyle", "rPr",
            "sectPr", "pPrChange"]
_TBLPR_SEQ = ["tblStyle", "tblpPr", "tblOverlap", "bidiVisual", "tblStyleRowBandSize", "tblStyleColBandSize",
              "tblW", "jc", "tblCellSpacing", "tblInd", "tblBorders", "shd", "tblLayout", "tblCellMar", "tblLook"]


def _insert(parent, el, seq):
    from docx.oxml.ns import qn
    local = el.tag.split("}")[1]
    old = parent.find(qn("w:" + local))
    if old is not None:
        parent.remove(old)
    succ = [qn("w:" + t) for t in seq[seq.index(local) + 1:]]
    for i, child in enumerate(parent):
        if child.tag in succ:
            child.addprevious(el)
            return el
    parent.append(el)
    return el


def _el(tag: str, **attrs):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    e = OxmlElement("w:" + tag)
    for k, v in attrs.items():
        e.set(qn("w:" + k), str(v))
    return e


class _Writer:
    def __init__(self, fonts: dict):
        from docx import Document
        self.F = fonts
        self.doc = Document()

    # ---- 基础
    def run(self, p, text, font, size, color=None, bold=False, ascii_font="Times New Roman"):
        from docx.oxml.ns import qn
        from docx.shared import Pt, RGBColor
        r = p.add_run(text)
        r.font.name = ascii_font
        r.font.size = Pt(size)
        r.font.bold = bold
        rpr = r._element.get_or_add_rPr()
        rpr.rFonts.set(qn("w:eastAsia"), font)
        rpr.rFonts.set(qn("w:hint"), "eastAsia")
        if color:
            r.font.color.rgb = RGBColor.from_string(color)
        return r

    def para(self, runs, *, align="justify", first=0.0, left=0.0, right=0.0, hanging=0.0, line=LINE_PT,
             before=0.0, after=0.0, keep_next=False, page_break=False, snap=True, container=None,
             tabs=None, border_bottom=None, chars_pt=CHAR_PT):
        """runs: [(text, font, size, color)]；缩进以「字」为单位（同时写 Word 的 *Chars 字符单位与磅值）。"""
        from docx.enum.text import WD_ALIGN_PARAGRAPH as AL, WD_TAB_ALIGNMENT
        from docx.oxml.ns import qn
        from docx.shared import Pt
        c = container or self.doc
        p = c.add_paragraph()
        pf = p.paragraph_format
        pf.alignment = {"justify": AL.JUSTIFY, "center": AL.CENTER, "right": AL.RIGHT, "left": AL.LEFT}[align]
        pf.space_before, pf.space_after = Pt(before), Pt(after)
        if line:
            pf.line_spacing = Pt(line)
        else:
            pf.line_spacing = 1.0
        pf.widow_control = False
        if keep_next:
            pf.keep_with_next = True
        if page_break:
            pf.page_break_before = True
        if left:
            pf.left_indent = Pt(left * chars_pt)
        if right:
            pf.right_indent = Pt(right * chars_pt)
        if hanging:
            pf.first_line_indent = Pt(-hanging * chars_pt)
        elif first:
            pf.first_line_indent = Pt(first * chars_pt)
        ppr = p._p.get_or_add_pPr()
        ind = ppr.find(qn("w:ind"))
        if ind is None:
            ind = _insert(ppr, _el("ind"), _PPR_SEQ)
        # Word 的字符单位缩进与磅值语义不同：有悬挂缩进时 leftChars 是首行起点，回行位置 = leftChars + hangingChars
        ind.set(qn("w:leftChars"), str(int(round((left - hanging) * 100))))
        ind.set(qn("w:rightChars"), str(int(round(right * 100))))
        if hanging:
            ind.set(qn("w:hangingChars"), str(int(round(hanging * 100))))
        else:
            ind.set(qn("w:firstLineChars"), str(int(round(first * 100))))
        if not snap:
            _insert(ppr, _el("snapToGrid", val="0"), _PPR_SEQ)
        if tabs:
            for pos_pt, kind in tabs:
                pf.tab_stops.add_tab_stop(Pt(pos_pt), WD_TAB_ALIGNMENT.RIGHT if kind == "right" else WD_TAB_ALIGNMENT.LEFT)
        if border_bottom:
            bdr = _el("pBdr")
            bdr.append(_el("bottom", val="single", sz=border_bottom[0], space=border_bottom[1], color=border_bottom[2]))
            _insert(ppr, bdr, _PPR_SEQ)
        for item in runs:
            text, font, size = item[0], item[1], item[2]
            color = item[3] if len(item) > 3 else None
            self.run(p, text, font, size, color)
        return p

    def blank(self, keep_next=False):
        return self.para([], keep_next=keep_next)

    # ---- 页面、样式、页码
    def setup(self, page_number=True):
        from docx.oxml.ns import qn
        from docx.shared import Mm, Pt
        d = self.doc
        sec = d.sections[0]
        sec.page_width, sec.page_height = Mm(210), Mm(297)
        sec.top_margin, sec.bottom_margin = Mm(37), Mm(35)
        sec.left_margin, sec.right_margin = Mm(28), Mm(26)
        sec.header_distance, sec.footer_distance = Mm(15), Mm(25)
        sp = sec._sectPr
        grid = sp.find(qn("w:docGrid"))
        if grid is None:
            grid = _el("docGrid")
            sp.append(grid)
        grid.set(qn("w:type"), "linesAndChars")
        grid.set(qn("w:linePitch"), str(LINE_TWIPS))
        grid.set(qn("w:charSpace"), str(round((CHAR_PT - BODY_PT) * 4096)))
        # 默认字体与字号（文档网格的字符间距以默认字号为基准，必须是三号）
        styles = d.styles.element
        dd = styles.find(qn("w:docDefaults"))
        rpr = dd.find(f"{qn('w:rPrDefault')}/{qn('w:rPr')}")
        rf = rpr.find(qn("w:rFonts"))
        if rf is None:
            rf = _el("rFonts")
            rpr.insert(0, rf)
        for k in list(rf.attrib):
            del rf.attrib[k]
        rf.set(qn("w:ascii"), "Times New Roman")
        rf.set(qn("w:hAnsi"), "Times New Roman")
        rf.set(qn("w:eastAsia"), self.F["body"])
        rf.set(qn("w:cs"), "Times New Roman")
        for tag in ("sz", "szCs"):
            e = rpr.find(qn("w:" + tag))
            if e is None:
                e = _el(tag)
                rpr.append(e)
            e.set(qn("w:val"), str(BODY_PT * 2))
        normal = d.styles["Normal"]
        normal.font.size = Pt(BODY_PT)
        normal.font.name = "Times New Roman"
        normal.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), self.F["body"])
        npf = normal.paragraph_format
        npf.space_before = npf.space_after = Pt(0)
        npf.line_spacing = Pt(LINE_PT)
        npf.widow_control = False
        # 关闭「自动调整中文与西文 / 数字的间距」：否则数字两侧多出空隙，每行 28 字与落款对齐都会走样
        nppr = normal.element.get_or_add_pPr()
        _insert(nppr, _el("autoSpaceDE", val="0"), _PPR_SEQ)
        _insert(nppr, _el("autoSpaceDN", val="0"), _PPR_SEQ)
        d.core_properties.author = "纪检监察业务辅助平台"
        d.core_properties.comments = "按 GB/T 9704—2012《党政机关公文格式》生成"
        if not page_number:
            return
        d.settings.odd_and_even_pages_header_footer = True
        for footer, align in ((sec.footer, "right"), (sec.even_page_footer, "left")):
            footer.is_linked_to_previous = False
            p = footer.paragraphs[0]
            for r in list(p.runs):
                r._element.getparent().remove(r._element)
            pf = p.paragraph_format
            from docx.enum.text import WD_ALIGN_PARAGRAPH as AL
            pf.alignment = AL.RIGHT if align == "right" else AL.LEFT
            pf.line_spacing = 1.0
            pf.space_before = pf.space_after = Pt(0)
            if align == "right":
                pf.right_indent = Pt(SMALL_PT)
            else:
                pf.left_indent = Pt(SMALL_PT)
            ppr = p._p.get_or_add_pPr()
            _insert(ppr, _el("snapToGrid", val="0"), _PPR_SEQ)
            self.run(p, "— ", self.F["page"], SMALL_PT, ascii_font=self.F["page"])
            for kind, val in (("begin", None), ("instr", " PAGE "), ("separate", None), ("text", "1"), ("end", None)):
                r = self.run(p, "", self.F["page"], SMALL_PT, ascii_font=self.F["page"])
                if kind == "instr":
                    it = _el("instrText")
                    it.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                    it.text = val
                    r._r.append(it)
                elif kind == "text":
                    t = _el("t")
                    t.text = val
                    r._r.append(t)
                else:
                    r._r.append(_el("fldChar", fldCharType=kind))
            self.run(p, " —", self.F["page"], SMALL_PT, ascii_font=self.F["page"])

    def save(self) -> bytes:
        bio = io.BytesIO()
        self.doc.save(bio)
        return bio.getvalue()


def _heading_runs(text: str, role: str, F: dict) -> list[tuple]:
    font = F["h1"] if role == "h1" else F["h2"] if role == "h2" else F["body"]
    if role in ("h1", "h2"):
        m = re.search(r"[。！？]", text)
        if m and m.end() < len(text) and m.end() <= 60:
            # 段中标题：序数和标题句用本层字体，其后的正文用仿宋
            return [(text[:m.end()], font, BODY_PT), (text[m.end():], F["body"], BODY_PT)]
    return [(text, font, BODY_PT)]


def split_title(t: str, cap: float = 20.0) -> list[str]:
    """标题回行：二号字每行约 20 字。按词意完整的位置断行（引号 / 书名号 / 括号之后，「的」「关于」「暨」之前），
    上下两行长短适宜；找不到合适断点时交给 Word 自动回行。"""
    if text_width(t) <= cap:
        return [t]
    best, best_score = None, None
    for i in range(2, len(t) - 1):
        a, b = t[:i], t[i:]
        if not (a[-1] in "”》）、" or b.startswith(("的", "关于", "暨", "和", "及"))):
            continue
        wa, wb = text_width(a), text_width(b)
        if wa > cap:
            continue
        if wb > cap:
            rest = split_title(b, cap)
            if len(rest) == 1:
                continue
            score = abs(wa - text_width(rest[0])) + 5
            cand = [a] + rest
        else:
            score = abs(wa - wb) + (0 if wa >= wb else 1.5)   # 梯形 / 菱形：上行不短于下行为佳
            cand = [a, b]
        if best_score is None or score < best_score:
            best, best_score = cand, score
    return best or [t]


def _fit_org_size(text: str) -> float:
    w = max(1.0, text_width(text))
    return max(22.0, min(48.0, round(156 * MM / w * 0.92 * 2) / 2))


def render_docx(blocks: list[dict], opts: dict | None = None) -> bytes:
    o = {"layout": "auto", "org_mark": "", "doc_no": "", "signer": "", "seal": True, "fonts": "gb2312",
         "page_number": True}
    o.update({k: v for k, v in (opts or {}).items() if v is not None})
    F = FONTSETS.get(o["fonts"], FONTSETS["gb2312"])
    W = _Writer(F)
    W.setup(page_number=bool(o["page_number"]))

    items = [b for b in blocks if b.get("kind") == "table" or (b.get("text") or "").strip()]
    head = header_of(items)
    org_mark = (o.get("org_mark") or head["org_mark"]).strip()
    doc_no = (o.get("doc_no") or head["doc_no"]).strip()
    signer = (o.get("signer") or head["signer"]).strip()
    redhead = o["layout"] == "redhead" or (o["layout"] == "auto" and bool(org_mark))
    if redhead and not org_mark:
        raise ValueError("红头文件需要填写发文机关标志（如「中共××市纪律检查委员会文件」）")

    if redhead:
        flow = [b for b in items if b.get("role") not in HEAD_ROLES]
        marks = head["marks"]
        for m in marks:   # 份号、密级和保密期限、紧急程度：版心左上角顶格，三号黑体
            W.para([(m, F["h1"], BODY_PT)], align="left")
        size = _fit_org_size(org_mark)
        W.para([(org_mark, F["title"], size, RED)], align="center", line=None, snap=False,
               before=max(0.0, 35 * MM - len(marks) * LINE_PT))
        W.blank()
        W.blank()
        bb = (12, 11, RED)   # 发文字号之下 4mm 处红色分隔线，与版心等宽
        if signer:          # 上行文：发文字号居左空一字，签发人居右空一字
            W.para([("\t" + doc_no, F["body"], BODY_PT), ("\t签发人：", F["body"], BODY_PT),
                    (signer, F["h2"], BODY_PT)], align="left",
                   tabs=[(BODY_PT, "left"), (156 * MM - BODY_PT, "right")], border_bottom=bb)
        else:
            W.para([(doc_no, F["body"], BODY_PT)], align="center", border_bottom=bb)
        W.blank()
        W.blank()
    else:
        flow = items

    banji: list[dict] = []
    k = 0
    n = len(flow)
    last_body_p = None
    while k < n:
        b = flow[k]
        r = b.get("role") or "body"
        t = (b.get("text") or "").strip()
        if r in ("cc", "imprint"):
            banji.append(b)
            k += 1
            continue
        if r in ("title", "attach_title"):
            lines = []
            while k < n and flow[k].get("role") == r:
                lines.append((flow[k].get("text") or "").strip())
                k += 1
            if len(lines) == 1:
                lines = split_title(lines[0])
            for line in lines:
                W.para([(line, F["title"], TITLE_PT)], align="center", keep_next=True)
            W.blank()        # 标题下空一行
            continue
        if r == "recipient":
            last_body_p = W.para([(t, F["body"], BODY_PT)], align="justify")
        elif r in BODY_ROLES:
            runs = _heading_runs(t, r, F)
            # 只有单独成行的层次标题才与下段同页；段中标题（标题句后接正文）不需要
            last_body_p = W.para(runs, first=2, keep_next=r in HEADING_ROLES and len(runs) == 1 and len(t) <= 40)
        elif r == "table":
            _render_table(W, b, F)
            last_body_p = None
        elif r == "attachment":
            group = []
            while k < n and flow[k].get("role") == "attachment":
                group.append((flow[k].get("text") or "").strip())
                k += 1
            W.blank()        # 正文下空一行
            m0 = re.match(r"^附件：\s*(\d{1,2}\.)?", group[0])
            numbered = bool(m0 and m0.group(1)) or len(group) > 1
            nw = text_width(m0.group(1)) if (m0 and m0.group(1)) else (1.0 if numbered else 0.0)
            for gi, gt in enumerate(group):
                if gi == 0:
                    W.para([(gt, F["body"], BODY_PT)], left=5 + nw, hanging=3 + nw, align="justify")
                else:
                    mm = re.match(r"^\d{1,2}\.", gt)
                    w2 = text_width(mm.group(0)) if mm else 0.0
                    W.para([(gt, F["body"], BODY_PT)], left=5 + max(nw, w2), hanging=w2, align="justify")
            last_body_p = None
            continue
        elif r in ("signature", "date"):
            sigs = []
            while k < n and flow[k].get("role") == "signature":
                sigs.append((flow[k].get("text") or "").strip())
                k += 1
            date = ""
            if k < n and flow[k].get("role") == "date":
                date = (flow[k].get("text") or "").strip()
                k += 1
            if last_body_p is not None:
                last_body_p.paragraph_format.keep_with_next = True   # 落款不单独成页
            _render_sign(W, sigs, date, bool(o["seal"]), F)
            continue
        elif r == "note":
            W.para([(t, F["body"], BODY_PT)], first=2)
        elif r == "attach_head":
            W.para([(t.replace(" ", ""), F["h1"], BODY_PT)], align="left", page_break=True, keep_next=True)
        elif r == "mark":
            W.para([(t, F["h1"], BODY_PT)], align="left")
        elif r == "org_mark":
            W.para([(t, F["title"], TITLE_PT)], align="center")
        elif r in ("doc_no", "signer"):
            W.para([(t, F["body"], BODY_PT)], align="center" if r == "doc_no" else "right")
        else:
            last_body_p = W.para([(t, F["body"], BODY_PT)], first=2)
        k += 1

    if banji:
        _render_banji(W, banji, F)
    return W.save()


def _render_table(W: _Writer, b: dict, F: dict):
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.oxml.ns import qn
    rows = b.get("rows") or []
    if not rows:
        return
    cols = max(len(r) for r in rows)
    tbl = W.doc.add_table(rows=len(rows), cols=cols)
    tbl.style = W.doc.styles["Table Grid"]
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tblPr = tbl._tbl.tblPr
    _insert(tblPr, _el("tblW", w=int(156 * 56.7), type="dxa"), _TBLPR_SEQ)
    for ri, r in enumerate(rows):
        for ci in range(cols):
            cell = tbl.cell(ri, ci)
            cell.paragraphs[0]._p.getparent().remove(cell.paragraphs[0]._p)
            W.para([((r[ci] if ci < len(r) else "") or "", F["h1"] if ri == 0 else F["body"], SMALL_PT)],
                   align="center" if ri == 0 else "justify", line=None, snap=False, container=cell,
                   chars_pt=SMALL_PT)
    W.para([], line=None)


def _render_sign(W: _Writer, sigs: list[str], date: str, seal: bool, F: dict):
    """发文机关署名、成文日期（GB/T 9704—2012 7.3.5）。宽度以「字」计。"""
    wd = text_width(date) if date else 0.0
    ws = max((text_width(s) for s in sigs), default=0.0)
    if seal:
        # 加盖印章：成文日期右空四字；署名以成文日期为准居中；印章上距正文一行之内，故正文下空二行
        W.blank(keep_next=True)
        W.blank(keep_next=True)
        date_r = 4.0
        base = 4.0 + (wd - ws) / 2 if date else 2.0
        base = max(0.0, base)
    else:
        # 不加盖印章：署名右空二字；成文日期首字比署名首字右移二字；日期较长时日期右空二字、署名相应左移
        W.blank(keep_next=True)
        if date and ws - wd >= 2:
            base, date_r = 2.0, ws - wd
        elif date:
            base, date_r = wd - ws + 4.0, 2.0
        else:
            base, date_r = 2.0, 2.0
    for s in sigs:
        W.para([(s, F["body"], BODY_PT)], align="right", right=base + (ws - text_width(s)), keep_next=bool(date))
    if date:
        W.para([(date, F["body"], BODY_PT)], align="right", right=date_r)


def _render_banji(W: _Writer, items: list[dict], F: dict):
    """版记：位于末页版心下边缘，首末两条粗线（0.35mm）、中间细线（0.25mm），四号仿宋，左右各空一字。"""
    from docx.oxml.ns import qn
    width_twips = int(156 * 56.7)
    tbl = W.doc.add_table(rows=len(items), cols=1)
    t = tbl._tbl
    tblPr = t.tblPr
    _insert(tblPr, _el("tblpPr", leftFromText=0, rightFromText=0, topFromText=0, bottomFromText=0,
                       vertAnchor="margin", horzAnchor="margin", tblpXSpec="center", tblpYSpec="bottom"), _TBLPR_SEQ)
    _insert(tblPr, _el("tblOverlap", val="never"), _TBLPR_SEQ)
    _insert(tblPr, _el("tblW", w=width_twips, type="dxa"), _TBLPR_SEQ)
    borders = _el("tblBorders")
    for side, sz in (("top", 8), ("left", 0), ("bottom", 8), ("right", 0), ("insideH", 6), ("insideV", 0)):
        borders.append(_el(side, val="single" if sz else "nil", sz=sz or 0, space=0, color="000000"))
    _insert(tblPr, borders, _TBLPR_SEQ)
    mar = _el("tblCellMar")
    for side in ("left", "right"):
        mar.append(_el(side, w=0, type="dxa"))
    _insert(tblPr, mar, _TBLPR_SEQ)
    for ri, b in enumerate(items):
        cell = tbl.cell(ri, 0)
        cell.paragraphs[0]._p.getparent().remove(cell.paragraphs[0]._p)
        text = (b.get("text") or "").strip()
        if b.get("role") == "imprint":
            org, _, date = text.partition("\t")
            if not date:
                m = IMPRINT_RE.match(clean_spaces(text))
                org, date = (m.group(1), m.group(2) + "印发") if m else (text, "")
            W.para([(org.strip(), F["body"], SMALL_PT), ("\t" + date.strip(), F["body"], SMALL_PT)],
                   align="left", left=1, right=1, container=cell, snap=False,
                   tabs=[(156 * MM - SMALL_PT, "right")], chars_pt=SMALL_PT)
        else:
            W.para([(text, F["body"], SMALL_PT)], align="justify", left=4, right=1, hanging=3,
                   container=cell, snap=False, chars_pt=SMALL_PT)
    W.para([], line=1, snap=False)


# ------------------------------------------------------------------ 修改说明 Word

def render_report(payload: dict) -> bytes:
    """修改说明：来源、格式依据、自动规范修正、智能校对采纳、人工修改、剩余问题、需人工核定事项。"""
    F = FONTSETS["gb2312"]
    W = _Writer(F)
    W.setup(page_number=True)
    src = payload.get("source") or {}
    blocks = payload.get("blocks") or []
    items = payload.get("items") or []
    W.para([("公文规范化处理说明", F["title"], TITLE_PT)], align="center")
    W.blank()

    def h(text):
        W.para([(text, F["h1"], BODY_PT)], first=2, keep_next=True)

    def p(text, size=BODY_PT, first=2, align="justify"):
        W.para([(text, F["body"], size)], first=first, align=align)

    h("一、基本情况")
    p(f"素材：{src.get('name') or '粘贴文本'}（{src.get('type') or 'text'}），共 {len(blocks)} 段。")
    if src.get("sha256"):
        p(f"原稿 SHA-256：{src['sha256']}", size=SMALL_PT - 2, align="left")
    if payload.get("score_before") is not None:
        p(f"规范化前校验得分 {payload['score_before']} 分，规范化后 {payload.get('score_after', '—')} 分。")
    p(f"处理时间：{payload.get('generated_at') or ''}。")

    h("二、版式依据")
    p("GB/T 9704—2012《党政机关公文格式》、GB/T 15834—2011《标点符号用法》。本次输出采用：")
    for s in FORMAT_SUMMARY:
        p(s)
    opt = payload.get("options") or {}
    p("版式：" + ("红头文件（含发文机关标志、发文字号、红色分隔线）" if opt.get("layout") == "redhead"
                 else "主体规范稿（不含版头）") + "；落款：" + ("加盖印章编排" if opt.get("seal", True) else "不加盖印章编排")
      + "；字体：" + FONTSETS.get(opt.get("fonts") or "gb2312", FONTSETS["gb2312"])["label"] + "。")

    changed = [(i, b) for i, b in enumerate(blocks, 1)
               if b.get("kind") != "table" and (b.get("orig") or "") != (b.get("text") or "")]
    h(f"三、文字修改（{len(changed)} 段）")
    if not changed:
        p("未修改文字。这不等于保证全文没有错别字。")
    for i, b in changed:
        role = ROLE_LABELS.get(b.get("role") or "body", "正文")
        why = []
        why += b.get("reasons") or []
        why += [f"智能校对：{e.get('reason')}（{e.get('before')} → {e.get('after')}）" for e in b.get("ai_edits") or []]
        if b.get("edited"):
            why.append("人工修改")
        p(f"第{i}段（{role}）", size=SMALL_PT, first=0)
        p(f"原文：{b.get('orig') or '（新增）'}", size=SMALL_PT)
        p(f"改为：{b.get('text') or '（删除）'}", size=SMALL_PT)
        p(f"原因：{'；'.join(why) or '规范化'}", size=SMALL_PT)
    removed = payload.get("removed") or []
    if removed:
        p(f"删除的段落（{len(removed)} 段）：" + "；".join(str(x)[:40] for x in removed[:30]), size=SMALL_PT)

    rest = [it for it in items if it.get("level") in ("error", "warn")]
    h(f"四、仍需处理的问题（{len(rest)} 项）")
    if not rest:
        p("未发现必须修正或建议修正的问题。")
    for it in rest[:120]:
        lv = "必须修正" if it.get("level") == "error" else "建议修正"
        loc = f"{it.get('locate')}：" if it.get("locate") else ""
        p(f"〔{lv}·{it.get('category')}〕{loc}{it.get('message')}", size=SMALL_PT)

    h("五、需人工核定的事项")
    for s in (payload.get("warnings") or []) + CAVEATS:
        p(s)
    return W.save()


# ------------------------------------------------------------------ 纯文本 → Word（文书库导出等复用）

def blocks_from_text(content: str) -> list[dict]:
    """已成文的纯文本（如文书库正文）→ 段落块：不做硬回行合并，只识别「| 单元格 |」表格行。"""
    lines = content.replace("\r\n", "\n").split("\n")
    blocks: list[dict] = []
    table: list[list[str]] = []
    for l in lines + [""]:
        s = l.strip()
        if re.match(r"^\|.*\|$", s) and s.count("|") >= 3:
            if not re.match(r"^\|[\s:|-]+\|$", s):
                table.append([c.strip() for c in s.strip("|").split("|")])
            continue
        if table:
            blocks.append({"kind": "table", "rows": table, "text": "", "orig": ""})
            table = []
        if s:
            blocks.append({"kind": "p", "text": l.rstrip(), "orig": l.rstrip()})
    return classify(blocks)


def text_to_docx(content: str, opts: dict | None = None) -> bytes:
    return render_docx(blocks_from_text(content), opts)
