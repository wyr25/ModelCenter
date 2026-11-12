# 在 Node.js 中调用 ModelCenter

ModelCenter 的 `/v1/chat/completions` 与 OpenAI Chat Completions 兼容，可以直接用 OpenAI 官方 Node SDK。

## 安装

```bash
npm install openai
```

## 非流式调用

```js
import OpenAI from "openai";

const client = new OpenAI({
  apiKey: process.env.MODELCENTER_API_KEY, // mc_live_xxx
  baseURL: "http://127.0.0.1:8000/v1",
});

const response = await client.chat.completions.create({
  model: "mc-fast",
  messages: [
    { role: "system", content: "你是一个简洁的助手。" },
    { role: "user", content: "用一句话解释什么是 API 网关。" },
  ],
});

console.log(response.choices[0].message.content);
console.log(response.usage);
```

## 流式调用

```js
const stream = await client.chat.completions.create({
  model: "mc-fast",
  messages: [{ role: "user", content: "写一个 JavaScript 防抖函数。" }],
  stream: true,
});

for await (const chunk of stream) {
  process.stdout.write(chunk.choices[0]?.delta?.content ?? "");
}
```

## 不用 SDK，用 fetch

```js
const resp = await fetch("http://127.0.0.1:8000/v1/chat/completions", {
  method: "POST",
  headers: {
    Authorization: `Bearer ${process.env.MODELCENTER_API_KEY}`,
    "Content-Type": "application/json",
  },
  body: JSON.stringify({
    model: "mc-fast",
    messages: [{ role: "user", content: "只回复 ok" }],
    max_tokens: 8,
  }),
});

if (!resp.ok) {
  const err = await resp.json();
  throw new Error(`${resp.status} ${err.error.code}: ${err.error.message}`);
}

console.log(await resp.json());
```

## 错误码

与 [Python 教程](python.md) 一致：401 鉴权、402 额度、429 限流、404 模型不存在、502 上游不可用。
