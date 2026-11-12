# ModelCenter 项目复盘

## 1. 目标与范围

目标：4 天内跑通「上游套餐/API → 平台额度池 → 限流分发 → 用户调用 → Token 计量 → 后付费账单」这条闭环，并留下可讲清楚的工程决策。

实际完成的核心范围：

- 2 个上游渠道：DeepSeek、智谱 GLM（GLM 路由已配置，真实 Key 待填）。
- 2 个对外模型：`mc-fast`、`mc-reason`，内部映射到上游真实模型名。
- 注册/登录、项目、API Key（SHA-256 哈希、只显示一次、可吊销）。
- OpenAI 兼容 `/v1/chat/completions`，非流式 + 流式 SSE。
- Claude Messages 非流式纯文本映射（`/v1/messages`）。
- Token 计量、成本/售价、请求级 `usage_logs`、月度账单与毛利。
- RPM/TPM/项目额度三级防护。
- 429/5xx/超时自动切换 + 连续失败熔断。
- 控制台：模型、Key、用量、账单。
- 三份接入教程、Dockerfile/Compose、README、PRD、竞品矩阵。

未完成/待补：

- Docker 构建（本机未安装 Docker，已用 uvicorn 验证）。
- 同学试用（需要线下找人）。
- 真实流式调用冒烟。
- Claude Messages 流式/工具调用；OpenAI Responses（当前 501 占位）。

## 2. 实测数据

> 只写真实发生过的，未测到的标 pending。

| 项目 | 结果 |
|---|---|
| 自动化测试 | 104 个，全绿 |
| 上游渠道 | 2 个（DeepSeek / GLM） |
| 对外模型 | 2 个（`mc-fast` / `mc-reason`） |
| 下游协议 | Chat Completions / Responses / Claude Messages（非流式）/ DashScope 原生（非流式） |
| 三级额度 | 渠道池 / 模型池 / 用户池均有自动化测试 |
| 真实 DeepSeek 调用 | 7 输入 / 1 输出 token |
| 单次成本 / 售价 | 22 微元 / 33 微元（毛利 11 微元） |
| 真实故障切换 | 停用 DeepSeek → GLM，8 / 3 token，成本 0、售价 60 微元 |
| 真实 Responses 调用 | 非流式 7 / 1 token；流式 8 个 SSE 事件，含 `response.completed` |
| 真实 DashScope 原生调用 | 7 / 1 token，返回 `output.choices` |
| RPM=1 连续请求 | 第 1 次 200，第 2 次 429，`Retry-After: 59` |
| 账单一致性 | `summarize_month` 225 微元 = `usage_logs` 直接求和 225 微元（6 次请求） |
| 同学试用 | pending |

明细见 [test-log.md](test-log.md)。

## 3. 发现了什么问题

### 3.1 SSE 的 data 行会被拆包

- 现象：流式响应里，一个 `data: {...}` 事件可能被拆到两个 chunk；原来按单 chunk 解析，`json.loads` 失败，usage 漏记成 0。
- 修复：在流式生成器里做字节缓冲，按 `\n\n` 切出完整事件再解析；流结束时解析剩余缓冲。
- 验证：新增 `test_stream_usage_split_across_chunks`，先看到 `(0, 0)` 失败，再修到 `(7, 3)` 通过。

### 3.2 计划顺序导致 Task 8 一写就绿

- 现象：GLM 路由、优先级、禁用过滤在 Task 4/6 已经提前实现，Task 8 的测试一写就通过。
- 处理：把它定位为「路由验收测试」，记入决策台账，而不是假装是新功能。
- 教训：计划里的任务边界要按「可独立验收的行为」切，不要按「文件」切。

### 3.3 故障切换改变了错误码语义

- 现象：Task 9 把「所有路由失败」统一成 `upstream_unavailable`，前面两个测试还断言 `upstream_error`，全量测试变红。
- 处理：以 Task 9 的计划为准，更新旧测试并记入台账。
- 教训：跨任务的错误契约要在一个地方定义，测试跟着契约走。

### 3.4 环境差异

- Python 3.14.2 比计划里的 3.11 新，依赖可用；如果某个 wheel 缺失，应回退 3.12。
- 本机没有 Docker，Dockerfile/Compose 只做了静态检查；部署时需要在服务器或免费 PaaS 上实际构建。
- GLM Key 已配置，真实故障切换已跑通（见 test-log：DeepSeek 停用后自动切 GLM）。

### 3.5 独立代码审查后的修复

实现完成后，我让一个全新的审查代理对整条分支做了一次只读代码审查。它确认了鉴权、租户隔离、整数计量、故障切换和 64 个测试的质量，同时找出了 2 个 Critical 和 12 个 Important。修复后测试从 64 增加到 78，真实 DeepSeek 冒烟复跑通过。

