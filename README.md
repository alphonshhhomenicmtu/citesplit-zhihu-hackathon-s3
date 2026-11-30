# 对照台 CiteSplit

知乎黑客松 S3（湾区共创季），赛道 **AI × 知识与探索**。`SPEC_AND_PLAN.md` 是最早的方案稿，保持原样；本目录是可运行的实现。

官方内容以 2026-11-22 的赛事站 `https://hackathon-s3.event.zhihu.com/api/content` 为准，摘录见 `RUBRIC_AUDIT.md`。报名文案见 `REGISTRATION_COPY_CN.md`，当天操作见 `DEC4_ZHIHU_ACTION_SHEET_CN.md`。报名截止 **2026-12-04 23:59**（CST）。

公开仓库：https://github.com/alphonshhhomenicmtu/citesplit-zhihu-hackathon-s3

## 两个公网入口，分两个阶段

| 阶段 | 地址 | 跑的是什么 | 调知乎检索吗 |
| --- | --- | --- | --- |
| 12-04 报名前后（现在） | https://alphonshhhomenicmtu.github.io/citesplit-zhihu-hackathon-s3/ | GitHub Pages 静态页，`docs/` 目录，五道冻结题已算好的结果 | 不调。页眉写「赛前离线验证版」 |
| 12-05 领 Token 之后 | 在线 Demo 地址（部署后填入行动单） | Docker 容器里的 `python app.py`（FastAPI + `web/`），`ZHIHU_RETRIEVER_MODE=zhihu-cli` | 调。服务端持有 Token，入口限流 |

GitHub Pages 只能放静态文件，跑不了 Python，也不能安全地保存 Token，所以它一直是离线版，不会被改写成「实时检索」。12-07 提交的 Demo 链接填在线 Demo；在线部署如果没成功，才退回 Pages 链接，并在说明里写明是离线冻结语料。

### Pages 上有什么

| 路径 | 内容 |
| --- | --- |
| `/`（`docs/index.html`） | 五题对照页。打开就停在第一题：左边对照台，右边「只取第一段」基线，指标并排。点主张或编号打开原文抽屉。 |
| `/walkthrough.html` | 架构图和五题走查（原来的首页）。 |
| `/demo-sandbox.html` | 旧链接，自动跳回 `/`。 |
| `/zhihu-s3-pitch-deck.pdf` | 6 页 16:9 产品说明与路演，必交计划书。第 6 页写了开源组件引用。 |
| `/zhihu-s3-demo-60s-1080p.mp4` | 1080p 演示视频，片长 57.97 秒（ffprobe 57.966667）。文件名里的 `60s` 是旧标签。公网直链：https://alphonshhhomenicmtu.github.io/citesplit-zhihu-hackathon-s3/zhihu-s3-demo-60s-1080p.mp4 （2026-12-01 实测 HTTP 200，`video/mp4`）。 |

## 本地跑起来

克隆后在仓库根目录执行，根目录里就有 `app.py`。

```bash
git clone https://github.com/alphonshhhomenicmtu/citesplit-zhihu-hackathon-s3.git
cd citesplit-zhihu-hackathon-s3
python -m pip install -r requirements-dev.txt
python -m pytest -q          # 需要 Node.js 20+，会顺带跑前端回归
python app.py                # http://127.0.0.1:8791/
```

只跑服务装 `requirements.txt` 就够。默认离线语料，不需要 API key。

## 架构

```
web/index.html  一键五题 → POST /api/run
        │
Planner      每题 2 个可核验子问题（五题预置；在线版沿用同一组子问题去检索）
Retriever    离线：冻结摘录按标签取
             在线：zhihu_s3/retriever.py 调 zhihu-cli，失败按子问题回退离线并写明原因
Verifier     同一子问题里，不同摘录有支持也有反对才算冲突
             在线摘录没有立场标签 → zhihu_s3/stance.py 规则判定，附原文依据句
             判不出立场的摘录照常展示，但不当证据
Synthesizer  只输出带 [摘录id] 的句子；证据不足写「不下结论」
```

代码边界：

