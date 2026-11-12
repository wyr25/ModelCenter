# 如何获取 ModelCenter API Key

## 1. 注册

打开部署地址，点击右上角「注册」，填写邮箱和至少 8 位密码。

注册成功后会自动创建一个「默认项目」，并进入控制台。

## 2. 创建 Key

1. 进入 `/console/keys`（导航栏「API Key」）。
2. 选择项目，填写 Key 名称（例如 `laptop`）。
3. 点击「生成 Key」。
4. **复制页面上显示的明文 Key**，格式类似：

```text
mc_live_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
```

> 明文只显示这一次。数据库只保存 SHA-256 哈希，刷新页面后就看不到了。

## 3. 保管

- 不要把 Key 提交到 Git、发到群里或写进前端代码。
- 建议放在环境变量里：

```bash
export MODELCENTER_API_KEY="mc_live_xxx"
```

## 4. 吊销

在 `/console/keys` 页面点击「吊销」。吊销后该 Key 立即失效，后续请求会返回：

```json
{"error": {"message": "API Key 无效或已吊销。", "type": "invalid_request_error", "code": "invalid_api_key"}}
```
