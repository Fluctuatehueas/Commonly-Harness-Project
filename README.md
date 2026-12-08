# Common Harness

**中文** | [English](./README.en.md)

> 业务无关、可源码交付、可嵌入既有后端系统的通用 Agent 运行时。
> 用 Harness Engineering 的方法，把大模型的概率性生成能力约束成**可操作、可恢复、可审计、可持续改进**的任务执行能力。

> 当前 `main` 分支只保留许可证与本说明页。**完整源码在版本分支上**，请按下方版本导航选择对应分支获取。

---

## 1. 项目简介

直接调用大模型 API 只能得到「一次生成」，得不到「一次可靠执行」。两者之间的差距，就是 Harness 要补的部分：

| 层 | 解决的问题 | 实现方式 |
| :-- | :-- | :-- |
| 上下文 | 每轮该看到什么、太长怎么办 | 上下文注入、渐进式披露、工具结果卸载、自动摘要、主动压缩与压缩评估 |
| 工具 | 工具从哪来、在哪执行、怎么隔离 | MCP 工具、内置工具、子 Agent 工具、OpenSandbox 隔离执行 |
| 编排 | 先做什么、何时委派、何时停 | LangGraph 主图、`write_todos`、同步/异步子 Agent、HITL 审批 |
| 记忆 | 会话到哪了、重启后还在不在 | PostgreSQL Checkpointer + Store、用户偏好、项目与会话索引 |
| 观测 | 中间做了什么、为什么失败 | 轨迹事件、Token 统计、上下文占用监控、调度检查点 |
| 约束 | 调错工具、越权、循环、沙箱挂掉 | 调用上限、路径校验、HITL、沙箱代理热替换、重试与降级 |

**它不是什么**：不是行业业务系统（不含业务逻辑与业务提示词）、不是 RAG 产品或向量库、不是 MCP Server（只做 Host / Client）、不是账号权限中心（身份由网关注入）。

**技术栈**

| 层 | 选型 |
| :-- | :-- |
| 内核 | Python 3.12+ · FastAPI · LangGraph · deepagents |
| 前端 | Vue 3 · TypeScript · Element Plus · Pinia · ECharts |
| 桌面端 | Electron · electron-vite |
| 存储 | PostgreSQL（LangGraph 持久化）· 可选 MySQL（认证存储） |
| 执行隔离 | OpenSandbox |
| 模型 | DeepSeek 兼容接口 |

**核心能力**：对话与 SSE 流式、HITL 中断审批、沙箱与热替换、技能管理、MCP 客户端、同步/异步子 Agent、上下文工程与压缩评估、长期记忆、项目工作区、轨迹与用量、Agent 团队、消息反馈与重试、会话归档、RAG 接入、任务调度（分档 / 计划 / 检查点）、插件系统与插件市场、命令系统、语音输入。

---

## 2. 版本导航

| 分支 | 版本 | 最近提交 | 定位 | 主要内容 |
| :-- | :-- | :-- | :-- | :-- |
| `v1.0` | v1.0 | 2026-11-26 | 首个完整版本（原 `main` 历史，保留全部提交） | 对话/SSE、HITL、沙箱、技能、MCP、子 Agent、上下文工程、任务流、RAG、调度、轨迹 |
| `v1.1` | v1.1 | 2026-12-06 | 功能扩展版本 | 插件系统与插件市场、命令系统、任务流命令触发、DeepSeek 官方模型/余额/会话标题、语音输入、隐私提醒、快捷选项、沙箱 OpenCV、上下文压缩修复 |
| `v1.2` | v1.2（开发中） | 2026-12-06 | **最新开发线** | 后续迭代在 `v1.2` 上继续；当前与 `v1.1` 指向同一提交 |
| `main` | — | — | 仓库门面 | 仅保留 `LICENSE` 与 `README`，不含源码 |

**获取完整代码**

```bash
git clone -b v1.2 git@github.com:Fluctuatehueas/Commonly-Harness-Project.git
# 或指定稳定版本
git clone -b v1.0 git@github.com:Fluctuatehueas/Commonly-Harness-Project.git
```

HTTPS 方式：`https://github.com/Fluctuatehueas/Commonly-Harness-Project.git`。

