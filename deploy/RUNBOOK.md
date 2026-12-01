# Docker 交付与宿主机操作

当前交付是独立 `email-agent` 服务，请使用独立的数据目录与 Compose 配置，不要与其它业务服务的数据库混用。

## 1. SSD 与宿主机预检

以下命令在 Linux **宿主机**执行。建议将数据、Docker 数据根目录、containerd 镜像存储及 Buildx 缓存均位于 SSD；例如部署目录可使用 `/opt/apps/email-agent` 或 `/mnt/ssd/apps/email-agent`，执行前请核实挂载路径。

部署目录建议 `/mnt/ssd/apps/email-agent`，与原项目分开。复制代码时使用生产构建文件清单，禁止把 `.runtime/`、开发 `.env`、浏览器缓存、原项目库或凭据整个复制进去。宿主目录路径可按环境调整，业务配置均通过环境变量传入。

在部署副本目录，以非 root 部署用户执行：

```sh
python3 scripts/prepare_deploy.py --data-dir /mnt/ssd/apps/email-agent/data
python3 scripts/preflight.py --ssd-root /mnt/ssd --data-dir /mnt/ssd/apps/email-agent/data
docker compose config --quiet
```

准备脚本只创建新 `.env`（0600），生成随机 API 密钥及 Graph 缓存加密密钥；不覆盖已有 `.env`、不打印密钥、不递归 chown 数据、不迁入邮箱。数据目录必须由 APP_UID 所有且为 0700。镜像通过 APP_UID/APP_GID 构建参数匹配该非 root 用户；不要把它们设为 0。需要管理员先准备目录时，仅对新建目标目录使用 `install -d -m 700 -o <UID> -g <GID> <目录>`，不要递归改变旧服务的数据权限。

preflight 检查挂载、Docker/Compose/Buildx 和 DockerRootDir；还必须人工核实 containerd 和所选 Buildx builder 的实际存储位置。DockerRootDir 合格不能独立证明外部 containerd/cloud builder 也在 SSD。迁移 Docker 数据根目录会影响其他服务，属于单独运维操作，不由此脚本自动执行。`.env` 内的 AGENT_DATA_DIR 必须与检查的目录一致。不要将完整 `docker compose config` 输出贴到聊天/日志，其中可能包含密钥；使用 `--quiet`。

## 2. 单架构首次启动

默认 MAIL_SYNC_ENABLED=false、AI_WORKER_ENABLED=false、DRY_RUN=true、AUTO_MOVE_ENABLED=false；初次启动不会自动读取邮箱或批量处理历史任务。LLM_BASE_URL 可直接设置为局域网 Ollama 的 HTTP(S) 地址，采用普通 Docker bridge 出站访问，不要求与 Ollama 同 Docker Network，也不使用 host network。Graph 经正常 HTTPS 出站。

```sh
docker compose build --pull
docker compose up -d
docker compose ps
docker compose logs --tail 50 email-agent
curl --fail http://127.0.0.1:8080/health
```

首次会自动执行 Alembic 初始化。已有受 Alembic 管理且需升级的 SQLite 库先生成一致性在线备份（/data/backups、0600、quick_check），成功后才迁移；备份失败立即停止。非空但不受 Alembic 管理的数据库被拒绝，防止误指向旧工作流数据库。已经处于 head 时不重复生成启动备份。启动失败不会打印 URL、SQL 参数或敏感配置。

Compose 默认只绑定宿主 127.0.0.1:8080，供本机/反向代理使用。容器以非 root、单 Uvicorn worker 运行；根文件系统只读，所有临时文件在持久卷 /data/tmp，不挂内存 tmpfs。服务持有实例文件锁跨 exec 保留，防止同一数据目录的第二个实例/迁移；不要 scale，不要绕过 entrypoint 并行运行 uvicorn 或迁移 CLI。app 的令牌/移动锁另行保留。

