"""生成「本部门资料库」场景测试用的仿真附件（全部虚构，文中标注「仿真测试资料」）。

每份资料都埋了只在这份资料里出现的事实（内部编号、时限、人数、金额），用来判断智能体的回答
是不是真的来自本部门资料库，以及别的部门是否检索不到。场景问题见 ../11_场景问题/场景问题.json。

用法（需要 python-docx；宿主机没有时用平台镜像）：
  docker run --rm -v <testdata 目录>:/td -w /td --entrypoint python ctas-system:2.0 10_本部门资料/make_dept_docs.py
生成：
  信访室_信访举报件三色分流处置工作细则（试行）.docx        段落 + 表格
  案件监督管理室_问题线索集中管理和动态更新工作规程.txt       GBK 编码（Windows 记事本「ANSI」），考验编码识别
  党风政风监督室_第三季度违反中央八项规定精神问题典型案例通报.docx
  巡察工作办公室_巡察工作底稿编制规范.pdf 由同目录 make_pdf.py 生成（reportlab，嵌入中文字体，有文字层）
"""
from __future__ import annotations

import sys
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent
MARK = "（仿真测试资料，内容虚构，仅用于平台功能测试）"


def _doc() -> Document:
    d = Document()
    st = d.styles["Normal"]
    st.font.name, st.font.size = "仿宋", Pt(14)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "仿宋")
    return d


def _title(d: Document, text: str) -> None:
    p = d.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run(text)
    r.font.size, r.bold = Pt(20), True
    r.font.name = "方正小标宋简体"
    r._element.rPr.rFonts.set(qn("w:eastAsia"), "方正小标宋简体")


def _para(d: Document, text: str, center: bool = False) -> None:
    p = d.add_paragraph(text)
    if center:
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    else:
        p.paragraph_format.first_line_indent = Pt(28)


def xfs() -> Path:
    d = _doc()
    _title(d, "某市纪委监委信访室\n信访举报件“三色分流”处置工作细则（试行）")
    _para(d, "内部编号：XFS-ZD-2026-07    " + MARK, center=True)
    for t in [
        "第一条 为提高信访举报件分流处置的规范化水平，防止积压、推诿和久拖不决，结合信访室工作实际，制定本细则。",
        "第二条 信访举报件登记后，按照反映对象层级和问题性质实行“三色分流”：",
        "（一）红色件：反映县处级以上领导干部问题，或者反映的问题线索具体、可能涉嫌职务违法犯罪的；",
        "（二）黄色件：反映乡科级及以下干部违纪问题，或者反映问题较为具体、需要进一步了解核实的；",
        "（三）绿色件：属于诉讼、仲裁、行政复议等法定途径处理的诉求类信访，或者反映问题笼统、不具有可查性的。",
        "第三条 红色件应当在登记后2个工作日内报分管委领导审批，并在审批后5个工作日内移送案件监督管理室统一登记。",
        "第四条 黄色件由信访室在10个工作日内提出分流意见；绿色件应当在7个工作日内转交有权处理的机关、单位，并告知信访人。",
        "第五条 信访室每周四下午召开分流会商会，由信访室主任主持，研究红色件和有争议的分流意见。会商意见记入《分流会商记录簿》。",
        "第六条 同一信访人反映同一问题的重复件，信访室应当在收件后3个工作日内完成比对，与原件合并处理，不重复分流。",
        "第七条 分流处置情况每月汇总一次，于次月第一个工作日报委领导。",
        "第八条 本细则由信访室负责解释，自印发之日起试行。",
    ]:
        _para(d, t)
    _para(d, "附表：三色件处置时限一览")
    tb = d.add_table(rows=4, cols=4)
    tb.style = "Table Grid"
    for i, row in enumerate([("件别", "首要动作", "时限", "联络人"),
                             ("红色件", "报分管委领导审批", "登记后2个工作日内", "信访室副主任 林知远"),
                             ("黄色件", "提出分流意见", "10个工作日内", "信访室一级主任科员 程雪"),
                             ("绿色件", "转交有权处理机关并告知", "7个工作日内", "信访室四级主任科员 周以安")]):
        for j, v in enumerate(row):
            tb.cell(i, j).text = v
    p = OUT / "信访室_信访举报件三色分流处置工作细则（试行）.docx"
    d.save(p)
    return p