各分支的完整文档（设计、开发、接口、使用、运维）见仓库 [Wiki](https://github.com/Fluctuatehueas/Commonly-Harness-Project/wiki)。

---

## 3. 开发者快速部署

以下流程以 `v1.2` 分支为例，目标是把后端 + 沙箱 + Web 控制台在本机跑起来。

### 3.1 前置条件

| 依赖 | 要求 |
| :-- | :-- |
| Python | 3.12+ |
| Node.js | `^22.18.0` 或 `>=24.12.0` |
| PostgreSQL | 13+（推荐 16），用于 LangGraph 持久化 |
| Docker | 构建沙箱镜像 |
| OpenSandbox Server | 可访问地址 + API Key |
| 模型服务 | DeepSeek 兼容接口的 API Key |
| Linux 宿主机 | 用于构建并运行沙箱镜像（Windows / Docker Desktop 需走服务端代理） |

### 3.2 后端

```powershell
git clone -b v1.2 git@github.com:Fluctuatehueas/Commonly-Harness-Project.git
cd Commonly-Harness-Project

python -m venv .venv
.\.venv\Scripts\Activate.ps1          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

Copy-Item .env.example .env
```

`.env` 至少要填写这几项，其余可先用默认值：

```dotenv
DEEPSEEK_API_KEY=sk-xxx
DB_HOST=127.0.0.1
DB_PORT=5432
DB_NAME=harness_db
DB_USER=harness
DB_PASSWORD=123456
OPEN_SANDBOX_HOST=127.0.0.1
OPEN_SANDBOX_PORT=18083
OPEN_SANDBOX_API_KEY=sk-harness-local-7c1a9e4b2d8f6a35
```

**启动 PostgreSQL**（可用 Docker 代替已有实例）：

```powershell
docker run -d --name harness-postgres `
  -e POSTGRES_USER=harness -e POSTGRES_PASSWORD=123456 -e POSTGRES_DB=harness_db `
  -p 5432:5432 -v harness_pgdata:/var/lib/postgresql/data postgres:16
```

表结构由各模块首次使用时自动创建，无需手工建表。沙箱服务按下一节部署完成后，再启动后端：

```powershell
.\.venv\Scripts\python.exe main.py
```

### 3.3 部署沙箱服务（Linux 宿主机）

沙箱镜像必须由宿主机上的 Dockerfile 构建，所以先把三个文件拷过去（它们不会随依赖自动同步）：

```bash
# 开发机（仓库根目录）
tar czf sandbox-deploy.tar.gz sandbox/Dockerfile sandbox/setup-runtime.sh sandbox/sandbox.toml
scp sandbox-deploy.tar.gz root@<Linux主机IP>:/opt/opensandbox/

# Linux 宿主机
mkdir -p /opt/opensandbox && cd /opt/opensandbox
tar xzf sandbox-deploy.tar.gz && mv sandbox/sandbox.toml sandbox.toml
chmod +x sandbox/setup-runtime.sh
sed -i 's/\r$//' sandbox/setup-runtime.sh        # Windows 拷贝过来是 CRLF，必须转换
sed -i '1s/^\xEF\xBB\xBF//' sandbox.toml          # 清除 BOM

DOCKER_BUILDKIT=1 docker build -t myagent-sandbox:1 sandbox
uv tool install 'opensandbox-server==0.1.14'
opensandbox-server --config /opt/opensandbox/sandbox.toml
```

目录关系：`sandbox/Dockerfile` 通过 `COPY setup-runtime.sh` 引用同目录脚本，二者必须放在同一个构建上下文里；`sandbox.toml` 放在 `sandbox/` 的上一层。

`sandbox/sandbox.toml` 中的 `api_key` 必须与 `.env` 的 `OPEN_SANDBOX_API_KEY` 一致，`port` 必须与 `OPEN_SANDBOX_PORT` 一致。

**开放沙箱端口（防火墙 / 安全组）**

远程访问沙箱时，如果 Linux 主机防火墙或云安全组未放行 `OPEN_SANDBOX_PORT`，典型现象是**连接超时**而不是 401。默认端口为 `18083`；如果你的环境改成 `18031` 等其他端口，把下面命令里的端口同步替换即可。

```bash
# 1. 先确认当前启用的防火墙
systemctl status firewalld
ufw status
iptables -L -n

# 2. firewalld（CentOS / RHEL / Rocky）
sudo firewall-cmd --permanent --add-port=18083/tcp
sudo firewall-cmd --reload
sudo firewall-cmd --list-ports

# 3. ufw（Ubuntu / Debian）
sudo ufw allow 18083/tcp comment 'opensandbox'
sudo ufw reload
sudo ufw status

# 4. iptables（前两者都未使用时；规则默认不持久）
sudo iptables -I INPUT -p tcp --dport 18083 -j ACCEPT
sudo iptables -L INPUT -n --line-numbers
# 持久化（按系统二选一）：
sudo netfilter-persistent save                 # Debian / Ubuntu
sudo service iptables save                     # CentOS / RHEL（需 iptables-services）
```

放行后验证监听地址与连通性：

```bash
# Linux 主机：必须是 0.0.0.0:18083，不能是 127.0.0.1:18083
ss -lntp | grep 18083

# 跨机验证
curl http://<Linux主机IP>:18083/health
```

```powershell
# Windows 侧
Test-NetConnection <Linux主机IP> -Port 18083
```

两个容易漏的点：`sandbox.toml` 的 `server.host` 必须是 `0.0.0.0`；云主机还要在控制台安全组放行同一端口。`firewalld`、`ufw`、`iptables` 不要混用，只选当前系统实际启用的那一套。

### 3.4 前端

```powershell
# Web 控制台
cd frontend/HarnessControlPlatform
npm install
npm run dev                 # 默认 http://localhost:5173

# 桌面端（可选）
cd frontend/Desktop/HarnessDesktop
npm install
npm run dev                 # electron-vite 开发
npm run build:win           # 另有 build:mac / build:linux
```

前端默认请求 `http://127.0.0.1:8000`。后端不同源时，在 `frontend/HarnessControlPlatform/.env.production` 设置 `VITE_API_BASE_URL`，并把前端地址加入后端的 `HARNESS_CORS_ORIGINS`。

### 3.5 验证

| 检查项 | 命令 | 期望 |
| :-- | :-- | :-- |
| 存活探针 | `curl http://127.0.0.1:8000/health` | `{"status":"ok",...}` |
| 接口文档 | 打开 `http://127.0.0.1:8000/docs` | Swagger 可加载 |
| 沙箱可达 | `curl http://<沙箱IP>:18083/health` | 200 |
| 运行自检 | `curl http://127.0.0.1:8000/settings/readiness` | `llm` / `sandbox` 状态与实际配置一致 |
| 一条对话 | `POST /chat`，body `{"message":"你好","user_id":"alice"}` | 返回模型回答 |

### 3.6 常见问题

| 现象 | 原因 | 处理 |
| :-- | :-- | :-- |
| `error while attempting to bind on address` | 端口被占用 | 改 `HARNESS_API_PORT`，或停止占用进程 |
| 后端启动失败、前端提示「后端服务不可达」 | PostgreSQL 不可达或连接信息未填 | 检查 `DB_HOST` / `DB_USER` / `DB_PASSWORD` 并确认数据库已启动 |
| 工作台弹出「大模型尚未配置」 | `DEEPSEEK_API_KEY` 为空 | 在系统设置中填写并保存（热更新），或重启后端 |
| 沙箱创建失败 | 服务未启动 / API Key 不一致 / 时间不同步 | 检查端口 18083、比对 Key、同步时间 |
| 连接沙箱超时（不是 401） | 防火墙或云安全组未放行端口 | 按 3.3 放行 `OPEN_SANDBOX_PORT`，并确认监听在 `0.0.0.0` |
| 前端请求被浏览器拦截 | 跨域未放行 | 把前端地址加入 `HARNESS_CORS_ORIGINS` |

---

## 4. 文档

完整文档已迁移至 [Wiki](https://github.com/Fluctuatehueas/Commonly-Harness-Project/wiki)，按版本拆分，涵盖：

- 项目描述与架构图
- 设计文档（Agent、上下文、任务流、调度、RAG、沙箱、插件…）
- 开发文档与接口文档
- 接入流程与避坑指南
- 部署与运维

---

Author: GuiQiHueas · License: [MIT](./LICENSE)
