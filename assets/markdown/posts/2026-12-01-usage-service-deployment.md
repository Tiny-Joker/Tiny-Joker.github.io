# 用量自动统计服务部署与调用说明

- 整理日期：2026-12-01
- 部署目录：`<部署目录>/`
- 目标：每天自动生成 SGLang 模型服务的 token / 用户（来源 IP）用量报告，并通过 HTTP 供外部 PC 查询。

---

## 1. 整体架构

这里由两个独立部分组成：

1. **生成脚本（短生命周期）**：`daily_usage_report.py`
   - 由 cron 每天执行一次；
   - 从 Docker 日志和 `/metrics` 读取数据；
   - 生成当天的 Markdown 报告和 JSON 摘要。
2. **HTTP 服务（长生命周期）**：`usage_server.py`
   - 常驻后台，监听 `0.0.0.0:8081`；
   - 每次请求时实时读取目录里的报告文件并返回；
   - 自身不缓存、不修改数据。

数据流：

```text
Docker 容器日志 + /metrics
        │
        ▼ 每天 08:05 (CST) cron 执行
daily_usage_report.py
        │
        ├── usage-report-YYYY-MM-DD.md
        └── usage-summary-YYYY-MM-DD.json
                    │
                    ▼ 外部请求时实时读取
usage_server.py (0.0.0.0:8081)
                    │
                    ▼
        浏览器 / curl / Python 客户端
```

---

## 2. 目录文件说明

| 文件 | 作用 |
|---|---|
| `daily_usage_report.py` | 每日报告生成脚本 |
| `usage_server.py` | 只读 HTTP 服务 |
| `sglang-usage-report.md` | 早期生成的完整历史汇报 |
| `usage-report-YYYY-MM-DD.md` | 按 UTC 日期生成的每日 Markdown 报告 |
| `usage-summary-YYYY-MM-DD.json` | 每日结构化 JSON 摘要 |
| `metrics-snapshots.log` | 每次运行追加的 `/metrics` 计数器快照 |
| `usage-server.log` | HTTP 服务运行日志 |
| `cron.log` | 每日生成任务日志 |

---

## 3. 服务是怎么跑起来的

启动命令：

```bash
cd <部署目录>
nohup /usr/bin/python3 usage_server.py >> usage-server.log 2>&1 &
```

说明：

- `nohup`：终端关闭后进程继续运行；
- `&`：放到后台；
- `>> usage-server.log 2>&1`：输出和错误都写入日志；
- 脚本内绑定 `HOST = "0.0.0.0"`、`PORT = 8081`，因此会监听这台机器的所有网卡。

查看当前监听和进程：

```bash
ss -lntp | grep ':8081'
ps -ef | grep '[u]sage_server.py'
```

示例输出：

```text
LISTEN 0 5 0.0.0.0:8081 ... users:(("python3",pid=598339,fd=3))
<user> 598339 1 ... /usr/bin/python3 usage_server.py
```

开机自启写在 crontab 里，并用 `pgrep` 防止重复启动：

```cron
@reboot /bin/sh -c 'pgrep -f usage_server.py >/dev/null || nohup /usr/bin/python3 <部署目录>/usage_server.py >> <部署目录>/usage-server.log 2>&1'
```

---

## 4. 每天怎么更新

每日生成任务的 crontab：

```cron
5 8 * * * /usr/bin/python3 <部署目录>/daily_usage_report.py >> <部署目录>/cron.log 2>&1
```

北京时间 08:05 对应 UTC 00:05，所以脚本默认生成**前一天 UTC 自然日**的报告。

`daily_usage_report.py` 每次执行：

1. 计算目标日期（可用命令行参数覆盖，例如 `python3 daily_usage_report.py 2026-11-25`）；
2. 用 `docker logs --since ... --until ... sglang-coder390` 拉取该 UTC 日的日志；
3. 解析 access log，统计成功/失败请求数、来源 IP；
4. 解析 `Prefill batch` 的 `new-token + cached-token`，估算输入 token；
5. 解析 `Decode batch` 的 `gen throughput × 采样间隔`，估算输出 token，并粗略归因到 IP；
6. 抓取 `http://127.0.0.1:8000/metrics`，追加快照并计算机器级增量；
7. 写出：
   - `usage-report-YYYY-MM-DD.md`
   - `usage-summary-YYYY-MM-DD.json`

HTTP 服务不缓存文件。每次请求都会重新扫描目录，所以新报告生成后会自动出现在接口里，不需要重启 8081 服务。

---

## 5. 常用管理命令

### 查看定时任务

```bash
crontab -l
```

### 查看服务日志

```bash
tail -f <部署目录>/usage-server.log
```

### 查看每日生成日志

```bash
tail -f <部署目录>/cron.log
```

### 查看端口和进程

```bash
ss -lntp | grep ':8081'
# 或
lsof -i :8081
# 或
netstat -lntp | grep ':8081'
```

### 安全重启 8081 服务

按 PID 精确 kill，避免 `pkill -f` 误杀当前 shell：

