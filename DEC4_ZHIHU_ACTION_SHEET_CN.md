# 知乎黑客松 S3 行动单（12-04 / 12-05 / 12-07）

时钟全是 **CST**。以官方 API（2026-11-22）为准，不以 `SPEC_AND_PLAN.md` 为准。报名 **2026-12-04 23:59**。提交窗口 **2026-12-05 10:00 – 2026-12-07 10:00**。组队可到 12-07 10:00，但报名本身不能拖过 12-04。每队 1 个作品、1 条赛道。截止后不能换文件。

必交：公网 Demo 链接、产品说明计划书。选交加分：GitHub / Gitee 仓库、公网视频链接。有登录必须给测试账号；本作品免登录，不填。

初审权重：场景价值 40、创新 25、完成度 25、体验 10。计划书和演示的 7% 只在决赛。开源组件可以合规使用，核心功能自己做，并在计划书里写明引用（计划书第 6 页已列）。

## 0. 现在的公网状态（2026-12-01 核验）

| 资源 | 地址 | 状态 |
| --- | --- | --- |
| 五题对照首页 | https://alphonshhhomenicmtu.github.io/citesplit-zhihu-hackathon-s3/ | HTTP 200（12-01 推送 810d09d 后实测） |
| 架构与走查 | https://alphonshhhomenicmtu.github.io/citesplit-zhihu-hackathon-s3/walkthrough.html | HTTP 200（12-01 推送 810d09d 后实测） |
| 计划书 PDF | https://alphonshhhomenicmtu.github.io/citesplit-zhihu-hackathon-s3/zhihu-s3-pitch-deck.pdf | HTTP 200（12-01 推送 810d09d 后实测） |
| 演示视频 | https://alphonshhhomenicmtu.github.io/citesplit-zhihu-hackathon-s3/zhihu-s3-demo-60s-1080p.mp4 | HTTP 200，`video/mp4`，片长 57.97 秒 |

首页打开就是对照台和「只取第一段」基线并排，第一题已选中，指标在首屏。旧链接 `demo-sandbox.html` 自动跳回首页。这些都是**离线冻结语料**，页眉写「赛前离线验证版」，不调用知乎检索。

视频文件名里的 `60s` 是旧标签，对外只写 **57.97 秒**（ffprobe 57.966667）。

## 1. 报名（12-04 23:59 前）

打开 https://www.zhihu.com/hackathon/register?activity_code=zhihu_hackathon_2026_p3  
用知乎账号报名。单人也要建一支 1 人队。赛道选 **AI × 知识与探索**。文案用 `REGISTRATION_COPY_CN.md`，体验链接填 Pages 首页。把队伍编号记在队内笔记。

报名前用无痕窗口打开上表四个地址，确认都能打开、视频能直接播放。

## 2. 12-05：换检索，部署在线 Demo

开幕式 12-05 10:00 讲接口，Token 进群后领。

**改哪里**：只改 `zhihu_s3/retriever.py`。正式版 `zhihu-cli` 的命令参数或回包格式和替身不同，就改 `search` 里的参数或 `decode_results`；也可以写一个可执行包装器，把回包转成 `[{id, title, url, excerpt}]`，用 `ZHIHU_CLI_BIN` 指过去。`zhihu_s3/pipeline.py` 不改：`_retrieve` 已经按 `ZHIHU_RETRIEVER_MODE=zhihu-cli` 切换，Planner、Verifier、Synthesizer 都不动。

**立场**：知乎原始摘录不带立场标签，由 `zhihu_s3/stance.py` 规则判定，每条附原文依据句，页面标「规则判定」。判不出的摘录照常显示但不当证据，该写「不下结论」就写。这一步已经写好并有测试，12-05 不用再动。

**顺序**：

1. 本地设 `ZHIHU_RETRIEVER_MODE=zhihu-cli`，先跑一题，看来源、超时和限流回退是否正常。
2. 用仓库根目录的 `Dockerfile` 构建镜像，把官方 `zhihu-cli` 装进去。
3. 部署到国内能稳定访问的云主机或容器服务（评委在国内，境外 Cloud Run 一类不当首选）。Token 只放服务器上的 env 文件或平台密钥设置，不进仓库、不进镜像。
4. 设 `CITESPLIT_RATE_PER_MIN=20`（每 IP 每分钟 20 次 `/api/run`，超出 429）。有反向代理再设 `CITESPLIT_TRUST_PROXY=1`。
5. 无痕窗口点完五题，3 分钟内走完。检索抖动时页面应回退离线摘录并写明原因，不白屏。
6. 把在线地址写进本单第 0 节表格，标成「在线 Demo」。

GitHub Pages 保持离线版，不改成实时检索的说法。

## 3. 提交（12-07 10:00 前）

1. Demo 链接：填 12-05 部署的在线地址。在线部署没成功，才填 Pages 首页，并在说明里写「离线冻结语料版」。
2. 计划书：上传 `docs/zhihu-s3-pitch-deck.pdf`（6 页，含开源组件引用）。
3. 仓库（选交）：https://github.com/alphonshhhomenicmtu/citesplit-zhihu-hackathon-s3
4. 视频（选交）：https://alphonshhhomenicmtu.github.io/citesplit-zhihu-hackathon-s3/zhihu-s3-demo-60s-1080p.mp4 ，片长写 57.97 秒。不填本机路径。

决赛若入围：12-19，深圳或腾讯会议，5 分钟 Demo + 3 分钟问答。那一天再准备。

计划书和 Demo 不能空，仓库和视频可以空。