健康检查只在 database=ok 且 status 为 ok/degraded 时成功。LLM/Graph 不可用会显示 degraded，容器仍可保持 healthy；数据库故障则 unhealthy。健康接口只读查状态，Graph 状态来自同步工作器，不在每次探测时额外扫描邮箱。未启用同步时 graph=disabled；外部服务离线不自动切换云端。Docker restart 策略处理进程退出，**不会**仅因 unhealthy 自动重启。日志为 stdout/stderr，Docker json-file 每份 10 MB、保留 3 份，默认不记录 HTTP 访问 URL；应用日志配置屏蔽 HTTP 客户端 INFO。

## 3. HTTPS 与浏览器入口

默认地址仅可在主机访问。不要将访问密钥通过未加密的 LAN HTTP 传输。提供的 `deploy/Caddyfile.example` 用于现有代理新增独立站点，**不要替换旧站点配置**。应使用独立主机名根路径，例如 `email-agent.example.com`；网页使用根路径资源，不支持简单地挂到 `/email-agent/` 子路径。

- Caddy 在宿主运行：upstream 可用 `127.0.0.1:8080`。
- Caddy 已在容器运行：其 127.0.0.1 是自身；先检查容器名和网络，可将该现有代理显式加入 `email-agent_default`，upstream 设为 `email-agent:8080`，不为 V1 新增第二个核心服务。修改前备份原代理配置、检查冲突，执行 Caddy validate，通过后 reload；不要打印含旧凭据的完整配置。
- 为新主机名配置实际 LAN DNS；使用现有 Caddy 内部 CA 时，客户端或移动端设备需要信任对应根证书。证书/CA 私钥不进入项目。外部端口沿用实际代理的端口映射，不预先宣称 443 或 9443 已可用。
- SSE 需要流式转发与关闭缓冲，示例含 flush_interval -1。登录使用网页账号或 `.env` 的运维凭据，请确保在 HTTPS 下开启 `AUTH_COOKIE_SECURE=true`。

待 HTTPS 和认证实际通过后，可使用已验证的完整 HTTPS 地址访问工作台。

## 4. Graph 授权及现有数据接续

本交付不会自动复制开发凭据或开启同步。若使用全新账户，可在数据卷就绪后由用户选择账户执行：

```sh
docker compose run --rm --no-deps --entrypoint python email-agent -m app.adapters.graph.authorize
```

缓存写入 /data/graph-token-cache.enc（加密密钥来自 .env）。交互代码只显示在当前终端，不进文档。需要复用已有加密缓存时必须保留其对应的原密钥并核对同一账号、UID 与文件权限，不能直接用新生成密钥解密旧缓存。数据库通过 SQLite backup 接续独立 Email Agent 库，不直接复制活跃 db 文件，不共享旧求职库。接续操作应先备份并单独核对计数与授权，未完成时保持同步关闭。

确认范围和授权后，才在 .env 显式设置 MAIL_SYNC_ENABLED=true，重建核心服务启用持续同步；AI_WORKER_ENABLED 与自动移动分别独立配置。本阶段不因部署而自动处理历史分类队列。Mail.ReadWrite 不是自动移动开关；真实移动按用户授权操作，保持 DRY_RUN=true、AUTO_MOVE_ENABLED=false 的默认值。

## 5. 多架构构建

Dockerfile 不固定构建平台；每个阶段使用目标架构的 Python slim 镜像，基础镜像锁定多架构索引 digest。生产 requirements.lock 锁定全部 29 个依赖版本，均已单独验证 Python 3.12 ARM64/AMD64 wheel；构建只接受 binary wheels，无需 gcc/Rust/浏览器/Node。requirements.txt 保留直接依赖源，更新时应重新生成/验证锁与两种架构，不能只改其中一份。

在 SSD 上配置支持两种架构的 Buildx builder（原生节点或管理员配置的 emulation）。检查 `docker buildx inspect --bootstrap` 的 Platforms；本项目不自动安装 privileged binfmt，不切换现有生产 builder。