def ajgl() -> Path:
    text = "\r\n".join([
        "某市纪委监委案件监督管理室",
        "问题线索集中管理和动态更新工作规程",
        "内部编号：AJGL-GC-2026-03    " + MARK,
        "",
        "一、线索编码。问题线索统一由案件监督管理室编码，编码规则为“XS + 年份 + 承办部门代码 + 四位流水号”，"
        "例如第一监督检查室承办的2026年第23条线索编码为 XS2026JC10023。编码一经生成不得更改。",
        "二、台账更新。各承办部门应当于每月5日前更新本部门问题线索台账，写明处置方式、办理进度和下一步计划。",
        "三、处置方式。问题线索按照谈话函询、初步核实、暂存待查、予以了结四类方式处置，处置方式改变的应当重新报批。",
        "四、预警。线索自登记之日起超过90日未提出处置意见的，台账自动亮黄灯；超过180日仍未处置的亮红灯，"
        "由案件监督管理室向承办部门发出督办单，督办单编号以“DB”开头。",
        "五、交接。承办人调整岗位的，应当在离岗前完成线索交接，交接清单一式三份，由交接双方和部门负责人签字。",
        "六、本规程由案件监督管理室负责解释，自印发之日起施行。",
    ]) + "\r\n"
    p = OUT / "案件监督管理室_问题线索集中管理和动态更新工作规程.txt"
    p.write_bytes(text.encode("gbk"))
    return p


def dfzf() -> Path:
    d = _doc()
    _title(d, "关于2026年第三季度违反中央八项规定精神\n问题典型案例的通报")
    _para(d, "党风政风监督室    " + MARK, center=True)
    _para(d, "各县（市、区）纪委监委，市纪委监委各派驻（出）机构：")
    for t in [
        "2026年第三季度，全市各级纪检监察机关持续加大纠治“四风”力度。现将3起典型案例通报如下：",
        "一、某县交通运输局原局长周某某违规接受管理服务对象宴请、收受礼品礼金问题。2025年3月至2026年5月，"
        "周某某多次接受管理服务对象安排的宴请，收受礼品礼金折合人民币2.36万元。周某某受到党内严重警告、政务记过处分，"
        "违纪所得予以收缴。",
        "二、某市城市管理局副局长吴某某违规公款吃喝问题。2026年4月，吴某某在单位内部食堂违规安排公款宴请，"
        "饮用高档白酒6瓶，费用以“会议餐”名义报销。吴某某受到党内警告处分，相关费用由个人承担。",
        "三、某镇党委书记郑某某借操办子女婚礼收受礼金问题。2026年6月，郑某某借操办其子婚礼之机，"
        "收受管理服务对象礼金3.8万元。郑某某受到撤销党内职务、政务撤职处分，违纪所得予以收缴。",
        "各级党组织要以案为鉴，节假日期间重点盯住违规吃喝、违规收送礼品礼金等问题。各地查处情况于每季度末月25日前报党风政风监督室。",
    ]:
        _para(d, t)
    p = OUT / "党风政风监督室_第三季度违反中央八项规定精神问题典型案例通报.docx"
    d.save(p)
    return p


def petition() -> Path:
    """对话附件场景用：一封虚构的检举控告信（放在 ../11_场景问题/），按信访室细则应分为红色件。"""
    d = _doc()
    _title(d, "检举控告信")
    _para(d, MARK, center=True)
    _para(d, "市纪委监委信访室：")
    for t in [
        "我实名检举某县住房和城乡建设局党组书记、局长王某某（正处级）。2025年下半年起，王某某利用审批商品房预售许可的职务便利，"
        "先后三次在其办公室收受某置业有限公司负责人送的现金共计18万元，并为该公司提前办理预售许可。",
        "2026年春节前，该公司又以“过节费”名义向王某某的妻子转账5万元。上述情况有该公司财务人员可以证明。",
        "请组织调查核实。",
    ]:
        _para(d, t)
    _para(d, "检举人：刘某某（联系方式略）    2026年9月8日")
    folder = OUT.parent / "11_场景问题"
    folder.mkdir(exist_ok=True)
    p = folder / "检举信_某县住建局局长王某某.docx"
    d.save(p)
    return p


if __name__ == "__main__":
    for f in (xfs(), ajgl(), dfzf(), petition()):
        print("生成", f.name, f.stat().st_size, "字节")
