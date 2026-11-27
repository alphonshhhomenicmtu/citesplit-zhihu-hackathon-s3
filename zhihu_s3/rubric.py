"""Official schedule and scoring weights, captured 2026-11-27 from the S3 content API.

Source: https://hackathon-s3.event.zhihu.com/api/content
contentRevision 2026-11-05-benefits-token-mobile, meta.updatedAt 2026-11-22.
"""

REGISTRATION_CLOSE = "2026-12-04 23:59"
TEAM_CLOSE = "2026-12-07 10:00"
BUILD_OPEN = "2026-12-05 10:00"
BUILD_CLOSE = "2026-12-07 10:00"
REVIEW_NOTIFY = "2026-12-11"
FINAL_DAY = "2026-12-19"
FINAL_FORMAT = "5 分钟 Demo + 3 分钟 Q&A"
REGISTER_URL = "https://www.zhihu.com/hackathon/register?activity_code=zhihu_hackathon_2026_p3"

# Preliminary review. Weights are percents and sum to 100.
PRELIMINARY = (
    ("AI 场景价值", 40, "是否构成有意义的 AI 场景，是否打到真实痛点，能否在知乎生态里产生价值。"),
    ("创新度", 25, "场景、玩法或解决路径是否有想象力，而不是套一层聊天框。"),
    ("完成度", 25, "产品是否可用，体验是否流畅，Demo 是否稳定。"),
    ("产品体验与设计感", 10, "界面是否清楚，交互是否符合直觉。"),
)

# Final review adds the pitch. Scene value drops from 40 to 35, design from 10 to 8.
FINAL = (
    ("AI 场景价值", 35, "场景是否成立，能否在效率、体验或内容质量上落到知乎生态。"),
    ("创新度", 25, "路径是否新颖。"),
    ("完成度", 25, "Demo 是否稳定可操作。"),
    ("产品体验与设计感", 8, "UI / UX 是否清楚。"),
    ("计划书和演示环节", 7, "5 分钟 Demo 加 3 分钟问答是否讲得清，计划书是否完整。"),
)

REQUIRED_SUBMISSIONS = ("可运行体验链接", "产品说明计划书")
OPTIONAL_SUBMISSIONS = ("代码仓库链接", "项目演示视频")


def weight_sum(rows: tuple) -> int:
    return sum(row[1] for row in rows)
