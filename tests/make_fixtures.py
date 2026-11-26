"""Generate 3 synthetic test documents (PDF, DOCX, TXT). Content is invented for testing only."""
import sys
from pathlib import Path

import docx
import pymupdf

out = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "fixtures")
out.mkdir(parents=True, exist_ok=True)

# 1) PDF: 条例式（第X条）
pdf_lines = """测试省林地管理办法（测试样例）
测试政发〔2023〕15号
测试省人民政府
第一章 总则
第一条 为加强林地保护管理，规范林地征占用审批，根据有关法律法规，制定本办法。
第二条 本办法所称林地征占用，是指建设项目依法使用林地的行为。
第三章 审批
第十条 建设项目征占用林地，应当符合林地保护利用规划，经县级以上林业主管部门审核同意后，方可办理建设用地审批手续。
第十一条 申请征占用林地审批应当具备下列条件：（一）项目符合国家产业政策和林地保护利用规划；（二）占用林地面积和范围已经依法勘测并确定；（三）已编制使用林地可行性报告；（四）已制定森林植被恢复方案并缴纳森林植被恢复费。
第十二条 占用国家一级公益林地的，不得批准，但国家重点工程除外。
第十三条 审批机关应当自受理申请之日起二十个工作日内作出审批决定。
2023年3月15日""".split("\n")
doc = pymupdf.open()
page = doc.new_page()
y = 60
for i, t in enumerate(pdf_lines):
    if i == 8:  # force a second page
        page = doc.new_page(); y = 60
    page.insert_text((50, y), t, fontname="china-s", fontsize=11)
    y += 24
doc.save(out / "林地管理办法.pdf")

# 2) DOCX: 通知式（一、二、）
d = docx.Document()
for t in """关于进一步加强湿地保护修复工作的通知（测试样例）
测试办发〔2022〕8号
测试省自然资源厅
各市（州）自然资源主管部门：
一、严格湿地用途管制。除国家重大项目外，禁止占用重要湿地，确需占用的，须经省级主管部门批准并落实占补平衡。
二、加强湿地修复。各地应当制定年度湿地修复计划，对退化湿地实施生态补水和植被恢复。
三、强化监督检查。自然资源主管部门每年开展一次湿地保护专项检查，发现问题及时整改。
测试省自然资源厅
2022年6月20日""".split("\n"):
    d.add_paragraph(t)
d.save(out / "湿地保护通知.docx")

# 3) TXT: 另一主题
(out / "安全生产规定.txt").write_text("""测试市安全生产监督管理规定（测试样例）
测试市人民政府令第5号
测试市人民政府
第一条 为了加强安全生产监督管理，防止和减少生产安全事故，制定本规定。
第二条 生产经营单位应当建立安全生产责任制，配备专职安全管理人员。
第三条 发生生产安全事故后，事故现场有关人员应当立即向本单位负责人报告，单位负责人接到报告后一小时内报告县级以上安全生产监督管理部门。
2021年9月1日
""", encoding="utf-8")
print("fixtures in", out)