| 级别 | 发现 | 修复 |
|---|---|---|
| Critical | 客户端可传 `stream_options.include_usage=false`，关闭计量和 TPM | 无条件强制 `true`；非对象返回 400；加回归测试 |
| Critical | 默认/占位 `SECRET_KEY` 可伪造会话 Cookie | 默认/占位值启动即拒绝；本地生成随机 `.env` |
| Important | 流式全失败时不写 `usage_logs` | 无 route 也记 `status=error`、0 元；加测试 |
| Important | 流中途失败会切到下一渠道，拼接两个流 | 已发送字节后不再切换；发终止错误事件；加测试 |
| Important | 超过 72 字节的密码注册返回 500 | 注册返回 400 并提示；加测试 |
| Important | 小额费用显示成 ¥0.0000 | 页面改 6 位小数；加断言 |
| Important | Python 流式教程在 usage chunk 上 `IndexError` | 先判断 `chunk.choices` |
| Important | 上游 4xx 统一变成 502 | 4xx 透传；仅全失败/不可重试的 5xx 用 502 |
| Important | 用户账单接口泄露上游成本和毛利 | 普通用户只返回售价；管理员保留完整视图 |
| Important | 渠道 RPM/TPM 只存不生效 | 转发前扣渠道 RPM，成功后扣渠道 TPM；加测试 |
| Important | `seed` 不更新已有模型价格 | 幂等更新渠道/模型配置；加测试 |
| Important | 演示账号、默认管理员密码、自由额度 | 移除 demo；随机管理员密码；注册额度可配置（默认 ¥1，生产建议 0） |
| Important | SQLite 专属 `strftime` 破坏 PostgreSQL | 改为 `[month_start, next_month)` 范围查询 |
| Important | 流式/失败路径测试缺口 | 新增回归测试，总数 78 |

这次审查最大的收获：**测试全绿不代表没有漏洞**。例如 `include_usage=false` 的绕过路径，原有测试只发 `true`，根本没有覆盖；默认 `SECRET_KEY` 的问题也不会被功能测试发现。

### 3.6 多协议与三级额度的“补课”

- 现象：第一版计划为了 4 天收窄，明确写了“Responses 返回 501、国内原生接口选做、三级额度简化成两级”；但任务 PDF 把这三件事都列为“MVP 必须做”。两份文档冲突时，任务 PDF 是验收标准。
- 处理：补了 `/v1/responses`（非流式 + 流式最小映射）、DashScope 原生非流式入口、模型池与渠道池额度、单价快照、按渠道/用户聚合和只读运营后台。
- 验证：新增 `test_responses.py`（7 个）、`test_native.py`（7 个）、`test_quota_pools.py`（6 个）、`test_admin.py`（4 个），以及目录/明细展示上游路由的 2 个测试；测试从 78 增加到 104，全绿。
- 教训：写计划时，“4 天不做”只能作为排期，不能覆盖任务书的“必须做”；范围裁剪要显式标出验收风险。

## 4. 哪些假设成立 / 不成立

| 假设 | 结论 | 依据 |
|---|---|---|
| 两个 OpenAI 兼容上游足够跑通聚合链路 | 成立 | DeepSeek 主链路 200；停用 DeepSeek 后自动切到 GLM，渠道归属和计量都正确 |
| 以响应 `usage` 为准可以稳定计费 | 成立 | 真实响应带 usage，账单与明细一致 |
| 流式场景需要单独处理计量 | 成立 | 必须注入 `include_usage`，且要处理拆包 |
| 进程内限流够 MVP | 成立（单进程） | RPM=1 时第二次 429；多实例需换 Redis |
| 上游套餐额度可以稳定转售 | 未验证 | 需要核对厂商条款，属于商业风险 |
| 同学愿意为「统一入口 + 账单」付溢价 | 未验证 | 需要真实用户测试 |

## 5. 同学试用（待填）

流程：

完整流程见 [tester-guide.md](tester-guide.md)。

1. 给同学一份教程：A 用 [python.md](tutorials/python.md)，B 用 [node.md](tutorials/node.md)，
   C 用 [coding-tools.md](tutorials/coding-tools.md)。
2. 让他用自己的电脑注册、建 Key、按教程调一次 `mc-fast`；再试一次流式。
3. 记录：谁、哪天、调用几次、失败几次、一句原话反馈。
4. 如果失败，记录 `error.code`（401/402/429/502）。

| 同学 | 日期 | 教程 | 调用次数 | 失败次数 | 反馈 |
|---|---|---|---|---|---|
| A | | python.md | | | |
| B | | node.md | | | |
| C | | coding-tools.md | | | |

> 不要为了简历好看编数字。没有测到的就写 pending。

## 6. 简历表述

### 6.1 项目一句话

