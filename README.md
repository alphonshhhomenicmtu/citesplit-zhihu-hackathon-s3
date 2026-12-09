# 对照台 CiteSplit

知乎黑客松 S3（湾区共创季），赛道 **AI × 知识与探索**。把一个高争议问题拆成可核验子问题，将支持与反对原文摘录并排呈现；没有出处编号的句子，绝不写成事实陈述。

- **知乎项目广场已发布**：[#30209 对照台 CiteSplit](https://www.zhihu.com/hackathon/project/30209?activity_code=zhihu_hackathon_2026_p3)
- **免登录交互沙盘与实测证据页**：https://alphonshhhomenicmtu.github.io/citesplit-zhihu-hackathon-s3/
- **公开源码仓库**：https://github.com/alphonshhhomenicmtu/citesplit-zhihu-hackathon-s3
- **工程验证状态**：`110/110` pytest 自动化测试全绿（含 `14/14` Node.js 前端与 `18` 项 OpenAPI/安全测试）· 知乎 OpenAPI 站内搜索 `3/3` HTTP 200 实盘验证通过 · `gitleaks` 全历史及工作区 `0` 密钥泄露

`SPEC_AND_PLAN.md` 保留最早的设计方案稿；官方赛事摘录见 `RUBRIC_AUDIT.md`。

## 两种运行形态

| 运行形态 | 入口 / 启动方式 | 运行内容 | 凭据与安全边界 |
| --- | --- | --- | --- |
| **免登录交互沙盘 + 实测证据页**（GitHub Pages） | https://alphonshhhomenicmtu.github.io/citesplit-zhihu-hackathon-s3/ | `docs/` 静态站点：五道大湾区冲突题机制对照（CiteSplit vs 首段基线）+ 知乎 OpenAPI 3/3 实测联调证据面板 | 静态页绝不内嵌任何密钥，任意网络环境下免登录秒开体验 |
| **实时知乎 OpenAPI 在线服务**（FastAPI / Docker） | `ZHIHU_RETRIEVER_MODE=zhihu-cli python3 app.py` 或根目录 `Dockerfile` | FastAPI + `web/` 实时流水线：对接 `developer.zhihu.com/api/v1/content/zhihu_search`（兼容 `zhihu-cli` 二进制），含 429 30 秒冷却与子问题级优雅降级 | 仅由服务端环境变量或 POSIX `0600` 文件 `~/.config/zhihu-cli/token` 加载，日志与异常链零回显 |

### GitHub Pages 评审材料直链

| 路径 | 内容 |
| --- | --- |
| `/`（`docs/index.html`） | 五案冲突沙盘 + **知乎 OpenAPI 实测联调证据面板**。首屏即展示第一题的对照台与首段基线指标对比，点击主张或编号打开右侧原文抽屉；下方支持切换查看 3 组真实知乎话题 HTTP 200 脱敏轨迹与 429 冷却降级实测。 |
| `/walkthrough.html` | 确定性四段流水线架构图与五题逐条走查页。 |
| `/demo-sandbox.html` | 兼容旧链接，自动跳转回首页 `/`。 |
| `/zhihu-s3-pitch-deck.pdf` | 6 页 16:9 产品说明计划书 PDF（第 6 页含开源组件引用声明）。 |
| `/zhihu-s3-demo-60s-1080p.mp4` | 1080p 演示视频（片长 57.97 秒，公网直链：https://alphonshhhomenicmtu.github.io/citesplit-zhihu-hackathon-s3/zhihu-s3-demo-60s-1080p.mp4 ）。 |

## 知乎 OpenAPI 实测联调结果（3/3 HTTP 200）

`zhihu_s3/retriever.py` 已实盘打通知乎数据开放平台官方站内搜索接口 `https://developer.zhihu.com/api/v1/content/zhihu_search`（`Query`/`Count` 参数、`Authorization: Bearer [REDACTED]` + `X-Request-Timestamp` 请求头、PascalCase `Code`/`Data.Items` 解码、零依赖 `HTMLParser` 清理高亮标签、自动剥离 `utm_source`/`utm_medium` 追踪参数）。

### 3 组高争议真实知乎话题端到端实测

| 编号 | 真实知乎检索主题 | HTTP / 来源 | 命中与唯一 ID | 端到端延迟 | 规则立场分布（支持 / 反对 / 未判定） | 核验结论 |
| --- | --- | --- | :---: | :---: | :---: | --- |
| **Q1** | 国产新能源汽车固态电池2027年能否大规模量产 | HTTP 200 (`Code: 0`) | `10 / 10` | **0.751s** | `2 / 2 / 6` | `contested`（1 组冲突，附 `stanceSpan`） |
| **Q2** | 大模型百万级长上下文是否会彻底取代RAG架构 | HTTP 200 (`Code: 0`) | `10 / 10` | **0.560s** | `2 / 3 / 5` | `contested`（1 组冲突，附 `stanceSpan`） |
| **Q3** | A股高股息红利策略是否适合普通上班族长期定投 | HTTP 200 (`Code: 0`) | `10 / 10` | **0.782s** | `2 / 1 / 7` | `contested`（1 组冲突，附 `stanceSpan`） |

### 内置案例实盘全链路与优雅降级验证

- **`pipeline.run_case("rag")`（实时检索）**：`source="zhihu-cli"`，两子问题共返回 **20 条**真实知乎摘录，检出 **1 组**实时冲突，总耗时 **2.810s**。
- **`pipeline.run_case("housing")`（实时检索）**：`source="zhihu-cli"`，两子问题共返回 **20 条**真实知乎摘录，检出 **2 组**实时冲突（双子问题全部正反成对），总耗时 **1.266s**。
- **超时降级实测（`ZHIHU_RETRIEVE_TIMEOUT_S=0.05`）**：按子问题回退至离线冻结语料，标注 `fallbackReason="timeout"`，`conflictRecall=1.0`，总耗时 **0.231s**，零异常崩溃。
- **真实上游限流实测（FastAPI `POST /api/run`）**：短窗连续实盘请求触发知乎官方限流后，接口平稳返回 **HTTP 200**、`source="offline-corpus-fallback"`、`fallbackReason="rate-limited"`，自动激活 **30 秒冷却**阻断无效重试，耗时 **423ms**，全程零密钥泄露。
- **业务错误码脱敏映射**：非法凭据官方返回 `HTTP 200 {"Code": 20001, "Message": "Authorization failed"}` -> 映射 `RetrievalError("auth-required") from None`，切断底层异常链，日志与响应体零密钥字符回显。

## 本地运行与自动化测试（110/110 PASS）

克隆后在仓库根目录执行（根目录即含 `app.py`）：

```bash
git clone https://github.com/alphonshhhomenicmtu/citesplit-zhihu-hackathon-s3.git
cd citesplit-zhihu-hackathon-s3
python3 -m pip install -r requirements-dev.txt
python3 -m pytest -q          # 110/110 PASS（需要 Node.js 20+，含 14/14 前端抽屉回归与 18 项 OpenAPI/安全测试）
python3 app.py                # 默认离线语料：http://127.0.0.1:8791/
```

只运行服务安装 `requirements.txt` 即可；默认使用离线冻结语料，无需配置 API key。

## 架构与模块边界

```text
web/index.html  一键五题 → POST /api/run
        │
Planner      每题 2 个可核验子问题（离线与在线检索共用同一拆题结构）
Retriever    离线：冻结摘录按标签取
             在线：zhihu_s3/retriever.py 对接知乎 OpenAPI / zhihu-cli，超时或 429 按子问题回退并标注原因
Verifier     同一子问题内支持与反对摘录并列才标为冲突
             在线无标签摘录 → zhihu_s3/stance.py 规则判定并附原文依据句（stanceSpan）
             无法判定立场的摘录照常展示，不作为强证据
Synthesizer  只输出带 [摘录id] 的事实陈述；证据不足明确输出「不下结论」
```

| 文件 | 模块职责 | 实测联调状态 |
| --- | --- | --- |
| `zhihu_s3/retriever.py` | 凭据安全加载（环境变量 / POSIX `0600` 文件）、知乎 OpenAPI HTTPS 检索与 `zhihu-cli` 兼容、PascalCase 解码与 HTML/UTM 清洗、并发上限 2、429 自动 30 秒冷却、全链路 `from None` 脱敏 | **已实盘验证**（3/3 HTTP 200 + 18 项新增安全与契约测试） |
| `zhihu_s3/pipeline.py` | 按 `ZHIHU_RETRIEVER_MODE` 切换离线/实时检索、`ZHIHU_RETRIEVE_TIMEOUT_S` 超时控制、清洗归一化、Verifier 与 Synthesizer 约束 | **已实盘验证**（含超时与限流优雅降级） |
| `zhihu_s3/stance.py` | 无标签在线摘录的规则立场判定与原文依据句 `stanceSpan` 抽取 | **已验证**（20/20 冻结摘录自检一致 + 实时知乎摘录冲突检出） |
| `app.py` | FastAPI 路由、安全响应头（CSP / nosniff）、`/api/run` 单 IP 速率限制与流式请求体上限校验 | **已验证**（全套接口与限流回归通过） |

### 在线摘录的立场判定规则

知乎搜索返回的是原文片段，不带「支持 / 反对」标签。核验层采用可审计的确定性规则判定（`zhihu_s3/stance.py`），避免引入额外大模型裁判带来的高延迟与二次幻觉：

1. 摘录须命中子问题关键词，或与子问题共享至少两个有效词才视为相关；不相关摘录不判立场。
2. 自动跳过纯问句（许多回答会复述原题干）以及常见免责声明/引流尾句（「仅供参考」「不代表投资建议」「点赞收藏」「评论区交流」等），避免无关尾句误触发立场。
3. 优先只在命中子问题主题的相关陈述句内匹配线索：含明确否定或限定线索（「不能」「不等于」「并不」「不算」「只说明」等）判为反对；无否定且含肯定表述（「可以」「构成」「就是」「以内」等）判为支持。
4. 若同一片段正反线索混杂或缺乏清晰线索，保守标记为「未判定立场」交由读者判断。

每条规则判定都附带原文依据句（`stanceSpan`），抽屉中会显式标出「判定依据句」与「规则判定」；系统不采信外部回包自带的 `stance` 字段。如需退回仅认人工标注的严格模式，可设置 `ZHIHU_STANCE_MODE=off`。

### 机制对照指标说明

基线 `naive-first-passage` 按定义只取检索排序的第一段作为支持结论、丢弃其余摘录，因此冲突召回必然为 `0.00`；对照台在五道冻结题上冲突召回 `1.00`、引用覆盖 `1.00`、无证据占比 `0.00`。这是确定性的**机制对照**（验证系统绝不会吞掉反对证据或输出无引用事实句），在线开放检索结果不伪造离线冲突召回分数。

## 启动实时知乎 OpenAPI 服务（本地 / Docker）

将官方 Access Secret 写入宿主机受限文件（`chmod 600 ~/.config/zhihu-cli/token`）或环境变量 `ZHIHU_ACCESS_SECRET`，**严禁写入仓库、镜像层、命令参数或日志**。

### 本地一键启动实时检索

```bash
ZHIHU_RETRIEVER_MODE=zhihu-cli python3 app.py
# 若同时使用官方 zhihu-cli 可执行文件，可显式指定 ZHIHU_CLI_BIN=/absolute/path/to/zhihu-cli
```

### Docker 容器化部署

仓库根目录已提供完整 `Dockerfile`，国内云主机或轻量应用服务器可直接构建运行：

```bash
docker build -t citesplit .
docker run -d --name citesplit-live --restart unless-stopped \
  -p 80:8791 \
  -e ZHIHU_RETRIEVER_MODE=zhihu-cli \
  -e CITESPLIT_RATE_PER_MIN=20 \
  --env-file /etc/citesplit/zhihu.env \
  citesplit
```

- `CITESPLIT_RATE_PER_MIN`：单 IP 每分钟调用 `/api/run` 上限（超限返回 429）；若位于反向代理之后，设置 `CITESPLIT_TRUST_PROXY=1`。
- 检索层内置最大并发 `2` 与 429 后 `30s` 冷却；上游失败、超时或限流均按子问题优雅回退至离线摘录并明示原因，绝不白屏崩溃。

## 仓库安全与卫生

- `.gitignore` 严格排除 `__pycache__`、`.pytest_cache`、`.env`、`.env.*`、`.zhihu_token`、`*.token`、`*.key`、`*.pem`、`.DS_Store`。
- 全仓库通过 `gitleaks detect --source . --redact` 扫描：**0 leaks found**。
