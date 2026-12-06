"""生成「本部门资料库」场景测试用的仿真 PDF：巡察工作办公室《巡察工作底稿编制规范》（内容虚构）。

带文字层的真实 PDF（reportlab，按需嵌入 TrueType 中文字体子集），用来测 PDF 正文抽取。
需要 reportlab 和一个 TrueType 中文字体（.ttf，不能是 OpenType/CFF 的 .otf/.ttc），例如 Windows 的 simfang.ttf。
用法：python make_pdf.py <输出目录> <字体.ttf>
  本机示例（Nexent 容器里有 reportlab）：
    docker cp C:/Windows/Fonts/simfang.ttf nexent-config:/tmp/simfang.ttf
    docker cp make_pdf.py nexent-config:/tmp/ && docker exec nexent-config sh -c "mkdir -p /tmp/pdfout && python /tmp/make_pdf.py /tmp/pdfout /tmp/simfang.ttf"
    docker cp nexent-config:/tmp/pdfout/巡察工作办公室_巡察工作底稿编制规范.pdf .
"""
from __future__ import annotations

import sys
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

MARK = "（仿真测试资料，内容虚构，仅用于平台功能测试）"
TITLE = "巡察工作底稿编制规范"
SUB = "巡察工作办公室  内部编号：XCB-GF-2026-11"
BODY = [
    "第一条 巡察工作底稿是记录巡察组发现问题、核实情况的原始依据，实行“一事一稿”。",
    "第二条 底稿编号格式为“XC-年份-组别-三位序号”，例如第三巡察组2026年第15份底稿编号为 XC-2026-03-015。",
    "第三条 底稿应当写明问题事实、证据来源、核实方式和被巡察单位意见，由两名巡察组成员签字，组长审核后归档。",
    "第四条 巡察发现的问题线索，应当在巡察反馈后10个工作日内移交案件监督管理室，并附底稿复印件。",
    "第五条 底稿及相关材料按照档案管理规定保存，保存期限为30年。",
    "第六条 本规范由巡察工作办公室负责解释，自印发之日起施行。",
]


def wrap(text: str, font: str, size: float, width: float) -> list[str]:
    lines, cur = [], ""
    for ch in text:
        if pdfmetrics.stringWidth(cur + ch, font, size) > width:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    return lines + ([cur] if cur else [])


def main(out_dir: str, font_path: str) -> Path:
    pdfmetrics.registerFont(TTFont("CN", font_path))
    out = Path(out_dir) / "巡察工作办公室_巡察工作底稿编制规范.pdf"
    c = canvas.Canvas(str(out), pagesize=A4)
    c.setTitle(TITLE)
    w, h = A4
    left, right, y = 28 * mm, 26 * mm, h - 37 * mm
    c.setFont("CN", 20)
    c.drawCentredString(w / 2, y, TITLE)
    y -= 12 * mm
    c.setFont("CN", 11)
    c.drawCentredString(w / 2, y, SUB)
    y -= 6 * mm
    c.drawCentredString(w / 2, y, MARK)
    y -= 12 * mm
    size, lead = 15, 9 * mm
    for para in BODY:
        for i, line in enumerate(wrap(para, "CN", size, w - left - right - 2 * size)):   # 留出首行缩进两字
            c.setFont("CN", size)
            c.drawString(left + (2 * size if i == 0 else 0), y, line)
            y -= lead
            if y < 30 * mm:
                c.showPage()
                y = h - 37 * mm
    c.showPage()
    c.save()
    return out


if __name__ == "__main__":
    p = main(sys.argv[1] if len(sys.argv) > 1 else ".", sys.argv[2] if len(sys.argv) > 2 else "simfang.ttf")
    print("生成", p.name, p.stat().st_size, "字节")