> 设计并实现 ModelCenter：一个面向学生开发者的 LLM API 聚合平台，聚合 DeepSeek 与智谱 GLM 两个上游，提供统一模型目录、项目级 API Key、Chat/Responses/Messages/百炼原生多协议网关、三级限流分发、Token 计量与后付费账单。

### 6.2 Bullet（可直接放简历）

- 设计并实现多上游 LLM API 聚合网关：统一模型目录与 `/v1/chat/completions`（含 SSE 流式）、`/v1/responses`（含流式）、Claude Messages 非流式映射，以及百炼 DashScope 原生入口。
- 实现渠道路由与故障切换：按优先级选择上游，429/5xx/超时自动切备用渠道，连续 3 次失败熔断 60 秒；渠道额度用完自动切备用。
- 实现渠道池/模型池/用户池三级额度：月度额度 + RPM/TPM + 健康状态，超限返回 429/402 和 `Retry-After`。
- 实现 Token 计量与账单：以响应 `usage` 为准，金额用整数微元，调用时快照单价/成本，成本与售价分离，失败请求 0 元；账单支持按模型、渠道、用户聚合并计算毛利。
- 编写 104 个自动化测试，覆盖鉴权、Key 生命周期、路由、故障切换、三级限流、计量、流式、四种协议映射、控制台与账单。
- 真实调用验证：DeepSeek 主链路 200，7/1 token，成本 22 微元、售价 33 微元；停用 DeepSeek 后自动切到 GLM，8/3 token；账单汇总与明细一致（126 = 126）。

### 6.3 待补数据（试用后填）

- 同学试用人数：`X`
- 累计调用次数：`Y`
- 成功率：`Z%`
- p95 延迟：`P ms`

> 没有测到的数据不要写进简历；面试被追问时编不出来。

## 7. 面试问答

**Q1：为什么金额用整数微元？**
A：浮点数在累加时会出现精度误差，账单会对不上。1 CNY = 1,000,000 micros，所有金额用整数存，四舍五入只在换算时做一次。

**Q2：为什么 API Key 只存哈希？**
A：数据库泄露时明文 Key 直接可用。只存 SHA-256，创建时显示一次；鉴权时对请求 Key 做哈希再查。密钥本身是随机串，不需要加盐。

**Q3：故障切换怎么做的？**
A：每个对外模型有多条路由，按 priority 排序。遇到 429/5xx/超时就记录渠道失败次数，切下一条；连续 3 次失败把 `disabled_until` 设为 60 秒后，后续请求直接跳过；成功一次清零。全部失败返回 502 `upstream_unavailable`。

**Q4：流式怎么计量？**
A：请求时注入 `stream_options.include_usage=true`，逐块透传；用字节缓冲按 `\n\n` 切完整 SSE 事件，解析最后一个带 `usage` 的 chunk；在 `finally` 里写 `usage_logs`，客户端断开也能记已产生的用量。

**Q5：限流怎么做的？**
A：固定窗口，`FixedWindowLimiter.check/consume`，key 维度是 `rpm:{api_key_id}` 和 `tpm:{api_key_id}`。RPM 请求前扣一次；TPM 请求前 check、响应后按实际 token consume。超限返回 429 + `Retry-After`。多实例要换 Redis。

**Q6：额度怎么算？**
A：项目有 `credit_limit_micros`，每次请求前用 `month_spend_micros` 求本月 `price_micros` 之和；达到上限返回 402 `insufficient_quota`。失败请求 price=0，不占额度。

**Q7：成本和售价为什么分开存？**
A：成本在 `model_routes`（同一个对外模型可能走不同上游，成本不同），售价在 `models`。账单能分别求和，算出毛利。

**Q8：多协议怎么体现？**
A：数据模型和路由里有 `protocol` 字段，网关按协议做适配层。当前实现了 OpenAI 兼容的 chat completions，以及 Claude Messages 的非流式纯文本映射；Responses 返回明确的 501，Claude Messages 的流式/工具调用在 Roadmap 里。这样不是"硬编码一个协议"，而是留了扩展点。

**Q9：最大的不足是什么？**
A：单进程限流、SQLite、没有真实支付、Claude Messages 未实现、同学试用样本还没补。生产化要换 Redis/Postgres、加管理后台和支付。

**Q10：如果重做，会怎么排？**
A：先做「一个上游 + 计量 + 账单」的最小闭环，再加第二渠道和故障切换；前端最后做。多协议不要一开始铺开，先用一个协议验证计量和账单，再抽象适配层。

## 8. 下一步

- 跑一次真实流式调用冒烟（目前流式只用假 SSE 覆盖）。
- 在服务器上构建 Docker 镜像，拿到公网地址。
- 找 1–3 名同学试用，补 test-log 和简历数据。
- 补 Claude Messages 流式与工具调用，让 Claude Code 完整可用。
- 生产化：Redis 限流、Postgres、管理后台、支付。
