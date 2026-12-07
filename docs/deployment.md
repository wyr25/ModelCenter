# 部署说明

> 目标：给出一份“别人照着做也能跑通”的部署文档，并明确每种方案的适用边界。
> 任务书要求“部署上线到指定服务器”；如果老师提供了服务器，优先用方案 A。
> 没有服务器时，方案 B 用免费 PaaS 拿公网地址；方案 C 只适合临时演示。

## 先选：你要的是哪种入口

| 方案 | 成本 | 稳定性 | 适合 |
|---|---|---|---|
| 本地 + 隧道 | 0 | 电脑关机/断网就失效 | 面试前临时演示 |
| Render 免费 + Neon | 0 | 15 分钟无请求休眠，冷启动 30–60 秒 | 课程提交/短期公网 |
| 云服务器 + Docker + Caddy | ¥10–30/月 | 稳定，可绑域名 | 长期给同学用 |

如果只是面试演示，方案 C 足够；如果要“大家都能长期用”，选方案 A 的云服务器，
至少也要 Render 付费实例，别用免费实例承诺长期在线。

### 最快拿到公网地址（Render + Neon，约 15 分钟）

1. Neon 建库，复制 `postgresql+psycopg://...` 连接串。
2. 把代码推到 GitHub。
3. Render → New → Blueprint → 选仓库；填 `DATABASE_URL`、`DEEPSEEK_API_KEY`、`GLM_API_KEY`。
4. 打开 `https://<name>.onrender.com/healthz`，看到 `{"status":"ok"}`。
5. 注册 → 建 Key → 打开 `/console/playground` 试一次。

## 方案 A：老师指定的服务器（Docker Compose）

### 1. 服务器准备

- 一台能 SSH 登录的 Linux 服务器（Ubuntu 22.04 示例）。
- 安全组放行 8000（或 80/443，如果加 Nginx/Caddy）。

### 2. 安装 Docker

```bash
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER
# 重新登录后生效
```

### 3. 拉代码、配环境

```bash
git clone <你的仓库地址> modelcenter
cd modelcenter
cp .env.example .env
```

编辑 `.env`：

```bash
SECRET_KEY=<随机 32 字节>
DEEPSEEK_API_KEY=<你的 Key>
GLM_API_KEY=<你的 Key>
COOKIE_SECURE=false   # 如果前面有 HTTPS 反代，改成 true
```

生成随机 SECRET_KEY：

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

### 4. 启动

```bash
docker compose up -d --build
curl http://127.0.0.1:8000/healthz
```

浏览器访问 `http://<服务器公网 IP>:8000`。

### 5. 生产建议

- 用 Caddy/Nginx 加 HTTPS；Caddy 最简：

```caddyfile
modelcenter.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

- HTTPS 生效后，把 `.env` 里的 `COOKIE_SECURE=true` 并重启。
- SQLite 数据在 `./data/modelcenter.db`；定期备份这个文件。
- 多实例部署前把进程内限流换成 Redis（当前未做）。

---

## 方案 B：免费 PaaS（Render + Neon PostgreSQL）

适合没有服务器、但需要一个**稳定公网地址**的情况。免费额度足够课程项目。

### 1. 建数据库（Neon）

1. 注册 [Neon](https://neon.tech)，新建项目。
2. 复制连接串，改成 SQLAlchemy 的 psycopg 格式：

```text
postgresql+psycopg://<user>:<password>@<host>/<db>?sslmode=require
```

### 2. 推代码到 GitHub

```bash
git remote add origin https://github.com/<你>/modelcenter.git
git push -u origin main
```

### 3. Render 部署

1. 注册 [Render](https://render.com)，New → Blueprint，选择仓库。
2. 仓库里的 `render.yaml` 会自动创建一个 free web service。
3. 在 Environment 里填：
   - `DATABASE_URL`：第 1 步的 Neon 连接串
   - `DEEPSEEK_API_KEY`
   - `GLM_API_KEY`
4. Deploy。首次启动会执行 `python -m app.seed` 建表并写入渠道/模型。
5. 打开 Render 给的 `https://<name>.onrender.com`，访问 `/healthz`。

### 4. 验证

```bash
curl https://<name>.onrender.com/healthz
```

然后注册 → 创建 Key → 调一次 `mc-fast`，到控制台确认 `usage_logs` 有记录。

### 5. 免费额度限制

- Render 免费实例 15 分钟无请求会休眠，冷启动约 30–60 秒。
- 不要用 SQLite 跑免费 PaaS：容器磁盘是临时的，重启会丢数据。
- Neon 免费额度足够小规模试用；连接串不要提交到 Git。

---

## 方案 C：临时公网演示（隧道）

只适合“给同学演示 1 小时”，不是正式部署。

```bash
# 本机先启动
uvicorn app.main:app --host 127.0.0.1 --port 8000

# 另开一个终端
ssh -p 443 -R0:127.0.0.1:8000 a.pinggy.io
```

拿到 `https://xxx.a.free.pinggy.link` 后发给同学。

注意：

- 电脑关机/断网，地址立即失效。
- 免费隧道有访问时长限制。
- 不要把长期可用的 Key 暴露在公网；演示结束就关掉。

---

## 部署后检查清单

- [ ] `/healthz` 返回 `{"status":"ok"}`
- [ ] 注册新用户成功，自动创建默认项目
- [ ] 创建 API Key，明文只显示一次
- [ ] `POST /v1/chat/completions` 返回 200，`model` 是 `mc-fast`
- [ ] 控制台“最近调用”能看到记录
- [ ] `/console/billing` 能看到本月账单
- [ ] 管理员登录 `/admin` 能看到渠道池/模型池/用户池
- [ ] `/v1/responses` 非流式返回 `object: "response"`
- [ ] DashScope 原生入口返回 `output.choices`
- [ ] 把 Key 的 RPM 设为 1，第二次请求返回 429 + `Retry-After`
- [ ] 停用一个渠道，请求自动切到备用渠道

## 常见问题

| 现象 | 排查 |
|---|---|
| 启动报 `SECRET_KEY must be a random value` | `.env` 里还是占位值，生成一个随机值 |
| 页面能开但登录后立刻退出 | HTTPS 下 `COOKIE_SECURE=true` 没设，或反代没传 `X-Forwarded-Proto` |
| 调用返回 502 `upstream_unavailable` | 两个上游 Key 都没配，或渠道额度/健康状态被熔断 |
| 免费实例第一次请求很慢 | Render 冷启动，等 30–60 秒 |
| 重启后数据没了 | 用了 SQLite + 临时磁盘，换 Neon/Postgres |
