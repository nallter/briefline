# 简序协作部署手册

适用于同一家公司内部、允许共享项目的内容制作团队。一台主机只运行一个应用实例，数据库放在该主机的本地磁盘。全体成员能看到全部项目，角色限制操作权限。需要把不同客户的资料相互隔离时，请分开部署，分别设置域名、账号、数据库及访问权限。

## 上线前准备

- 主机需安装 Docker Engine 和支持 `--wait` 的 Compose v2。也可直接使用 Python 3.10+ 启动，详见项目首页。
- 仅允许运维人员访问主机、Docker、应用日志、数据库和备份。数据库内容按明文存储，建议启用磁盘加密并定期验证恢复流程。
- 名为 `workspace` 的 Compose 卷保存数据库。固定 Compose 项目名可以避免因目录改名误用空卷。示例使用 `briefline`，恢复演练另用一个项目名。
- 将生产环境的 `BRIEFLINE_DEMO` 保持为 `0`。如需初始化虚构项目，另选项目名和空卷，首次启动前设置该变量为 `1`。两套实例默认使用相同主机端口，不能同时运行。

## 首次启动

在含有 `compose.yaml` 的目录执行以下命令。第一次建库前先通过临时容器创建管理员，以免初始密码留在长期运行的容器日志里。

```sh
docker compose -p briefline build
docker compose -p briefline run --rm --no-deps briefline python server.py --reset-admin
docker compose -p briefline up -d --wait
docker compose -p briefline ps
```

保存临时容器输出的随机密码，访问 [本机工作台](http://127.0.0.1:8765)，以 `admin` 登录后立即更改密码。请勿把密码截图或提交到仓库。第二条命令对已存在的数据库会重置管理员密码并撤销该账号的所有会话，日常重启只执行 `up -d --wait`。

镜像使用 UID/GID 10001 的非特权进程，根文件系统只读。Compose 将新卷挂到 `/state`，由镜像预置的 `/state/db` 目录可供该进程写入。请勿将未配置权限的宿主目录直接覆盖此路径。容器对内监听 8765，主机端口只绑定回环地址。健康检查访问 `/api/me`，用于检查 HTTP 与数据库，不调用模型。

## 通过受控入口供团队访问

将反向代理部署在同一主机，配置内部域名、可信 TLS 证书、办公网或 VPN 访问控制。仅将 HTTPS 入口提供给团队。代理将网站根路径转发到 `http://127.0.0.1:8765`，保留浏览器原始 Host 和 Origin。不要开放容器端口到公网。以下为已有 Nginx HTTPS 虚拟主机内的转发片段。

```nginx
location / {
    proxy_pass http://127.0.0.1:8765;
    proxy_set_header Host $http_host;
    proxy_set_header Origin $http_origin;
    proxy_request_buffering on;
    client_max_body_size 1m;
}
```

在部署主机配置 `BRIEFLINE_ORIGIN=https://studio.example.com`，替换为实际访问源，含非标准端口且不带路径。可将这条非敏感设置写入受控的本地 `.env` 文件。执行 `docker compose -p briefline up -d --wait` 更新容器。配置后只用该域名访问，登录 Cookie 将启用 Secure。若返回 403，请核对域名、协议、端口和 Host 转发。

## 模型与业务资料

默认规则模式不调用外部端点。启用模型时由部署主机注入 `BRIEFLINE_BASE_URL`、`BRIEFLINE_MODEL`、`BRIEFLINE_API_KEY`。使用已授权的 HTTPS 服务，地址以 `/v1` 结束。容器内部的 `127.0.0.1` 指向容器自己。使用主机本地推理服务时，可选择在主机同机运行 Python 版本。

不要把密钥写入 Dockerfile、构建参数、命令历史或仓库。容器环境对 Docker 管理员可见，请限制管理权限，不要把 `docker inspect` 或展开配置的输出粘贴到工单。需要检查配置时使用 `docker compose config --quiet`。即便启用脱敏，也要确认简报、检索片段、稿件及反馈允许进入所选服务。

## 停服备份与恢复演练

升级前通知团队停止编辑，等待队列清空。以下命令适用于 Linux 主机的 POSIX shell，依赖原始二进制流重定向。旧版 Windows PowerShell 可能更改二进制流，请勿照搬其重定向命令。

```sh
set -eu
umask 077
mkdir -p backups
archive="backups/briefline-$(date -u +%Y%m%dT%H%M%SZ).tar"
docker compose -p briefline stop
(set -C; docker compose -p briefline run --rm -T --no-deps briefline tar -C /state/db -cf - . > "$archive")
tar -tf "$archive"
docker compose -p briefline up -d --wait
```

确认归档包含 `briefline.db` 和停机时仍存在的 WAL 等伴随文件。将归档放入加密、限制访问且异机保存的备份位置。若备份失败，请先确认故障原因，再恢复服务。切勿只复制运行中的数据库主文件。

以下演练沿用上面的 `archive` 变量。请只使用可信归档和从未使用的 Compose 项目名，避免改写现有数据。恢复容器不发布端口。检查通过后，可以安排维护时间，停掉旧实例，用恢复后的项目名启动新实例进行人工验收。

```sh
restore="briefline-check-$(date -u +%Y%m%d%H%M%S)"
docker compose -p "$restore" build
docker compose -p "$restore" run --rm -T --no-deps briefline tar -C /state/db --keep-old-files --no-same-owner -xf - < "$archive"
docker compose -p "$restore" run --rm -T --no-deps briefline python -c "import os, sqlite3; db=sqlite3.connect('file:'+os.environ['BRIEFLINE_DB']+'?mode=rw',uri=True); assert db.execute('PRAGMA integrity_check').fetchall()==[('ok',)]; print('projects:',db.execute('SELECT count(*) FROM projects').fetchone()[0]); db.execute('DELETE FROM sessions'); db.commit(); db.close()"
```

最后一条命令仅清空恢复副本中的历史会话，防止旧 Cookie 继续有效。恢复副本也包含业务数据，应遵循同样的保密和保留要求。正式切换前核对项目数量、最新稿件、审核与交付记录，检查备份时间点后停用的账号，并重新确认模型与代理配置。

## 升级与回滚

1. 记录当前版本与镜像，完成备份并在独立卷中验证后再升级。
2. 执行 `docker compose -p briefline up --build -d --wait`。检查服务状态，在受控入口验证登录、项目读取、编辑和审核。
3. 如需回滚，用旧版本代码和升级前的恢复副本启动，保留有新写入的数据库供核对。不要在同一个数据库上并行运行多个版本。避免使用会删除数据卷的清理选项。