| 文件 | 负责 | 12-05 要不要改 |
| --- | --- | --- |
| `zhihu_s3/retriever.py` | 调 `zhihu-cli search <query> --json`，超时、输出上限、并发 2、429 冷却 30 秒，`decode_results` 解析回包 | **只改这里**：正式版命令或回包格式和替身不同时，改参数或 `decode_results`；也可以放一个可执行包装器，把回包转成 `[{id, title, url, excerpt}]` |
| `zhihu_s3/pipeline.py` | `_retrieve` 按 `ZHIHU_RETRIEVER_MODE` 切换、`_normalize` 清洗字段、Verifier、Synthesizer | 不改 |
| `zhihu_s3/stance.py` | 无标签摘录的立场规则 | 不改 |
| `app.py` | API、安全头、`/api/run` 限流 | 不改，靠环境变量配置 |

### 在线摘录的立场怎么判

知乎搜索返回的是原文片段，不带「支持 / 反对」。如果只认带标签的摘录，接上实时检索后每个子问题都会落到「不下结论」。所以核验层多了一步规则判定（`zhihu_s3/stance.py`）：

1. 摘录要提到子问题的关键词，或者和子问题共享至少两个词，才算相关；不相关的不判。
2. 问句跳过，很多回答会把题目原样复述一遍。
3. 相关句里有否定或限定（「不能」「不等于」「并不」「不算」「只说明」等）判为反对；没有否定、有肯定表述（「可以」「构成」「就是」「以内」等）判为支持。
4. 同一段里正反线索都有，或者一个线索都没有，留作「未判定立场」，交给人看。

每个判定都带它依据的那一句原文（`stanceSpan`），抽屉里会显示「判定依据句」，立场后面标「规则判定」。CLI 回包里自带的 `stance` 字段不采信。`ZHIHU_STANCE_MODE=off` 可以退回只认人工标注的严格模式。

这套规则在 20 条冻结摘录上和人工标注 20/20 一致。这只是自检：规则写的时候看过这些句子，不代表在知乎真实回答上的准确率。在线结果不计冲突召回，指标里显示为空。

### 指标怎么读

基线是「检索到的第一段当作支持结论，丢掉其余段」。按定义它只留一段，冲突召回必然是 0.00；对照台在五道冻结题上是 1.00。这是机制对照：证明对照台不会把反对证据丢掉，不是开放问题的准确率。

## 12-05 启用知乎 CLI

领到官方 Token 后，按官方说明配置凭证，不写进仓库、命令参数或日志。`ZHIHU_CLI_BIN` 只接受可执行路径或 PATH 里的名字。

本地先测单题：

```bash
ZHIHU_RETRIEVER_MODE=zhihu-cli ZHIHU_CLI_BIN=/absolute/path/to/zhihu-cli python app.py
```

本地只验证过替身 CLI 的 `search <query> --json` 契约，正式版的命令、回包和 Token 还没验证。

## 12-05 公网部署

仓库根目录有 `Dockerfile`。评委在国内，选国内能稳定打开的云主机或容器服务（例如轻量应用服务器上直接 `docker run`）；境外的 Cloud Run 一类在国内访问不稳定，不当首选。

```bash
docker build -t citesplit .
docker run -d -p 80:8791 \
  -e ZHIHU_RETRIEVER_MODE=zhihu-cli \
  -e CITESPLIT_RATE_PER_MIN=20 \
  --env-file /path/outside/repo/zhihu.env \
  citesplit
```

- `zhihu-cli` 在 12-05 按官方发布方式装进镜像（`Dockerfile` 里留了位置）。
- Token 只放在服务器上仓库之外的 env 文件或平台的密钥设置里。
- `CITESPLIT_RATE_PER_MIN`：每个客户端 IP 每分钟最多调用 `/api/run` 的次数，超出返回 429，页面会提示稍后再试。前面有反向代理时再设 `CITESPLIT_TRUST_PROXY=1`，否则不读 `X-Forwarded-For`。
- 检索层自身还有并发上限 2 和 429 后 30 秒冷却；检索失败、超时、限流都按子问题回退到离线摘录，页面标出原因，不会白屏。

部署后用无痕窗口点完五题，再把地址写进 `DEC4_ZHIHU_ACTION_SHEET_CN.md`。

## 仓库卫生

仓库里不放 `.env`、密钥或证书。`.gitignore` 排除 `__pycache__`、`.pytest_cache`、`.env`、`.env.*`、`*.key`、`*.pem`、`.DS_Store`。

## 提交清单（12-07 10:00 关闭）

必交：在线 Demo 链接（12-05 部署的容器地址；部署失败才用 Pages 链接并注明离线）、产品说明计划书 `docs/zhihu-s3-pitch-deck.pdf`。

选交：本仓库链接、演示视频公网直链（见上表）。不填本机路径。每队 1 个作品，1 条赛道。
