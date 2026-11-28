"""生成「公文素材_通知_格式不规范.docx」：公文规范化工作台的检查样本（演示数据，均为虚构）。

故意包含：标题字间空格与句末标点、主送机关英文冒号、英文标点、「一.」「(一)」等不规范序数、
Word 自动编号（List Number）、表格、附件说明「1、」、署名 + 汉字成文日期、抄送、印发，以及宋体五号、
无首行缩进等不合规排版。用法：python make_gongwen_sample.py [输出目录]
"""
import sys
from pathlib import Path

from docx import Document
from docx.shared import Pt

out = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent) / "公文素材_通知_格式不规范.docx"
d = Document()
for s in ("Normal",):
    d.styles[s].font.size = Pt(10.5)
d.add_paragraph("关 于 开 展 2026年度 廉洁文化建设\"进机关\"活动的通知.")
d.add_paragraph("各派驻纪检监察组,委机关各部门:")
d.add_paragraph("为深入贯彻落实中央八项规定精神,推动廉洁文化建设走深走实,经研究,现将有关事项通知如下:")
d.add_paragraph("一.总体要求")
d.add_paragraph("坚持以习近平新时代中国特色社会主义思想为指导,把廉洁文化建设融入日常监督......")
d.add_paragraph("二.主要任务")
d.add_paragraph("(一)、开展廉洁教育。各单位要组织党员干部集中学习《中国共产党纪律处分条例》,截止2026年12月31日前完成全员轮训。")
d.add_paragraph("(二)、建立工作台账。")
d.add_paragraph("逐项登记活动开展情况", style="List Number")
d.add_paragraph("每月汇总报送进展", style="List Number")
t = d.add_table(rows=3, cols=3)
for r, row in enumerate([("序号", "工作内容", "完成时限"), ("1", "集中学习", "2026年12月"), ("2", "专题报告", "2027年1月")]):
    for c, v in enumerate(row):
        t.cell(r, c).text = v
d.add_paragraph("三.工作要求")
d.add_paragraph("各单位要高度重视,对发现的问题线索必需及时处置,并于每月5日前报送上月工作情况.")
d.add_paragraph("附件:1、活动安排表。")
d.add_paragraph("2、工作台账样表")
d.add_paragraph("中共测试市纪律检查委员会")
d.add_paragraph("二〇二六年十一月二十七日")
d.add_paragraph("(此件发至县处级)")
d.add_paragraph("抄送:市委办公室,市政府办公室")
d.add_paragraph("中共测试市纪委办公室        2026年11月27日印发")
d.save(out)
print(out)
