# 用 Docker 镜像运行 ModelCenter

> 适用人群：拿到 `modelcenter` 镜像（或从 Docker Hub 拉取）后，想在自己电脑上跑一份的人。
> 整个过程不需要装 Python，只需要 Docker。

## 1. 准备 Docker

- **Windows / macOS**：安装并启动 [Docker Desktop](https://www.docker.com/products/docker-desktop/)（Windows 需要开启 WSL2）。
- **Linux**：
  ```bash
  curl -fsSL https://get.docker.com | sh
  ```

确认可用：`docker version` 能输出 Client 和 Server 版本。

## 2. 拉取镜像

```bash
docker pull yiruiwei/modelcenter:latest
```

## 3. 准备配置

服务启动必须有一个随机的 `SECRET_KEY`（不能用默认示例值）；要真正调用模型，还需要填上游 API Key。

在任意空目录下新建 `.env` 文件：

```ini
SECRET_KEY=请换成你自己的随机字符串
DEEPSEEK_API_KEY=你的 DeepSeek Key
GLM_API_KEY=你的智谱 GLM Key
```

- `SECRET_KEY`：随便敲一串 32 位以上的随机字母数字即可，例如 `openssl rand -base64 32` 的输出。
- 两个 API Key 可以先不填：页面、注册、登录都能正常用，但 Playground 和 `/v1/*` 调用会返回 502（没有可用上游）。

## 4. 启动

```bash
docker run -d --name modelcenter \
  -p 8000:8000 \
  --env-file .env \
  -v modelcenter-data:/app/data \
  --restart unless-stopped \
  yiruiwei/modelcenter:latest
```

镜像首次启动会自动执行数据库初始化（建表、写入模型目录和渠道）。

验证：

```bash
curl http://127.0.0.1:8000/healthz
# 期望：{"status":"ok"}
```

## 5. 打开使用

浏览器访问 <http://localhost:8000>：

1. **注册**一个普通账号 → 登录；
2. 到「API Key」页面创建一个 Key；
3. 打开 **Playground** 直接试，或按 `/docs/how-to` 用 OpenAI SDK 调 `http://localhost:8000/v1`。

首次启动会自动创建管理员账号 `admin@modelcenter.local`，密码是随机生成的，查看方式：

```bash
docker logs modelcenter 2>&1 | grep "generated admin password"
# Windows PowerShell:
# docker logs modelcenter 2>&1 | Select-String "generated admin password"
```

## 常用操作

| 操作 | 命令 |
|---|---|
| 查看日志 | `docker logs -f modelcenter` |
| 停止 | `docker stop modelcenter` |
| 再次启动 | `docker start modelcenter` |
| 删除容器（数据保留在卷里） | `docker rm -f modelcenter` |
| 升级镜像 | `docker pull <用户>/modelcenter:latest` → `docker rm -f modelcenter` → 重新执行第 4 步 |
| 8000 端口被占用 | 把 `-p 8000:8000` 改成 `-p 8080:8000`，访问 `http://localhost:8080` |

数据保存在名为 `modelcenter-data` 的 Docker 卷里，删除或重建容器不会丢；如果要彻底清空数据，执行 `docker volume rm modelcenter-data`。

## 常见问题

| 现象 | 原因与处理 |
|---|---|
| 启动报 `SECRET_KEY must be a random value` | `.env` 的 `SECRET_KEY` 没填或是默认占位值，换一个随机字符串 |
| 浏览器打不开 `localhost:8000` | 先看 `docker ps` 容器是否在运行，再看 `docker logs modelcenter` |
| 页面能开，但 Playground 返回 502 | 没有配置可用的 `DEEPSEEK_API_KEY` / `GLM_API_KEY`，或 Key 无效 |
| `port is already allocated` | 本机 8000 被占用，换 `-p 8080:8000` |
| Apple Silicon / ARM 机器拉取后无法启动 | 让发布者用 `docker buildx build --platform linux/amd64,linux/arm64` 构建多架构镜像，或本机执行 `docker build --platform linux/amd64 -t modelcenter .` |

## 给发布者：构建与推送

```bash
# 在项目根目录
docker build -t yiruiwei/modelcenter:latest .
docker login
docker push yiruiwei/modelcenter:latest
```

多架构（Intel + Apple Silicon）：

```bash
docker buildx build --platform linux/amd64,linux/arm64 \
  -t yiruiwei/modelcenter:latest --push .
```

国内网络如果拉不到 `python:3.11-slim` 或 pip 很慢，可以这样构建：

```bash
docker pull docker.m.daocloud.io/library/python:3.11-slim
docker tag docker.m.daocloud.io/library/python:3.11-slim python:3.11-slim
docker build --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
  -t yiruiwei/modelcenter:latest .
```

注意：镜像不包含 `.env`，不要把 Key 打进镜像；`docker run` 时不挂载 `/app/data` 卷的话，删除容器会丢数据。
