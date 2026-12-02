> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 园区余热接入目录发布

园区能管调度员用它处理余热接入交接口备案，输出撤站后仍可检索的有效交接窗口。交接口重命名与物理撤站同时生效。

## 终端演示

```sh
PYTHONPATH=src python3 -m heatjunction demo
python3 -m unittest -v
PYTHONPATH=src python3 -m heatjunction seed
PYTHONPATH=src python3 -m heatjunction find-junction sample_data/request.json
PYTHONPATH=src python3 -m heatjunction status
```

`demo` 在临时库跑完初始发布、增量、降级、现场回执、回滚和复查。`seed`、`publish`、`find-junction`、`feedback` 与 `status` 则共享 `--db` 所指的 SQLite 台账，进程重启可继续使用。首次样本发布的预期版本为 0；同一个导入命令可以重复执行。

现场回执先由 `find-junction` 响应里的 `request`（曝光号）关联，再用 `feedback` 子命令或 `POST /api/outcomes` 提交；回执只接受原推荐列出的交接口，重试不重复计数，管段改版后旧回执自动失效，下一次仍用 `find-junction` 回查排位。完整规则见 [docs/SPEC.md](docs/SPEC.md) 与 [docs/DEPTH.md](docs/DEPTH.md) 的 RC-1..RC-8。

## 本机 API

```sh
docker compose up -d --build --wait
docker compose exec -T app python3 -m heatjunction seed
curl -s http://127.0.0.1:18363/healthz
curl -s http://127.0.0.1:18363/routes
curl -s http://127.0.0.1:18363/api/find-junction \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer heatjunction-replay-local' \
  --data-binary @sample_data/request.json
docker compose down
```

如需更换本机监听端口，启动 Compose 时设置 `HTTP_PORT`。CLI 可用 `--db` 指定台账位置。

`sample_data/heat_interchange_register.json` 保存可重放的台账变更和查询请求。服务应答包含发布版本、各模块所用配置、结果和降级原因。业务字段见 [接口与数据契约](docs/SPEC.md)，业务规则与单独的回归测试见 [规则和回归索引](docs/DEPTH.md)。