```sh
mkdir -p /mnt/ssd/build-cache/email-agent /mnt/ssd/artifacts/email-agent
docker buildx build \
  --platform linux/amd64,linux/arm64 \
  --cache-to type=local,dest=/mnt/ssd/build-cache/email-agent,mode=max \
  --output type=oci,dest=/mnt/ssd/artifacts/email-agent/email-agent-1.0.0.oci.tar \
  -t email-agent:1.0.0 .
```

该命令生成 OCI 多架构制品，不自动推送到公开仓库，不等于已安装运行镜像。后续构建可在已有缓存时增加 `--cache-from type=local,src=...`。普通 Pi 4 单架构 Compose build 可直接加载运行；经典 Docker 镜像存储通常不能用 `--load` 加载多架构索引，可分别针对 arm64/amd64 构建并在相应主机 smoke test。不能将“wheel 可用”或“基础镜像含该架构”记为应用镜像构建/运行成功。

## 6. 备份、升级及回滚

手动在线备份可执行：

```sh
docker compose exec email-agent python -m app.ops.backup
```

备份含邮件正文，独立于网页正文保留期限；管理访问和到期保留，并在独立介质保留可恢复副本。不要把缓存加密密钥与邮箱备份一起公开或上传代码仓库。

升级前保存旧镜像版本/digest、当前部署配置与在线数据库备份，停止本服务和任何外部 CLI 写入，确认目标配置后构建/启动新版。自动迁移备份是额外保护，不能代替运维备份。

需要回滚时：停止新服务（不要 `down -v`），保留失败数据库及可能存在的 sidecar 文件作诊断，选择已验证的升级前备份，在所有相关进程停止后恢复到独立目标目录并 quick_check。用对应旧版本镜像、旧配置和已匹配 schema 的恢复库启动；同时检查 token/文件权限和所有真实开关。不要让旧代码直接运行在已升级 schema 上，不盲目 Alembic downgrade，不自动重试 unknown 移动。实际备份恢复/旧镜像回滚仍需 W12 端到端演练。

## 7. 本地验证命令

```sh
python -B -m unittest discover -s tests -q
python -B tests/compose_w11.py
python -B tests/bootstrap_w11.py
```

第二项需要本机 Compose CLI（可通过 COMPOSE_BIN 指定一个已校验的独立客户端），不需要 Docker daemon；生成隔离的 .env 验证单服务配置与准备脚本不覆盖。第三项会占用 8080，使用合成数据库和不可用的本机模型地址；验证跨 exec 实例锁、SIGTERM、重启持久化及 degraded 探针，结束后停止临时服务。都不是容器测试。

实际容器验收建议核对：双架构应用镜像构建、非 root UID、只读根/卷写权限、empty DB 初始化、重启持久化、LLM 离线 healthy、Graph/LAN 路由、日志轮转、宿主 SSD/containerd/build cache、HTTPS/SSE 与移动端设备访问。

参考：[官方 Python 镜像架构清单](https://raw.githubusercontent.com/docker-library/official-images/master/library/python)、[Docker 多平台构建](https://docs.docker.com/build/building/multi-platform/)、[Compose 服务配置](https://docs.docker.com/reference/compose-file/services/)。

## 8. 无凭据交付包

在开发副本可生成源码交付包（不是 Docker 镜像）：

```sh
python3 scripts/package_release.py --output-dir /mnt/ssd/artifacts/email-agent --version 1.0.0
```

输出版本化 tar.gz、SHA256 文件及包内 SOURCE_MANIFEST.json。按明确文件清单及源码后缀打包，拒绝符号链接，排除运行目录、数据库、真实 .env、凭据和浏览器缓存；不覆盖同名已有包。在宿主验证 SHA256 并解压至独立部署目录后，再执行准备、预检和构建步骤。后续代码变化应重新生成新版本包，不把先前校验和当成当前源码证据。