```bash
PID=$(ss -lntp | grep ':8081' | grep -oP 'pid=\K[0-9]+')
[ -n "$PID" ] && kill "$PID"
cd <部署目录>
nohup /usr/bin/python3 usage_server.py >> usage-server.log 2>&1 &
```

### 手动补生成某一天

```bash
cd <部署目录>
python3 daily_usage_report.py 2026-11-25
```

### 快速健康检查

```bash
curl http://127.0.0.1:8081/health
```

正常返回：

```json
{
  "status": "ok"
}
```

---

## 6. 外部怎么调用

### 6.1 怎么看端口号

服务端口写在 `usage_server.py` 顶部：

```bash
grep -n '^PORT' <部署目录>/usage_server.py
```

应该看到：

```python
PORT = 8081
```

查看当前是否真的在监听：

```bash
ss -lntp | grep ':8081'
```

看到类似下面这行就说明端口已监听：

```text
LISTEN 0 5 0.0.0.0:8081 ... users:(("python3",pid=598339,fd=3))
```

其中 `0.0.0.0` 表示监听所有网卡，不限制本机。

### 6.2 本机有哪些可访问 IP

```bash
hostname -I
```

当前常见输出：

```text
<局域网IP> 172.18.0.1 172.17.0.1 <Tailscale IP> ...
```

- `<局域网IP>`：局域网 IP，同一局域网内的 PC 可用；
- `<Tailscale IP>`：Tailscale IP，接入同一 Tailnet 的设备可用；
- `127.0.0.1`：仅本机。

所以外部访问地址：

```text
http://<局域网IP>:8081
http://<Tailscale IP>:8081
```

如果要从公网访问，需要另外做端口映射/安全组放行；当前只保证局域网和 Tailscale 可达，且没有鉴权。

### 6.3 可用接口

| 接口 | 返回 | 说明 |
|---|---|---|
| `GET /` | HTML | 首页，列出所有可用日期 |
| `GET /health` | JSON | 健康检查 |
| `GET /api/reports` | JSON | 可用日期列表 |
| `GET /api/usage/YYYY-MM-DD` | JSON | 指定日期的结构化统计 |
| `GET /report/YYYY-MM-DD.md` | Markdown | 指定日期的完整报告 |
| `GET /full-report` | Markdown | 早期完整历史汇报 |

### 6.4 用 curl 调用

健康检查：

```bash
curl http://<局域网IP>:8081/health
```

列出可用日期：

```bash
curl http://<局域网IP>:8081/api/reports
```

取某天的 JSON：

```bash
curl http://<局域网IP>:8081/api/usage/2026-11-25
```

配合 `jq` 提取关键字段：

```bash
curl -s http://<局域网IP>:8081/api/usage/2026-11-25 | jq '{date, requests_200, unique_ips, estimated_total_tokens}'
```

下载某天 Markdown 报告：

```bash
curl -O http://<局域网IP>:8081/report/2026-11-25.md
```

Tailscale 环境把 IP 换成：

```bash
curl http://<Tailscale IP>:8081/api/reports
```

### 6.5 用 Python 调用

标准库 `urllib`（无需额外安装）：

```python
import json
import urllib.request

BASE = "http://<局域网IP>:8081"

with urllib.request.urlopen(f"{BASE}/api/reports", timeout=5) as resp:
    dates = json.load(resp)["dates"]

print("可用日期:", dates)

day = dates[0]
with urllib.request.urlopen(f"{BASE}/api/usage/{day}", timeout=5) as resp:
    data = json.load(resp)

print("日期:", data["date"])
print("请求数:", data["requests_200"])
print("独立 IP:", data["unique_ips"])
print("估算总 token:", data["estimated_total_tokens"])
for row in data["per_ip"]:
    print(row["ip"], row["total_tokens"])
```

使用 `requests` 库：

```python
import requests

BASE = "http://<局域网IP>:8081"

r = requests.get(f"{BASE}/api/usage/2026-11-25", timeout=5)
r.raise_for_status()
data = r.json()

print(data["estimated_total_tokens"])
```

下载 Markdown：

```python
import urllib.request

url = "http://<局域网IP>:8081/report/2026-11-25.md"
urllib.request.urlretrieve(url, "usage-report-2026-11-25.md")
```

### 6.6 浏览器直接看

打开：

```text
http://<局域网IP>:8081/
```

页面里会列出所有日期，点击 `JSON` 或 `Markdown` 即可查看对应报告。

---

## 7. 口径与安全说明

- “用户数”按来源 IP 统计，不是实名用户；NAT 或一人多 IP 会有偏差。
- 输入 token 按 `new-token + cached-token` 估算，口径略高于 SGLang 计数器；输出 token 与实际计数器误差约 0.1%。
- token 归因到“其后最近一次请求完成的 IP”，并发高时可能串号。
- HTTP 服务是**只读**的，没有鉴权。如果不想暴露到局域网，可以把 `usage_server.py` 里的 `HOST` 改成 `127.0.0.1` 后重启服务。
- 如果外部 PC 访问不了，优先检查：是否在同一局域网/Tailscale、`ping <局域网IP>`、`curl -v http://<局域网IP>:8081/health`、宿主机防火墙是否放行 8081。查看/修改防火墙通常需要 root 权限。
