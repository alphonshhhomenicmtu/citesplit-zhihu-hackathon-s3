# 对照台 CiteSplit

知乎黑客松 S3（湾区共创季）赛前脚手架。赛道锁定 **AI × 知识与探索**。`SPEC_AND_PLAN.md` 保持原样，本目录在它旁边补上可运行的参考实现。

官方内容以 2026-11-22 的赛事站 `https://hackathon-s3.event.zhihu.com/api/content` 为准，摘录见 `RUBRIC_AUDIT.md`。报名文案见 `REGISTRATION_COPY_CN.md`，截止 **2026-12-04 23:59**（CST）。

公开仓库：https://github.com/alphonshhhomenicmtu/citesplit-zhihu-hackathon-s3

GitHub Pages（`docs/`）：https://alphonshhhomenicmtu.github.io/citesplit-zhihu-hackathon-s3/

## 跑起来

克隆后在仓库根目录执行。根目录里就有 `app.py`，不要再进入 `domestic/`。

```bash
git clone https://github.com/alphonshhhomenicmtu/citesplit-zhihu-hackathon-s3.git
cd citesplit-zhihu-hackathon-s3
pip install -r requirements.txt
python -m unittest discover -s tests -v
python app.py
```

浏览器打开 `http://127.0.0.1:8791/`。五个内置问题一键跑通，不需要 API key。点冲突卡片或报告里的编号，右侧抽屉打开对应摘录。架构图在 `docs/architecture.svg`。

五题：跨境个税与社保、RAG 与幻觉、一小时生活圈、本地无房是否还算首套、非深户积分够了有没有学位。每题冲突召回 1.00，只取第一段的基线是 0.00。

## 公开材料（12 月 4 日 23:59 前）

| 文件 | 用途 |
| --- | --- |
| `docs/index.html` | 静态五题，已挂在 https://alphonshhhomenicmtu.github.io/citesplit-zhihu-hackathon-s3/ 。不调用 `/api`。 |
| `docs/demo-sandbox.html` | 五案交互沙盘，CiteSplit 与第一段基线并排。Pages：https://alphonshhhomenicmtu.github.io/citesplit-zhihu-hackathon-s3/demo-sandbox.html 。不调用 `/api`。 |
| `docs/zhihu-s3-pitch-deck.pdf` | 6 页 16:9 产品说明与路演。必交计划书。 |
| `docs/zhihu-s3-demo-60s-1080p.mp4` | 1080p 演示，片长 57.97 秒（ffprobe 57.966667 秒）。文件名里的 `60s` 是旧标签，不是片长。选交视频。 |
| `docs/architecture.svg` | 流水线图，已嵌进计划书第 4 页。 |

页眉写明这是离线冻结语料预演，12 月 5 日才换知乎搜索。仓库里不要放 `.env`、密钥或证书。`.gitignore` 已排除 `__pycache__`、`.pytest_cache`、`.env`、`.env.*`、`*.key`、`*.pem`、`.DS_Store`。

## 架构

```
web/index.html
  一键五题 → POST /api/run
        │
        ▼
Planner     每个题目固定 2 个可核验子问题
Retriever   本地摘录按标签交（12 月 5 日换成 zhihu-cli 搜索）
Verifier    同一子问题同时有支持与反对 → contested；只有一边 → supported / contested；都没有 → unsupported
Synthesizer 只输出带 [摘录id] 的句子；证据不足只写「不下结论」
```

对照基线是「取检索到的第一段当作支持结论，丢掉反对段」。五个题目上，对照台的冲突召回是 1，基线是 0。这个差是本地算出来的，不是预填的模型榜。

## 开赛后只换一层

`zhihu_s3/pipeline.py` 里的 `_retrieve` 换成知乎热榜 / 知乎搜索 / 全网搜索。验证器和「无引用不得写事实句」不要动。Token 在报名进群之后领，开幕式 12 月 5 日 10:00 有接口讲解。

## 提交清单（12 月 7 日 10:00 关闭）

必交：公网 Demo（Pages 链接）、产品说明计划书（`docs/zhihu-s3-pitch-deck.pdf`）。选交但建议交：本仓库、`docs/zhihu-s3-demo-60s-1080p.mp4`。每队 1 个作品，1 条赛道。
