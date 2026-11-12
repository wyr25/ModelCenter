# ModelCenter 测试日志

> 只记录真实发生过的调用与结果；未执行的项目明确标为 pending，不补写数字。

## 环境

- 日期：2026-11-12
- 系统：Windows 11
- Python：3.14.2（项目要求 3.11+）
- 数据库：SQLite
- 入口：`TestClient(create_app())`，真实上游 `api.deepseek.com` + `open.bigmodel.cn`
- 上游 Key：`DEEPSEEK_API_KEY`、`GLM_API_KEY` 均已配置

## 端到端结果

| # | 场景 | 对外模型 | 上游渠道 | 请求 ID | 输入/输出 Token | 成本（微元） | 售价（微元） | 结果 |
|---|---|---|---|---|---|---|---|---|
| 1 | 主链路（非流式） | `mc-fast` | deepseek | `7ba0dc4812f247a5813af99a556a8a55` | 7 / 1 | 22 | 33 | 200 |
| 2 | 主链路（非流式） | `mc-fast` | deepseek | `6e314289569e4ad9a0c8f0d84ba77f03` | 7 / 1 | 22 | 33 | 200 |
| 3 | 修复轮后复跑 | `mc-fast` | deepseek | `d6b7d612b08e49f28a99fdd79715b6ef` | 7 / 1 | 22 | 33 | 200 |
| 4 | 主链路（故障切换运行） | `mc-fast` | deepseek | `928a6665f48a4cb78c00382fd47860c7` | 7 / 1 | 22 | 33 | 200 |
| 5 | 停用 DeepSeek 后自动切换 | `mc-fast` | **glm** | `97224eeb1ff741ffb8ae3a7e1bc3b9d0` | 8 / 3 | 0 | 60 | 200 |
| 6 | RPM=1 第 1 次 | `mc-fast` | deepseek | `81a9a775ca5f4442b4c6e03b05182369` | 7 / 1 | 22 | 33 | 200 |
| 7 | RPM=1 第 2 次 | `mc-fast` | — | — | — | — | — | 429，`Retry-After: 59` |
| 8 | 账单一致性 | — | — | — | — | — | 汇总 126 / 明细 126 | 一致 |

### 计算核对

- DeepSeek 主链路成本：7 × ¥2/M + 1 × ¥8/M = 14 + 8 = 22 微元
- DeepSeek 主链路售价：7 × ¥3/M + 1 × ¥12/M = 21 + 12 = 33 微元
- GLM 故障切换售价：8 × ¥3/M + 3 × ¥12/M = 24 + 36 = 60 微元
- GLM 故障切换成本：演示配置把 `glm-4-flash` 成本设为 0，所以成本 0、毛利 60 微元
- 最新账单：33（主链路）+ 60（故障切换）+ 33（429 第 1 次）= 126 微元，与明细一致

### 故障切换验证

1. 把 `deepseek` 渠道的 `status` 改为 `disabled`。
2. 用同一个 `mc-fast` 请求调用。
3. 响应 200，`model` 仍是 `mc-fast`，但 `usage_logs.channel_id` 指向 `glm`。
4. 恢复 `deepseek` 的 `status`。
5. 结论：路由优先级、故障切换、计量归属都按预期工作。

### 未执行

- **真实流式调用**：自动化测试用假 SSE 覆盖；真实 Key 的流式冒烟未跑。
- **Docker 构建 / 公网部署**：本机未安装 Docker，未部署到公网。
- **同学试用**：pending，见下方表格。

## 复现方式

```bash
# 项目根目录
PYTHONPATH=. python scripts/smoke_test.py
```

脚本会：

1. 创建一个一次性的 smoke 用户/项目/Key（只打印前缀，不打印明文）。
2. 真实调用 `mc-fast` 主链路。
3. 若配置了 GLM Key，临时停用 DeepSeek，验证自动切换。
4. 把 Key 的 RPM 设为 1，连续请求两次，打印 429 与 `Retry-After`。
5. 对比 `summarize_month` 与 `usage_logs` 直接求和。

> 每跑一次会产生少量真实费用（本机测试约 0.0001 元级别）。

## 同学试用记录（待填）

| 同学 | 日期 | 使用教程 | 调用次数 | 失败次数 | 反馈 |
|---|---|---|---|---|---|
| A | | python.md | | | |
| B | | node.md | | | |
| C | | coding-tools.md | | | |

填写要求：

- 只写实际发生的调用。
- 失败次数包含 401/402/429/502，最好附上 `error.code`。
- 反馈尽量用原话，不要润色成"很好用"。
