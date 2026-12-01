# SAG2 内网知识库部署方案（DGX Spark / GB10）

> 目标：把芯片文档 / 代码 / 手册做成给用户用的内网知识库，检索与问答**全部不出内网**。
> 环境：DGX Spark（GB10，128GB 统一内存，aarch64，sm_121），已有 Coder390（SGLang，8000 端口）。
> 调研日期：2026-11-19
> **部署方式（2026-11-19 更新）**：Jev 决策服务用 Docker 容器化；sag 服务用官方 npm CLI 裸装（官方无 Docker 镜像）。
> **重要认知（2026-11-19 更新）**：官方 SAG-Wiki 桌面端连的是**本机的 sag 服务**（文档/索引都在本机），不能把"知识库服务"整个搬到远程让桌面端连。但**模型地址（决策模型 Jev、问答模型 answer）可以填任意远程地址**——这就是 §9 分布式方案的基础：文档留各人本机检索，两个模型都用 GX10 的。

> **两种架构，按文档位置选（2026-11-19 补充）**：
> - **方案一（文档集中在 GX10）**：sag + Jev 都在 GX10，用户走 HTTP API（24681）——即 §1~§8 的主体内容。
> - **方案二（文档分散在各人本机、搬不动）**：每人本机跑 sag 检索，决策模型指 GX10:30000、问答模型指 GX10:8000——见 **§9 分布式方案**。用户当前实际需求是方案二。

---

## 0. 先搞清楚 SAG2 是什么、要部署哪个

"SAG2" 有两层含义，很多人在这里走错方向：

| 名字 | 是什么 | 适合谁 |
|---|---|---|
| **SAG2** | 一种检索**方法**（论文 arXiv:2610.22588）：BM25 倒排 + Jev 决策模型做多跳扩展，建库不调 LLM、不用 embedding、不用 GPU | — |
| **SAG-Benchmark/sag2** | 论文的**复现代码**，跑数据集出 Recall 指标，输出 evidence 段落 | 做研究、评测检索效果 |
| **SAG-Wiki** | SAG2 的**落地应用**：Rust 核心 + CLI（`sag`）+ 桌面端 + HTTP API + MCP | **给用户用的知识库 ← 本次选它** |

你要的是第三行。已确认走 **SAG-Wiki + 本地 Jev 兼容服务** 这条路。

### 0.1 官方 SAG Wiki 的架构：为什么"云端 Jev"不读你本地文件（重要澄清）

常见误解："界面里配了 `https://api.zleap.com/v1`，是不是 Zleap 云服务器直接读我硬盘上的文件？"——**不是**。官方文档原文："Original files stay on your machine; in-depth retrieval and Q&A send the required questions, document passages, or context to the services you configure." 拆开看：

1. **SAG 检索在本地跑**：SAG Wiki 的本地进程读你本机文件夹、建本地 SQLite 索引（`sag add`），原始文件一直留在本机，不上传。
2. **只把命中的片段传给 Jev**：检索时先在本地定位出相关段落，再把**这一小段文本**（连同问题）POST 给 Jev 接口做相关性判断——**不是上传整个文件**。
3. **Jev 只打分**：Jev（云端 `Zev-1` 或你自建的 LLM2Jev）只输出 `noul` 相关性置信度，没有能力也没有权限访问你的硬盘。

**所以官方和你自建的架构是同构的，唯一区别是 Jev 放在哪**：

| | SAG 检索（读文件/建索引/找片段） | Jev 相关性打分 |
|---|---|---|
| Zleap 官方 | 本地桌面程序 | 云端 `api.zleap.com/v1`（Zev-1） |
| 你自建 | GX10 上的 sag | GX10 本地 LLM2Jev `:30000` |

**"云端读本地文件"为什么是错觉**：SAG 引擎内嵌在桌面 App 里，界面无缝整合，用户看不到"本地检索"这一步；再加上界面里明晃晃写着云端 URL，就误以为云端在扫盘。

对你素材里那段描述的**三点校准**：

1. 建索引用的是 **`sag add`**（CLI）或界面里 Folder 的 `+`，不是 `sag build`——官方命令列表里没有 `sag build`。
2. 本地进程名不必纠结 `zleap-sag`；实现上是 sag CLI / 桌面端共享的 Rust 核心（`sag service serve`），CLI 和桌面端用同一套索引与配置。
3. **"要不要写个 Python 脚本让笔记本跑 SAG 调 GX10 的 Jev"——不需要**。sag CLI 原生就能把 Jev 指向任意地址：`sag config --url http://<GX10 IP>:30000/v1 --model jev-local --auth none`；桌面端则是 Settings → Models → Custom 填 base URL。填完 sag 检索时就会自动把片段 POST 到 GX10 的 Jev，这就是官方支持的"Custom Jev endpoint"，不用自己拼 HTTP。
   - ⚠️ 但这条路要求 **Jev 从笔记本可达**——你当前把 Jev 绑在 `127.0.0.1`，笔记本连不上。只有"文档放在各人笔记本、不愿集中"时才需要这么改（且要开放 Jev 到内网，牺牲安全性）。**你的文档本来就在 GX10 上集中管理，保持现在的"SAG + Jev 都在 GX10"更合理，不要照搬官方的分离架构。**

---

## 0.5 与原方案 4.1 / 4.2 的关系（重要澄清）

原规划里有两个目标，SAG2 只跟第二个有关：

| 原方案条目 | 目标 | 现状 | 用什么 |
|---|---|---|---|
| **4.1 代码开发助手** | IDE 行内补全 + 侧边栏对话 | **装完 Coder390 基本已完成**，只差 IDE 侧配置 | Continue 插件，apiBase 指向 Coder390 |
| **4.2 方案文档知识库（RAG）** | 历史技术方案 / API 文档 / 架构说明书问答 | 还没做 | **SAG2（本方案）替代原来的 Dify/MaxKB + 向量库** |

**两个关键点：**

1. **4.1 不用再部署服务端**——Coder390 已经是 OpenAI 兼容服务，Continue 只是个客户端插件。每人在 IDE 装 Continue，把 `apiBase` 指到 Coder390 即可（配置见下）。原方案说的"网关地址"就是 `http://<服务器IP>:8000/v1`。

2. **SAG2 是 4.2 的升级替代，不是新增的第三个目标**。原 4.2 走的是传统 RAG（Dify/MaxKB + 向量库 + embedding），重且要 GPU 建库、维护麻烦；SAG2 不用向量库和 embedding、建库秒级、多跳检索更强。**而且 4.2 的问答模型复用的还是同一个 Coder390**——所以整套方案只有一个大模型（Coder390）＋一个小决策模型（Jev）。

### 4.1 的 Continue 配置（给用户，放文档里让他们照抄）

Continue 的用户级配置 `~/.continue/config.json`（VS Code / JetBrains 通用）：

```json
{
  "models": [
    {
      "title": "Coder390-local",
      "provider": "openai",
      "model": "Qwen3.8-27B-NVFP4-Coder390",
      "apiBase": "http://<服务器IP>:8000/v1",
      "apiKey": "<按服务端实际鉴权填；无鉴权填任意字符串>"
    }
  ],
  "tabAutocompleteModel": {
    "title": "Coder390-complete",
    "provider": "openai",
    "model": "Qwen3.8-27B-NVFP4-Coder390",
    "apiBase": "http://<服务器IP>:8000/v1",
    "apiKey": "<同上>"
  }
}
```

- `models` 管侧边栏对话，`tabAutocompleteModel` 管行内补全，正好对应原方案说的两项。
- ⚠️ Coder390 的 reasoning 模型特性：Continue 里如果补全速度慢，可在请求里关 thinking；对话场景建议开（见经验总结 §8.4）。
- 继续用你现有端口和模型名，不用改服务端。

---

## 1. 整体架构

```
文档文件夹（芯片手册/代码/寄存器手册）
   │  sag add → 本地 SQLite FTS5 索引（BM25），建库不调模型、无需 GPU
   ▼
sag service（Rust 核心，常驻）
   │  查询时：BM25 初筛 → Jev 决策模型逐跳扩展 → 证据段落
   ├──▶ Jev 决策服务（本地 LLM2Jev，:30000，/v1/systemone）── 数据不出内网
   └──▶ 问答模型（你已有的 Coder390，SGLang :8000，OpenAI 兼容）── 生成带引用的答案
   ▼
用户访问：sag CLI / HTTP API / MCP 接入 agent
```

**关键分工**：检索阶段只用到 Jev（本地决策模型），LLM（Coder390）只在"生成答案"时调用。两者都可以指向本机。

---

## 2. 端口规划（重要，避免冲突）

| 服务 | 端口 | 部署方式 | 说明 |
|---|---:|---|---|
| Coder390（已有 SGLang） | 8000 | 已有容器 | 问答模型，保持不变 |
| LLM2Jev 决策服务 | 30000 | **Docker 容器（新增）** | Jev 兼容 `/v1/systemone`，绑 `127.0.0.1` 不对外 |
| sag service | 本地 socket | npm CLI 裸装 | Rust 核心，CLI 自动拉起 |
| sag HTTP API | 24681 | sag CLI 开启 | 用户访问入口，默认 `0.0.0.0` + Bearer key |

> 四个服务都在同一台机器上。128GB 统一内存要同时装 Coder390（约 43G + KV cache）和 Jev 模型（选型见 §3，建议 ≤4B）。内存够，但别选太大的 Jev 模型。
>
> **注意**：sag HTTP API 默认监听 `0.0.0.0`（局域网可达），第一版只有 HTTP、无内置 TLS。如果芯片文档敏感，用防火墙把 24681 限制在内网段，或只让受控机器访问。

### 2.1 外部怎么引用：三个服务、三种入口（重要澄清）

"引用 Jev / sag" 不是一个动作——它对应三个不同的服务、三种调用方。外部机器能碰到谁、用什么协议，必须分清：

| 我想从外部拿到什么 | 该调哪个服务 | 地址 / 端口 | 协议 | 外部可达？ |
|---|---|---|---|---|
| 代码补全、侧栏问答 | **Coder390** | `<服务器IP>:8000` | OpenAI `/v1/chat/completions` | ✅ 局域网可达 |
| 知识库检索（证据段落） | **sag HTTP API** | `<服务器IP>:24681` | `/v1/search` + Bearer key | ✅ 局域网可达（防火墙限内网） |
| 让 Jev 判定「段落是否相关」 | **LLM2Jev** | `127.0.0.1:30000` | `/v1/systemone`（state/questions/noul） | ❌ **仅服务器本机，外部连不上** |

三个要点：

1. **外部永远不直接调 Jev**。Jev 是 sag 的"内部裁判"——绑在 `127.0.0.1`、说的是 `/v1/systemone` 私有协议（不是 chat API）、只输出打分。它不接受自然语言提问，也不是给 IDE / 用户用的。外部要问知识库，调的是 sag API（24681），由服务器本机的 sag 去调 Jev。
2. **"引用 jev 模型"这个说法本身不成立**——它不是通用 LLM，是专用打分器。你刚才的 curl 里 `noul` 接近 1、`output_tokens: 0`,正是打分器的特征。
3. **要"提问→带引用的自然语言答案"**，外部客户端要串两步：先调 sag API 拿证据段落 → 再把证据塞进 prompt 调 Coder390 生成。官方 HTTP API 的 `/v1/search` 只给证据，不给生成好的答案。

> 判断某个入口能不能给外部用，看两点：**① 协议是不是 OpenAI 兼容**（IDE/普通程序只会说这个）；**② 绑的是 127.0.0.1 还是 0.0.0.0**。Jev 两条都不满足，所以它天然只能内部用。

#### 实测验证：用局域网 IP 配 Jev 为什么"模型连接失败"

这是一次很有价值的实测，把上面的理论坐实了（同一台机器上）：

```bash
# ✗ 失败：用本机局域网 IP
sag config --url http://<服务器IP>:30000/v1 --model jev-local --auth none
sag "what does the txt say" . -m 5     # → "模型连接失败"

# ✓ 成功：用回环地址
sag config --url http://127.0.0.1:30000/v1 --model jev-local --auth none
sag "what does the txt say" . -m 5     # → 正常返回证据段落
```

**原因**：Jev 服务是用 `--host 127.0.0.1` 启动的，只监听回环网卡。`127.0.0.1` 能连上；`<服务器IP>` 虽然是**同一台机器**的局域网地址，但 Jev 没有监听那块网卡，所以连接被拒。注意这里 sag 和 Jev 都在 GX10 上——**连本机自己的局域网 IP 都不行**，何况外部机器。

**这说明两件事**：
1. **安全配置生效了**：Jev 确实没有对外暴露，符合"文档片段不出本机"的设计目标。这不是故障，是预期行为。
2. **§0.1 提到的"笔记本跑 SAG 调 GX10 Jev"这条路，现在被实测否掉了**：笔记本用 `<服务器IP>:30000` 必然连不上。要走那条路必须把 Jev 改成绑 `0.0.0.0`（牺牲安全）。既然你的文档本就集中在 GX10，保持 `sag config` 用 `127.0.0.1`、SAG+Jev 都在本机，是最优解。

> 补充排障：如果哪天把 Jev 改成绑 `0.0.0.0` 后仍连不上，再查两点——① 防火墙是否放行 30000；② 本机 `HTTP_PROXY` 是否把 `<内网网段>` 请求误发给代理（本环境踩过，诊断用 `curl --noproxy '*'`）。但当前"连接失败"与这两点无关，纯粹是绑定地址问题。

---

## 3. 选型：本地 Jev 兼容服务用哪个

Jev 官方是闭源云端服务。要让文档不出内网，得用实现了同款 `/v1/systemone` 协议的开源替代。候选：

| 项目 | 后端 | aarch64 适配 | 推荐度 |
|---|---|---|---|
| **LLM2Jev** | SGLang / Transformers / MLX | Python 包，跟随环境，aarch64 可跑 | ★★★ 首选——SGLang 后端与你现有栈一致，chat+decision 共用一个引擎 |
| WaterSheep | transformers | Python 包，可跑 | ★★ 最简单（`pip install` + 一条命令），但模型质量测试数据少 |
| SelfJev | .safetensors 权重 | 需确认 4B 模型 aarch64 加载 | ★★ 4B、共享前缀推理、效果尚可 |
| jev-nano | 编译好的静态二进制 | **仅 Linux x86_64，你的 GB10 是 aarch64 → 不适用** | ✗ |

**结论**：选 **LLM2Jev + SGLang 后端**，因为你已经熟悉 SGLang，且它能让决策服务和问答服务用同一套推理栈。若 LLM2Jev 在 GB10（sm_121）上装 SGLang 遇到问题，退路是 **WaterSheep**（纯 transformers，装起来最省事）。

**Jev 用多大模型**：决策任务只需 prefill 出概率，不需要生成，小模型就够。LLM2Jev 官方用 Qwen3-1.7B / Qwen3.5-4B 测过（JevBench 76.2%，P50 48ms）。建议 **Qwen3-1.7B 或 Qwen3-4B**，别用 27B——浪费内存且拖慢检索。

---

## 4. 部署步骤

### 步骤 1：安装 sag CLI（SAG-Wiki 的命令行/服务核心）

sag CLI 需要 Node.js 18+，npm 包自带 Linux ARM64 原生二进制（官方验证过 Ubuntu 24.04 / Debian 12，与你的环境一致），**不需要 Rust 工具链、不需编译、不需装桌面端**。可以装在**宿主机**，也可以装进**容器**——两种都行，下面分别给。

#### 装法一：宿主机直接装（简单，推荐先用这个跑通）

```bash
node --version            # 需 >= 18；不够就先装 Node（sudo apt install nodejs npm 或 nvm）
npm install -g @zleap-ai/sag
sag --version
sag                       # 首次运行引导配置决策模型，先 Ctrl+C 跳过，等步骤 3 配
```

#### 装法二：装进容器（跟 Jev 一起全容器化）

**可以**。但有三个前提要满足，缺一不可：

1. **容器里要有 Node 18+**——NGC sglang 镜像是 Python/CUDA 环境，**不带 Node**，要自己装
2. **文档目录要挂进容器**——否则 `sag add` 看不到你的芯片文档
3. **sag 的数据目录要持久化**——索引 SQLite、配置、API key 都存在用户数据目录，容器删了就没了，要挂出来

沿用方案 A 的 `jev-build` 容器（已挂 `/workspace`），在**建容器时**多挂一个文档目录，比如：

```bash
docker run -dit --name jev-build \
  --gpus all --ipc host --shm-size 16g --network host \
  -v /home/<user>/jev_workspace:/workspace \
  -v /data/docs:/docs:ro \
  --entrypoint bash nvcr.io/nvidia/sglang:26.10-py3
```

> 若容器已建好，可用 `docker cp` 把 Node 装进去，或干脆重建（反正 `/workspace` 里装好的 Jev 环境不丢，重装 sag 只要一条 npm 命令）。

进容器装 Node 18+ 和 sag（Ubuntu 22.04/24.04 用 NodeSource）：

```bash
docker exec -it jev-build bash
# 容器内：
apt-get update -qq
curl -fsSL https://deb.nodesource.com/setup_22.x | bash -    # 装 Node 22
apt-get install -y -qq nodejs
node --version             # 确认 >= 18

npm install -g @zleap-ai/sag
sag --version

# 关键：把 sag 数据目录指到 /workspace，索引和配置才能持久化
export SAG_DATA_DIR=/workspace/sag-data
mkdir -p "$SAG_DATA_DIR"
sag                        # 首次配置，Ctrl+C 跳过；注意后续每条 sag 命令都要带这个 export
```

> ⚠️ **`SAG_DATA_DIR` 必须设**：sag 的索引、配置、API key 默认存在用户 home 下，容器重建就丢。指到 `/workspace/sag-data` 才能挂在宿主机上持久化。每条 `sag` 命令都要先 `export SAG_DATA_DIR=...`（或写进 `/root/.bashrc`）。
>
> **路径对应关系**：容器里 `/docs` = 宿主机 `/data/docs`（文档，只读）；容器里 `/workspace` = 宿主机 `/home/<user>/jev_workspace`（Jev 环境 + sag 数据）。

**装进容器后，步骤 3–6 的所有 `sag` 命令都在容器内执行**（`docker exec jev-build bash` 进去做）。Jev 在 `127.0.0.1:30000`（host 网络下同容器可达），sag 直接连它，配置不变。

**怎么选**：
- 先跑通验证 → 宿主机装（步骤少，出问题好排查）
- 最终部署要"一个容器装全部" → 装进容器（本文主线）
- 两者可以共存：宿主机装一份调试，容器里装一份正式跑，各自独立数据目录

### 步骤 2：用 Docker 部署本地 Jev 决策服务（LLM2Jev）

**先说明**：LLM2Jev 官方**没有现成 Docker 镜像**（只有 uv/pip 安装），Dockerfile 要自己写。**但你不用重新拉基础镜像**——你本地已经有 `nvcr.io/nvidia/sglang:26.10-py3`（26.5GB，正在用），它自带 SGLang + PyTorch + CUDA 13.x，正是 LLM2Jev SGLang 后端所需的全部重依赖。LLM2Jev 本身的核心依赖只有 `fastapi / openai / uvicorn` 三个小包，所以在它上面装 LLM2Jev 极轻量，也不用编译任何东西。

> 为什么不用 vLLM 镜像：LLM2Jev 的 SGLang 后端要用 SGLang 的 Radix Cache 做共享前缀加速，vLLM 镜像里没这个。**vLLM 镜像留给 Coder390（如果它走 vLLM），别拿来装 Jev。**

#### 方案 A（推荐）：建容器后一切在容器内完成，直接起服务

不用 commit、不用另起容器。像登录一台机器：`docker run` 建一次容器，挂载工作目录，`exec` 进去 clone / 装依赖 / 下模型，然后**直接在这个容器里把服务起起来**。

**A.1 建容器**（把 `/workspace` 挂到宿主机目录，模型和源码都放这，重建容器不丢）：

```bash
docker run -dit --name jev-build \
  --gpus all --ipc host --shm-size 16g --network host \
  -v /home/<user>/jev_workspace:/workspace \
  --entrypoint bash nvcr.io/nvidia/sglang:26.10-py3
```

> 建议加 `--restart unless-stopped`（容器意外退出自动拉起）。如果容器已建好没加，可 `docker update --restart unless-stopped jev-build` 补上，不用重建。

**A.2 进容器，装环境 + 下模型**（所有路径都在 `/workspace` 下）：

```bash
docker exec -it jev-build bash
```

容器内执行：

```bash
export HF_ENDPOINT=https://hf-mirror.com
cd /workspace
git clone --depth 1 https://github.com/Yinsongxu/LLM2Jev.git LLM2Jev
cd /workspace/LLM2Jev && python3 -m pip install -e .     # 不带 [sglang]，镜像已有 sglang+torch
python3 -m pip install -U huggingface_hub
hf download Qwen/Qwen3-1.7B --local-dir /workspace/models/qwen3-1.7b-jev
exit
```

**A.3 直接在容器里起服务**（不用 commit）：

```bash
docker exec -d jev-build sh -c \
  'llm2jev-serve --backend sglang \
    --model-path /workspace/models/qwen3-1.7b-jev \
    --served-model-name jev-local \
    --host 127.0.0.1 --port 30000 \
    > /workspace/jev.log 2>&1'
docker exec jev-build tail -f /workspace/jev.log    # 看日志，等模型加载完
```

> ⚠️ **安全关键**：容器是 `--network host`，容器内绑 `0.0.0.0` 等于绑宿主机所有网卡，**局域网能访问到 Jev**（它会看到文档片段）。默认应写 `--host 127.0.0.1`，只绑回环。
>
> 日志重定向到 `/workspace/jev.log` 是因为 `docker exec -d` 起的进程输出**不进** `docker logs`（那个只收容器主进程的输出）。

**A.3.1 关停 Jev 并改成绑 `<服务器IP>` 重启**（仅当需要笔记本等外部机器直连 Jev 时）

服务是 `docker exec -d` 起的**容器内后台进程**，不在容器主进程里——所以关停要杀进程，不是重启容器：

```bash
# 1) 关停：在容器内杀掉 llm2jev-serve 进程
docker exec jev-build pkill -f llm2jev-serve
docker exec jev-build sh -c 'sleep 2; pgrep -af llm2jev || echo "已停止"'

# 2) 用 <服务器IP> 重新起（只改 --host，其余不变）
docker exec -d jev-build sh -c \
  'llm2jev-serve --backend sglang \
    --model-path /workspace/models/qwen3-1.7b-jev \
    --served-model-name jev-local \
    --host <服务器IP> --port 30000 \
    > /workspace/jev.log 2>&1'
docker exec jev-build tail -f /workspace/jev.log    # 等模型加载完

# 3) 验证（宿主机上，用 --noproxy 避开代理坑）
curl -s --noproxy '*' http://<服务器IP>:30000/v1/systemone \
  -H 'Content-Type: application/json' \
  -d '{"model":"jev-local","state":"hello","questions":{"r":{"type":"noul","instructions":"是你?"}}}' \
  | python3 -m json.tool

# 4) 客户端 sag 配置同步改成服务器 IP（笔记本上执行）
sag config --url http://<服务器IP>:30000/v1 --model jev-local --auth none
```

> 用具体 IP（`<服务器IP>`）比 `0.0.0.0` 稍好——只监听那块网卡，不是所有网卡；但二者都让 Jev **局域网可达**，芯片文档片段会发到内网。这是安全取舍，只在确实需要外部直连 Jev 时才切。
>
> 两个提醒：① 服务器 IP 若变更，绑定具体 IP 的 Jev 会起不来，需改 `--host` 重起（用 `0.0.0.0` 则不受 IP 变化影响）；② 改回只本机用的话，把第 2 步 `--host` 换回 `127.0.0.1`、客户端 `sag config` 也换回 `127.0.0.1` 即可。

**A.3.2 从 Windows/笔记本连 `<服务器IP>:30000` 超时（curl 28）怎么排查**

切到局域网 IP 后，从另一台机器连不上，按顺序查这三条（最常见是第①条）：

```bash
# ① 先排除代理——Windows 上 curl 不认 no_proxy 里的 <内网网段> 通配符，
#    会把内网请求误发给本地代理（如 127.0.0.1:7897），代理连不到内网 → 超时
curl --noproxy '*' http://<服务器IP>:30000/v1/systemone \
  -H 'Content-Type: application/json' \
  -d '{"model":"jev-local","state":"hello","questions":{"r":{"type":"noul","instructions":"是你?"}}}'
# 加了 --noproxy '*' 就通 → 确认是代理问题。
# 长期解决：把 no_proxy 的通配符 <内网网段> 改成明确列出 <服务器IP>，或客户端代码用 requests（它认通配符）
```

如果第①步加了 `--noproxy` 仍不通，在 **GX10 服务器**上继续查：

```bash
# ② 确认 Jev 真的绑到了 97（只看到 127.0.0.1:30000 说明没切换成功，重做 A.3.1）
ss -ltnp | grep 30000
# 期望看到 <服务器IP>:30000 或 0.0.0.0:30000

# ③ 防火墙放行（--network host 不会自动开端口）
sudo ufw status                          # Ubuntu：看状态
sudo ufw allow from <内网网段> to any port 30000 proto tcp
# 或 firewalld：
sudo firewall-cmd --add-port=30000/tcp --permanent && sudo firewall-cmd --reload
```

> 诊断技巧：`(28) 超时` 而非 `connection refused`，更像**代理吞了请求**或**防火墙丢包**——两种都不会立刻回绝。`connection refused` 才通常是"端口没监听/没绑那个地址"。所以先在 Windows 侧加 `--noproxy '*'`，能连通问题就出在代理，不用动服务器。

**实测记录（2026-11-19）：这次是防火墙，不是代理**。三条证据串起来定位：

```text
① Windows: curl http://<服务器IP>:8000/v1/models           → 成功（网络通、代理没拦）
② Windows: curl --noproxy '*' http://<服务器IP>:30000/...   → 仍 (28) 超时（代理已排除）
③ GX10:    ss -ltnp | grep 30000                             → <服务器IP>:30000 LISTEN（绑定正确）
```

① 说明 Windows 到 GX10 网络正常、8000 端口可达、代理也没拦内网；② 加了 `--noproxy` 仍超时，排除代理；③ 确认 Jev 确实绑在服务器 IP 且在监听。**三者合起来只剩一个解释：防火墙把 30000 的入站包 DROP 了**（DROP 会超时，REJECT 才是 connection refused）。执行上面第③步的 `ufw allow` / `firewall-cmd` 放行后即通。

> 如果这个 Jev 只是给服务器本机的 sag 用（方案 A 的默认形态），**根本不需要打通 30000 对外**——保持 `--host 127.0.0.1`、sag config 用回环地址即可，省掉防火墙这步。只有确实要外部机器直连 Jev 时才需要放行。

**A.4 验证**（宿主机上）：

```bash
curl -s http://127.0.0.1:30000/v1/systemone \
  -H 'Content-Type: application/json' \
  -d '{"model":"jev-local","state":"芯片手册第5章描述SBW时序。",
       "questions":{"r":{"type":"noul","instructions":"这段讲SBW吗?"}}}' | python3 -m json.tool
```

**什么时候才需要 commit**：要换机器重建、要发给用户、要把环境固化成镜像时。一次性部署不用。若确实要 commit，用 `docker commit jev-build jev-local:latest`，注意 commit **不保存** volume 挂载和运行时配置，新容器要重新 `-v` 和设端口。

> 优点：最直观，边装边看报错，不用 Dockerfile。缺点：环境没固化，换机器要重来一遍（但源码/模型在 `/workspace`，重装就是一条 `pip install -e .`，很快）。

#### 关于 sudo 与容器映射（常见疑问）

**sudo**：用户已在 `docker` 用户组，`docker xxx` 直接能跑，**不用 sudo**（`systemctl` 除外，那个要 root）。验证：`docker ps` 不报错就说明没问题。注意如果是刚加进组，要重新登录一次才生效。

**方案 A 网络：host 模式，没有端口映射这一层**

方案 A 的容器用的是 `--network host`——容器**直接用宿主机网络栈**，容器内监听的端口就是宿主机端口，不需要 `-p` 映射。所以数据流是：

```
sag service（宿主机本机）→ 127.0.0.1:30000 → 直接就是容器内 llm2jev-serve 监听的 30000
```

这里没有 Docker 转发环节。安全靠的是服务启动参数 `--host 127.0.0.1`：

- `--host 127.0.0.1` ＝只绑宿主机回环，只有本机的 sag 能连，局域网机器连不上（**方案 A 必须这么写**）
- `--host 0.0.0.0` ＝绑宿主机所有网卡，局域网可访问——Jev 会看到文档片段，**不能这么干**

> 方案 B/C 若改成 bridge 网络另起容器，才需要 `-p 127.0.0.1:30000:30000`（格式＝`宿主机IP:宿主机端口:容器端口`，只绑回环）。方案 A 用 host 网络，不用管这个。

**其他几个 run 参数不是网络映射，但顺带说明**：

- `--gpus all`：把宿主机 GPU 暴露给容器（Jev 要加载模型）
- `--ipc host`：容器用宿主机 IPC，SGLang 共享内存需要
- `--shm-size 16g`：`/dev/shm` 加大，避免多进程通信爆内存
- `-v /home/<user>/jev_workspace:/workspace`：**目录映射**，`宿主机路径:容器内路径`。容器里的 `/workspace/...` 就是宿主机的 `/home/<user>/jev_workspace/...`，源码、模型、日志都放这，容器删了重建也不丢。要只读可加 `:ro`，但这里要写入（clone/下载/日志），所以不加。

#### 方案 B（推荐用于长期维护）：Dockerfile 构建，可复现

如果要把部署写进文档发给用户、或以后要重建，用 Dockerfile 更好——一条命令、可版本化。用 stdin 传 Dockerfile，宿主机连文件都不用建：

```bash
docker build -t jev-local:latest - <<'EOF'
FROM nvcr.io/nvidia/sglang:26.10-py3

# clone LLM2Jev 源码并装核心三个小包（不带 [sglang]，镜像已有 sglang+torch）
RUN (command -v git >/dev/null || (apt-get update -qq && apt-get install -y -qq git)) \
 && git clone --depth 1 https://github.com/Yinsongxu/LLM2Jev.git /opt/llm2jev \
 && python3 -m pip install --no-cache-dir -e /opt/llm2jev

# 容器内下载 Jev 小模型，直接打进镜像（约 3-4G）
ENV HF_ENDPOINT=https://hf-mirror.com
RUN python3 -m pip install --no-cache-dir -U huggingface_hub \
 && hf download Qwen/Qwen3-1.7B --local-dir /models/qwen3-1.7b-jev

EXPOSE 30000
ENTRYPOINT ["llm2jev-serve"]
CMD ["--backend","sglang","--model-path","/models/qwen3-1.7b-jev", \
     "--served-model-name","jev-local","--host","0.0.0.0","--port","30000"]
EOF
```

构建完直接起容器（模型已在镜像内，**不用挂** `-v /data/models`）：

```bash
docker rm -f jev-local 2>/dev/null
docker run -d --name jev-local \
  --gpus all --ipc host --shm-size 16g \
  -p 127.0.0.1:30000:30000 --restart unless-stopped \
  jev-local:latest
docker logs -f jev-local       # 等模型加载完
```

- 优点：宿主机干净，全部工序在一个 Dockerfile 里，可复现、可版本化
- 缺点：模型打进镜像，镜像约 +3-4G；换模型要重新 build
- **前提**：构建时容器要能访问 GitHub 和 hf-mirror。若服务器完全不通外网，用下面的方案 C（在能上网的机器下好模型再挂载）

#### 方案 C（备选）：模型下载到宿主机再挂载

适合服务器不通外网、或想频繁换模型不重 build 的场景。就是下面 2.1–2.6 的传统步骤。

**2.1 准备模型**（容器外下载一次，挂载进容器，避免每次重建都下）：

```bash
export HF_ENDPOINT=https://hf-mirror.com
hf download Qwen/Qwen3-1.7B --local-dir /data/models/qwen3-1.7b-jev
```

**2.2 准备 LLM2Jev 源码**（宿主机上 clone 一次）：

```bash
git clone https://github.com/Yinsongxu/LLM2Jev.git /opt/jev-docker/LLM2Jev
```

**2.3 写 Dockerfile**（放 `/opt/jev-docker/Dockerfile`，就在 LLM2Jev 源码旁边）：

```dockerfile
FROM nvcr.io/nvidia/sglang:26.10-py3

WORKDIR /opt/llm2jev
COPY LLM2Jev/ /opt/llm2jev/

# 只装核心三个小包；SGLang/PyTorch/CUDA 镜像里已有，不要带 [sglang] extra（会重复拉）
RUN python3 -m pip install --no-cache-dir -e .

ENV HF_HUB_OFFLINE=1
EXPOSE 30000
ENTRYPOINT ["llm2jev-serve"]
CMD ["--backend","sglang","--model-path","/models/qwen3-1.7b-jev", \
     "--served-model-name","jev-local","--host","0.0.0.0","--port","30000"]
```

> 关键点：`pip install -e .` **不带** `[sglang]`——因为镜像里已经有 sglang 和 torch，带了反而可能触发重装/版本冲突。核心依赖只有 fastapi、openai、uvicorn 三个纯 Python 包，几秒钟装完。`--host 0.0.0.0` 是容器内监听，配合下面 run 的端口映射只暴露给宿主机本机。

**2.4 构建镜像**（用你已有的 sglang 镜像作基础，不重新拉大镜像）：

```bash
cd /opt/jev-docker
docker build -t jev-local:latest .
```

**2.5 起容器**（端口只映射给宿主机本机 `127.0.0.1`，不暴露到局域网——Jev 会看到文档片段，不能让人随便访问）：

```bash
docker rm -f jev-local 2>/dev/null
docker run -d --name jev-local \
  --gpus all --ipc host --shm-size 16g \
  -p 127.0.0.1:30000:30000 \
  --restart unless-stopped \
  -v /data/models:/models:ro \
  jev-local:latest

docker logs -f jev-local       # 等模型加载完、端口就绪
```

> 注意这里**没有** `--network host`，而是 `-p 127.0.0.1:30000:30000`：容器里的 30000 只绑到宿主机回环地址，局域网机器连不上（好）。这与你现有 Coder390 容器用 `--network host` 不同——那个要对局域网提供 8000，Jev 不需要。

> **一个提醒**：你现在的 sglang 镜像显示 `In Use`，说明已有容器在用它（Coder390）。新容器起 Jev 时会再占一份 GPU/显存。Jev 用 1.7B 模型（约 3-4G）没问题，但要确认 Coder390 没把显存吃满——`nvidia-smi` 看一眼。

**2.6 验证 Jev 服务**（`state` + `questions` + noul 是 Jev 协议格式）：

```bash
curl -s http://127.0.0.1:30000/v1/systemone \
  -H 'Content-Type: application/json' \
  -d '{"model":"jev-local","state":"芯片手册第5章描述了SBW时序。",
       "questions":{"is_relevant":{"type":"noul","instructions":"这段内容是否关于SBW?"}}}' \
  | python3 -m json.tool
```

返回带概率的 `answers.is_relevant.noul`（0~1）即成功。

> **退路**：若 SGLang 后端在容器里起不来，把 Dockerfile 的 `COPY` 源换成 WaterSheep（`pip install git+https://github.com/SamratDuttaOfficial/WaterSheep`，`watersheep --serve` 默认 8766），它兼容同样的 `/v1/systemone` 协议，SAG-Wiki 侧只需把端口改成 8766。

### 步骤 3：配置 sag 指向本地 Jev

```bash
# --auth none 表示不鉴权，省略 Authorization 头（本地服务适用）
sag config --url http://127.0.0.1:30000/v1 --model jev-local --auth none
sag config                 # 确认配置（密钥会脱敏显示）
sag status                 # 看服务状态和 JEV 配置
```

> 注意：SAG-Wiki 要求决策服务实现 Jev 的 `state` / `questions` / `answers.*.noul` 协议。LLM2Jev 的 `/v1/systemone` 正是这个协议，所以能对接。**普通的 OpenAI chat/completions 端点（比如直接指 Coder390）不行**——它不懂 Jev 协议，这是最容易踩的坑。

### 步骤 4：建索引

```bash
cd /path/to/芯片文档目录
sag add                    # 把当前目录加入知识库并建索引
sag check                  # 确认索引就绪、文件数、覆盖状态
sag list                   # 列出所有知识库目录
```

#### 容器已建好、没挂文档目录怎么办

**Docker 不支持给已存在的容器追加 `-v` 挂载**——但不用重建。你的容器已经挂了 `/workspace`，直接把文档放进这个已挂载目录即可：

```bash
# 宿主机：把文档拷进已挂载的目录
cp -r /你的文档路径 /home/<user>/jev_workspace/docs

# 容器内立刻可见（/workspace = 宿主机 /home/<user>/jev_workspace）
docker exec -it jev-build bash
export SAG_DATA_DIR=/workspace/sag-data
sag add /workspace/docs       # 直接给绝对路径，不用 cd
sag check /workspace/docs
```

关于"文档放哪"的几种情况：

| 情况 | 做法 |
|---|---|
| 容器已挂 `/workspace` | **直接把文档拷进去**（如上），最省事，不用重建 |
| 文档本来就在宿主机别处、不想拷贝 | 只能**重建容器**加 `-v /原路径:/docs:ro`；但 `/workspace` 里的 Jev 环境和 sag 数据不丢，重建后 `pip install -e .` / `npm install -g` 重装很快 |
| 临时用一下 | `docker cp 本地文档 jev-build:/workspace/docs` 拷进容器，效果同上，但宿主机不留副本 |

> 要点：**只放已挂载的目录里**（`/workspace` 下）。放进容器的其他路径（如 `/docs`、`/tmp`）在容器删除后会丢失。`sag add` 接受绝对路径，不必 `cd` 过去。
>
> 路径对照：容器 `/workspace/docs` ＝ 宿主机 `/home/<user>/jev_workspace/docs`；索引数据在 `/workspace/sag-data`（也持久化）。

索引是本地 SQLite 文件（FTS5），文档留在原处不动；文件改动会自动增量更新。100 万字符约 200ms（不含 PDF/OCR 转换）。大量 PDF 时可用 `sag add --timeout 3600` 放宽等待。

#### 文档只存一份：谁需要拷文件（常见疑问）

**Question：所有文件都必须传到这个目录下吗？用户用服务也要拷一份吗？** 两个都是否定——关键在于区分「建库」和「查询」两个阶段：

| 角色 | 要不要拷文档到服务器 | 说明 |
|---|---|---|
| **你（管理员，建库一次）** | ✅ 要，但只此一份 | 把文档拷进服务器的 `/workspace/docs`，跑一次 `sag add` 建索引。文档留在这，之后增量更新 |
| **用户（查询，日常）** | ❌ 完全不用 | 用户机器上一个文件都不放，只发查询文本到 HTTP API（24681），检索在服务器执行 |
| **用户想加新文档** | 由管理员统一拷入 | 不要每人往服务器拷；走"管理员集中维护文档目录"的流程 |

三个要点：

1. **文档不是"每人一份"，是"服务器一份"**。这是集中式知识库的核心价值——文档和索引都只在服务器，用户零拷贝，数据不扩散。
2. **用户连 Jev 都碰不到**：他们只到 24681 的 HTTP API，Jev（30000）和文档目录都在服务器本机，用户接触不到。
3. **例外——"每人本机 CLI"模式**（步骤 6 路径 B）：那种模式下每个人在自己电脑建索引，才需要各自拷文档。但那不是共享知识库、无法集中更新，**给用户用请走 HTTP API（路径 A）**，就不需要任何人拷文件。

> 注意区分两件事：**"文档数据源"**（拷进 `/workspace/docs` 的原始文件，供 `sag add` 读取）和 **"索引库"**（sag 生成的 SQLite，在 `/workspace/sag-data`）。前者你维护、后者 sag 自动维护；用户两者都不碰。

### 步骤 5：验证检索

```bash
# 语义检索（会调用 Jev，走本地 30000）
sag "SBW 进入时序的时钟要求是什么？" . -m 5

# 纯本地正则/固定串（不调任何模型，可用来确认索引本身没问题）
sag -F -c 'SBWTCK' . --json
sag -E -c '^(ERROR|WARN) [0-9]+' ./logs
```

带 `-m 5` 返回**最多** 5 个段落（不是凑够 5 个；只有 1 段命中就只回 1 段）。看到带引用的段落即检索通了。

**返回格式怎么看**（以 `sag "what does the txt say" . -m 5` 返回为例）：

```text
[1/1]                    ← 第1条/共1条命中
filepath: ./test.txt     ← 证据来源文件（./ = 你搜索时给的目录）
lines: 1-2               ← 命中的行范围，供答案标注引用位置
content:
hello world              ← 原文段落 = "证据"
```

关键：**这个输出里没有 "answer" 字段，因为它就是证据段落，不是生成的答案**——这正是 sag 的设计（见步骤 6）。要变成"这段 txt 写的是 hello world"这样的自然语言回答，得把 `content` 交给 Coder390 生成。

**怎么确认 Jev 真被调用了**（默认 `sag "..."` 是 deep 模式，会走本地 Jev:30000，但它的打分不在输出里）：

```bash
# 方法1：看 Jev 容器的日志，检索时有新请求进来
docker exec jev-build tail -f /workspace/jev.log

# 方法2：对比 deep（走 Jev）与 fast（纯 BM25，不调模型）的结果
sag -c 'SBWTCK' .            # deep，会调 Jev
sag -F -c 'SBWTCK' .         # fixed string 纯本地，不调任何模型
# 若两者都能命中同一段，说明索引没问题；deep 能多召回语义相关的段落，说明 Jev 在起作用
```

> 提示：你日志里 `output_tokens: 0` 的 curl 测试是**直接调 Jev 验证协议**；而 `sag "..."` 是**走完整检索链**（sag 内部去调 Jev）。两者都能通，就说明从 CLI 到 Jev 的整条链路是完整的。

### 步骤 6：开启 HTTP API + 给用户用

⚠️ **先纠正一个关键认知**：官方 SAG-Wiki **桌面端只能连本机的 sag 服务，没有"远程服务 base URL"配置项**。所以用户**不能用桌面 GUI 连你服务器上的知识库**。给用户用只有两条现实路径：

**路径 A：HTTP API（推荐——用户不用装任何 SAG 软件）**

在**服务器**上开启 API 并建 key：

```bash
sag api key create --name "team"          # 建 key，完整 key 只显示一次，记下来
sag api start                             # 默认 0.0.0.0:24681，本机+局域网可达
sag api status                            # 确认运行
sag api autostart enable                  # 开机自启（可选）
```

用户在自己机器上用 curl / 任意程序调用（走局域网，到服务器 24681）：

```bash
export SAG_API_URL='http://<服务器IP>:24681'
export SAG_API_KEY='<team key>'

# 深度检索（返回证据段落）
curl --fail-with-body --max-time 65 \
  -H "Authorization: Bearer $SAG_API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"query":"SBW 进入时序的时钟要求","mode":"deep","paths":["/data/docs"],"limit":10}' \
  "$SAG_API_URL/v1/search"

# 列出知识库目录
curl -H "Authorization: Bearer $SAG_API_KEY" "$SAG_API_URL/v1/folders"
```

- `mode: deep` 走 Jev 多跳（慢但准，走 30000 的本地 Jev）；`mode: fast` 只 BM25（快）
- API 默认监听 `0.0.0.0` 且**只有 HTTP、无 TLS**，key 走 Bearer，完整 key 只在创建时显示一次
- 浏览器直连默认无 CORS，官方建议**经自己的后端转发**

**路径 B：每位用户装 CLI（能用命令行，但仍各自本机）**

```bash
npm install -g @zleap-ai/sag
sag config --url http://<服务器IP>:30000/v1 --model jev-local --auth none
# 注意：CLI 模式每人本机建索引；共享索引要用路径 A 的 HTTP API
```

> ⚠️ 这条路要求 Jev **从局域网可达**，但方案 A 把 Jev 绑在 `127.0.0.1`——用户连不上。要做共享 CLI，得让 Jev 绑 `0.0.0.0` 或对内网网卡开放，等于把文档片段暴露到局域网，**与数据不出内网的安全目标冲突**。所以给用户用**优先走路径 A（HTTP API）**：sag 服务在服务器上本机调 Jev，用户只碰 24681 的 API（带 Bearer key），碰不到 Jev。

**Jev 不是回答模型，sag 也不生成答案**（2026-11-12 官方文档核实）：SAG-Wiki 的 HTTP API 设计明确写着第一版 "does not add question answering"...`deep` 检索 "only retrieves results, does not trigger answer generation"；CLI 的 `sag "..."` 同样只返回证据段落。`sag config` 配的是**决策模型（Jev）**，answer model 在桌面端单独配。**所以系统里没有任何环节在"用 Jev 回答"——Jev 只输出相关性打分（`output_tokens: 0`）。**

要"提问 → 带引用的自然语言回答"，必须外接一个 chat 模型（Coder390），把检索和生成串起来。三种做法：

**做法一：客户端自己串（推荐——用户零安装、服务器集中）**
用户的客户端（或你写的薄封装 / agent）分两步：
```bash
# 1) 调 sag API 拿证据段落（24681，deep 走 Jev）
curl -s -H "Authorization: Bearer $SAG_API_KEY" -H 'Content-Type: application/json' \
  -d '{"query":"SBW 进入时序的时钟要求","mode":"deep","limit":10}' \
  http://<服务器IP>:24681/v1/search
# 2) 把证据段落 + 原问题拼成 prompt，调 Coder390 生成（8000）
curl -s http://<服务器IP>:8000/v1/chat/completions \
  -H "Authorization: Bearer <API_KEY>" -H 'Content-Type: application/json' \
  -d '{"model":"Qwen3.8-27B-NVFP4-Coder390","messages":[
       {"role":"system","content":"只依据提供的证据回答，逐条标注来源路径与行号；证据不足就说不知道。"},
       {"role":"user","content":"问题：SBW 进入时序的时钟要求\n证据：<把第1步返回的段落文本粘贴到这里>"}],
       "max_tokens":16384,"temperature":0.6}' 
```
system prompt 里要求"只依据证据、标注来源、不足就说不知道"，就是抗幻觉的 RAG 关键。这个薄封装可以写成 20 行的 Python/Node 服务放在服务器上，对用户暴露成一个 `/ask` 接口，用户只发问题、直接拿答案。

**做法二：agent 通过 SAG Skill / MCP 自动检索（贴合 agent 编程场景）**
官方提供 `sag install claude-code` / `sag install codex` / `sag install opencode`，给编码 agent 装 SAG Skill（内置 MCP 工具）。装好后 agent 在处理任务时会自己调用 sag 检索项目知识库，拿到的段落进入 agent 上下文，再由 agent 自身的模型（可指向 Coder390）组织回答。注意：文档写的是 "built-in MCP tools reuse these capabilities inside the service" 且本轮 "does not add a public MCP service"——即 MCP 是给本机 agent 用的，需在各用户机器上装 Skill 并配好 Jev 可达性，共享场景下不如做法一干净。

**做法三：桌面端配 answer model（模型地址可填远程，见 §9）**
桌面端 **Settings → Models** 里可以把 answer model 设成 Coder390、决策模型设成远程 Jev（都选 Custom 填地址），实现 GUI 里的"提问→带引用回答"。注意：桌面端连的是**本机的 sag 服务/索引**，但**模型地址可以填远程 GX10**——所以用户本机装桌面端就能用 GX10 的两个模型，这正是 §9 分布式方案的核心。（旧版说"仅服务器本机可用"是不准确的，已按官方 models.en.mdx 修正。）

> ⚠️ 你现有的 Coder390 启动参数带 `--api-key`，而服务介绍文档里写的是"未启用鉴权"——两处矛盾。配之前先确认 Coder390 到底要不要 key，否则客户端必然 401。

> 一句话分工：**Jev 负责"找"（哪些段落相关），Coder390 负责"答"（把段落写成答案）。** 前者是检索裁判，后者才是你替换/升级模型时真正换的那个。

---

## 5. 开机自启

- **LLM2Jev**：Docker 容器启动参数已带 `--restart unless-stopped`，Docker 服务开机自启即可，无需 systemd。
- **sag HTTP API**：`sag api autostart enable` 已配置开机自启（见步骤 6）。

```bash
sudo systemctl enable docker      # 确保 Docker 开机自启
sag api autostart status          # 确认 sag API 自启已开
```

---

## 6. 风险与注意事项

### 6.1 哪些功能会调用在线 API（内网合规必读）

来源：官方 **Data and privacy** 文档的 Network requests 表（逐项对应）。

| 功能 | 数据流向 | 能否本地化 |
|---|---|---|
| **建索引 / 快速搜索 / 文件浏览 / 本地关系图** | 纯本地，不联网 | — |
| **SAG2 deep 检索、CLI 语义搜索** | 问题 + 候选段落 + 必要上下文 → 配置的 **Jev 服务** | ✅ 指本地 LLM2Jev |
| **Q&A 问答** | 问题 + 相关历史 + 工具结果 + 引用 → **answer model**；检索同走 Jev | ✅ 指本地 Coder390 |
| **自动搜索摘要** | 问题 + 选中结果 → 所选摘要模型 | ✅ 同 answer model |
| **MinerU 文档解析（可选）** | **原始文档上传**到 302.AI 或 MinerU 官方，结果下载回本地 | ❌ 不启用即可（连测试都不上传文件） |
| **文档分享 `sag share`** | 确认后，Markdown + 引用图片上传到**临时共享存储**，凭码可下载 | ❌ 别用即可 |
| **更新 / Docling 组件 / 识别模型** | 从分发服务**下载**文件（仅安装升级时一次性） | 可离线导入组件 |
| **外部 MCP 工具** | 按工具参数访问本地或远程资源 | 取决于你绑定的工具 |

**默认配置下就会出网的两项**：决策模型（新装默认 `https://api.zleap.com/v1` + `Zev-1`）和问答模型（默认 Zleap provider）。内网部署必须把这两个改掉。

**做法（全部改成本地后，运行时零外网）**：
1. 决策模型 → `http://<服务器IP>:30000/v1`（本地 LLM2Jev）
2. 问答模型 → `http://<服务器IP>:8000/v1`（本地 Coder390）
3. **不启用 MinerU**（保持本地解析；扫描件用本地 Docling 或先转 md）
4. **不用 `sag share`**
5. Docling 组件用**离线导入**（从 resource.zleap.com 下 ZIP → Import offline component）

> 官方文档未提及任何遥测/使用统计上报——上表 8 类是全部网络请求类型。导入 Notion/Evernote/Keep 也是本地解析、不上传。

### 6.2 其他风险

1. **架构坑**：jev-nano 只有 x86_64 二进制，GB10 是 aarch64，别选它。LLM2Jev/WaterSheep 是 Python 包，跟随环境架构，可用。
2. **协议坑**：Jev 决策端点不是普通 chat API，必须是 `/v1/systemone`（state/questions/noul）。 Coder390 的 OpenAI 端点**不能直接当 Jev 用**。
3. **代理坑**：本机 `HTTP_PROXY=127.0.0.1:7897` 会把内网请求误发导致 502。所有本地调用走 127.0.0.1 不受影响；但从别的机器访问服务器时注意 no_proxy。诊断用 `curl --noproxy '*'`。
4. **内存**：Coder390（43G+KV）+ Jev（1.7B/4B）+ 索引同时在 128GB 上没问题，但别再叠第三个大模型。
5. **效果预期**：本地 Jev 兼容模型（Qwen3-4B，JevBench 76.2%）效果低于官方 Jev 1.13，但换来数据不出内网。若发现多跳检索准确率不够，再评估是否用可接受的合规方式接云端 Jev。
6. **桌面端连不了远程服务（重要）**：官方 SAG-Wiki 桌面 GUI **没有远程 base URL 配置**，只能连本机 service。用户访问服务器知识库只能走 HTTP API（无现成 GUI）；要"检索+生成答案"需把 `/v1/search` 的证据段落交给 Coder390 自己包一层。
7. **问答模型必须配**：只配决策模型能检索出段落，但不会生成答案。answer model 在桌面端 Settings 配（服务器本机可用），HTTP API 的 search 只返回证据。
8. **无官方 Docker 镜像**：LLM2Jev 和 SAG-Wiki 官方都没镜像，Dockerfile 需自建（§4 步骤 2 给了起点）。sag 这边直接用 npm CLI 裸装更省事，别为了"全 Docker"给自己加工作量。
9. **网络安全提醒**：Jev 决策服务别暴露到局域网——方案 A（host 网络）必须写 `--host 127.0.0.1`；方案 B/C（bridge 网络）用 `-p 127.0.0.1:30000:30000`。否则芯片文档片段会被局域网直接访问；sag API（24681）默认 `0.0.0.0`，用防火墙限制到内网。

---

## 7. 参考来源（均已联网核实）

- SAG2 论文：https://arxiv.org/abs/2610.22588
- SAG-Benchmark（复现代码）：https://github.com/Zleap-AI/SAG-Benchmark
- SAG-Wiki（应用，CLI/API）：https://github.com/Zleap-AI/SAG-Wiki
- SAG-Wiki CLI 文档：`docs/en/cli-and-harness.md`（`sag config --auth none`、自定义 Jev base URL）
- LLM2Jev（本地 Jev）：https://github.com/Yinsongxu/LLM2Jev（SGLang 后端、`/v1/systemone`、`llm2jev-serve`）
- WaterSheep（备选）：https://github.com/SamratDuttaOfficial/WaterSheep
- 本地 Jev 方案综述：https://www.jevdirectory.org/

---

## 8. 建议的落地顺序

1. 先在服务器上按 §4 步骤 1-5 跑通（装 sag CLI → Docker 起 LLM2Jev → `sag config` 指向本地 Jev → 建一个小文档夹 → 检索验证）。
2. 确认检索可用后，按步骤 6 开 `sag api`，用 curl 从**另一台机器**验证局域网访问（`mode: fast` 先测通路，再 `mode: deep` 测 Jev）。
3. 决定"生成答案"怎么做：服务器本机装桌面端配 Coder390，或客户端拿证据段落自己调 Coder390 生成。
4. 最后扩大到真实芯片文档目录，配 `sag api autostart enable`，并用防火墙把 24681 限制在内网。
5. 全程不需要动现有的 Coder390 服务（8000 端口），并行运行。

---

## 9. 分布式方案：文档在各人本机、模型集中在 GX10（用户当前实际需求）

**适用场景**：芯片文档分散在各用户电脑、数量大搬到 GX10 不现实。此时照搬官方架构——**SAG 检索在文件所在机本地跑，模型（Jev + 问答）集中在 GX10**。只有检索命中的片段过网络，非全量文档，仍然不出内网。

### 9.1 架构与数据流

```text
各用户本机（文档不动）               GX10 服务器（只跑模型）
 本机文档 --sag add--> 本地索引         Jev 决策服务 :30000（需绑服务器IP + 放行防火墙）
        |                                Coder390 :8000（已有，不用动）
 SAG-Wiki 桌面端/CLI 本机检索
        |-- 命中片段 --> GX10:30000 判相关性
        |-- 问题+片段 -> GX10:8000 生成带引用答案
```

官方文档依据（models.en.mdx）：**决策模型与问答模型分开配置、各自独立填地址**；两者都有 `Custom` provider 可填 base URL + model + key。桌面端 Chat 支持带引用问答，点击引用可看原文。

### 9.2 服务端（GX10）改造：把 Jev 开放到局域网

默认 Jev 绑 `127.0.0.1` 只有本机能连，用户连不上。按 A.3.1 改成绑服务器 IP 并放行防火墙：

```bash
# 1) 关停旧 Jev
docker exec jev-build pkill -f llm2jev-serve
# 2) 绑服务器 IP 重起（让局域网可达）
docker exec -d jev-build sh -c 'llm2jev-serve --backend sglang \
  --model-path /workspace/models/qwen3-1.7b-jev \
  --served-model-name jev-local \
  --host <服务器IP> --port 30000 > /workspace/jev.log 2>&1'
# 3) 防火墙放行（实测：不放行会 (28) 超时）
sudo ufw allow from <内网网段> to any port 30000 proto tcp
# 4) 从用户机器验证（本机代理坑：加 --noproxy）
curl --noproxy '*' http://<服务器IP>:30000/v1/systemone -H 'Content-Type: application/json' \
  -d '{"model":"jev-local","state":"hello","questions":{"r":{"type":"noul","instructions":"是你?"}}}'
```

Coder390（8000）已局域网可达（实测 `:8000/v1/models` 正常），不用动。

### 9.3 客户端（每位用户）配置

**方式 A：SAG-Wiki 桌面端（推荐，有 GUI、能带引用问答）**

1. 装桌面端（Windows 安装包见官方 release），把本机文档文件夹加到 Folders。
2. **Settings → Models** 配两个模型（关键：分开配、都选 Custom）：
   - **决策模型（Decision model）**：Provider=Custom，Endpoint=`http://<服务器IP>:30000/v1`（或完整 `/v1/systemone`），Model name=`jev-local`，Authentication=**No authentication**。
   - **问答模型（Answer model）**：Provider=Custom，Endpoint=`http://<服务器IP>:8000/v1`，Available models 填 `Qwen3.8-27B-NVFP4-Coder390`，API key 按服务端实际（见下方注意）。
3. 每个卡片用 **Test connection** 验证，再 Save settings。
4. Search 做语义检索（走 GX10 的 Jev）；Chat 提问得到带引用答案（走 GX10 的 Coder390），点引用看原文。

> 官方提示：问答模型要**支持 tool calling**（Chat/Q&A 用）；Coder390 配了 `qwen3_coder` parser，理论上支持，但配好后务必用 Test connection + 实际提问验证。

**方式 B：CLI（无 GUI，适合脚本/agent）**

```bash
npm install -g @zleap-ai/sag
sag config --url http://<服务器IP>:30000/v1 --model jev-local --auth none
sag add /本机文档目录
sag "问题" /本机文档目录 -m 5        # 检索（走 GX10 Jev），返回证据段落
# 要生成答案：把证据段落自己 POST 给 Coder390（见步骤6做法一）
```

### 9.3.1 不用桌面端：CLI 三段测试法（附脚本，已实测）

不装桌面端、纯命令行验证"两个服务 + sag 能否配合"，按三段分别测，每段能独立 curl，出问题好定位：

**测试 1 — Jev 直连**（验证网络、绑定、协议；注意 `--noproxy` 绕开代理）：
```bash
curl --noproxy '*' http://<服务器IP>:30000/v1/systemone \
  -H 'Content-Type: application/json' \
  -d '{"model":"jev-local","state":"SBW 时序需要时钟。","questions":{"r":{"type":"noul","instructions":"关于SBW?"}}}'
# 返回 noul≈0.99、output_tokens=0 即正常（打分器）
```

**测试 2 — sag CLI 检索**（验证 CLI 能联动 GX10 的 Jev）：
```bash
npm install -g @zleap-ai/sag                              # 需 Node.js 18+
sag config --url http://<服务器IP>:30000/v1 --model jev-local --auth none
sag config                                                # 确认 JEV 已配置
sag add /本机文档目录 && sag check
sag "问题" /本机文档目录 -m 5                              # 出证据段落即通
```

**测试 3 — Coder390 直连**（验证鉴权 + 生成；推理模型要给足 token 或关思考）：
```bash
curl --noproxy '*' http://<服务器IP>:8000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"Qwen3.8-27B-NVFP4-Coder390","messages":[{"role":"user","content":"只回复OK"}],"max_tokens":256,"chat_template_kwargs":{"enable_thinking":false}}'
```

**测试 4 — 一键串联**：`D:\文件\工作\大模型测试\sag_cli_test.py`（已在本项目实测：`jev`/`llm` 两段从 Windows 本机均 HTTP 200 通过）。它把上面三段封装起来，还能拼 prompt 调 Coder390 生成带引用答案：

```bash
pip install requests
python sag_cli_test.py all --docs "C:\你的文档夹" --q "SBW 进入时序的时钟要求"
python sag_cli_test.py jev            # 只测 Jev
python sag_cli_test.py llm            # 只测 Coder390
python sag_cli_test.py ask --docs "C:\你的文档夹" --q "问题"   # 检索+生成串联
```

脚本要点：① `session.trust_env=False` 强制直连内网，等价 `curl --noproxy '*'`，绕开代理坑；② Coder390 测试关了 thinking（`enable_thinking:false`），否则推理模型 content 为空（本项目踩过）；③ `--api-key` 或环境变量 `VLLM_API_KEY` 传 Coder390 的 key（若服务端启用了鉴权）；④ `--types` 只索引指定扩展名（见下节）。

**日常使用脚本 `sag_ask.py`（轻量版，用完可选删库）**：`sag_cli_test.py` 是"四段连通性测试"，日常提问用这个更合适——一条命令完成"临时建库 → 提问 → 带引用答案 → 可选清理"：

```bash
python sag_ask.py "SBW 进入时序的时钟要求" --docs "D:\你的文档目录"
# 跑完问你：本次临时建的库要不要删（y/n，默认保留）
python sag_ask.py "问题" --docs "..." --cleanup      # 跑完直接删，不询问
python sag_ask.py "问题" --docs "..." --keep         # 保留索引，下次免重建
python sag_ask.py "问题" --docs "..." --cleanup --purge-converted   # 连转换缓存一起删
python sag_ask.py "问题" --docs "..." --no-expand    # 关闭查询扩展（快但中文问英文文档易漏）
python sag_ask.py "问题" --docs "..." --limit 20     # 证据条数（默认 15）
```

**为什么脚本回答会比 SAG-Wiki 桌面端差很多？（已实测定位，2026-11-19）**

现象：同一个库、同一 Jev、同一 Coder390，脚本答"证据不足/不知道"，桌面端却给出完整带引用答案。**根因是检索没捞到关键章节，不是模型差异。**

实测证据（问"如何进入SBW协议"，中文问题 vs 英文手册）：
| 检索方式 | 拿到的章节 | 结果 |
|---|---|---|
| 原问题，limit=5 | 只有 §2.4.1.2（烧 fuse） | "证据不足" |
| 原问题，limit=20 | 2.2.3.x/2.3.2.x/2.4.1.2/4.2.11，**仍缺 §2.3.1** | 仍"缺 2.3.1" |
| 原问题 + 英文关键词，limit=20 | **捞到 §2.3.1.1/2.3.1.2 + LPM ioLock + entry 流程（行 545/595/607/703）** | 完整答案，与桌面端相当 |

原因：文档是英文的，"如何进入SBW协议"与原文 "Activating the SBW Logic / SBW entry sequence" 语义距离远，Jev 判不出 §2.3.1 相关。桌面端答得好，是它做了查询扩展/上下文桥接。

**脚本已内置两个修正**：
1. **`limit` 默认 15**（原来 5 太少，长手册关键段挤不进前 5）；
2. **查询扩展默认开启**：先用 Coder390 把问题补成"中文 + 英文检索词"再检索（`--no-expand` 可关）。实测同一问题从"证据不足"变为完整答案。
   - 注意：扩展只用于**检索**，生成答案仍用原始问题，避免英文短语干扰表述。

**通用经验**：中文提问英文技术文档时，若回答"证据不足"但你知道文档里有，先加英文关键词（如 `--no-expand` 关掉后手动在问题里补英文术语）或直接调大 `--limit`。

**删库语义（重要，已实测）**：
- "删库" = `sag remove`，只解除目录注册 + 删索引，**原始文档一个不动**（实测删完 `ls` 原文件仍在）；
- **只删"本次运行新建"的库**——脚本跑前先用 `sag list` 比对，若该目录原本就在知识库里，跑完提示"为你保留不动"，不会误删你已有的库；
- `.sag-converted`（PDF 转换缓存）默认留在文档目录，`--purge-converted` 才删。

### 9.3.3 索引失败的诊断与解决（实测：MSP430 芯片文档）

#### 首选：改用 HTTP API 检索——对部分索引宽松，坏文件不用管（2026-11-19 实测全绿）

**结论先行**：CLI 的 `sag "问题"` 对 `index_ready=false` 卡得很死，但 **HTTP API 的 `/v1/search` 不卡**——官方文档设计明确写着"索引进行中仍返回已索引内容、不加 partial 警告"。实测对那个"2 个 PDF 失败、index_ready=false"的目录，API deep 检索照样返回 5 条证据段落，完整 RAG（检索→Coder390 生成带引用答案）跑通，`all` 四项全绿。**所以不要去折腾坏文件，直接换 API。**

```bash
sag api start                     # 起 API（默认 0.0.0.0:24681）
sag api key create --name team    # 完整 key 只显示一次，记下来
curl -s --noproxy '*' -H "Authorization: Bearer <key>" -H 'Content-Type: application/json' \
  -d '{"query":"SBW 进入时序","mode":"deep","paths":["D:/你的文档目录"],"limit":5}' \
  http://127.0.0.1:24681/v1/search
# paths 用正斜杠；Windows 反斜杠在 JSON 里会被当非法转义
```

脚本 `sag_cli_test.py` 已内置这条通道：**检索优先走 API，失败才回退 CLI**；API key 首次创建后缓存到脚本同目录的 `.sag_api_key`，`--no-api` 可强制只用 CLI。实测输出见脚本 `all` 模式。

> 原理：CLI 和 API 共用同一个 sag 后台服务与索引，但**检索入口的容错策略不同**——CLI 要求目录完全就绪，API 允许返回部分索引的结果。给你的场景（少数文件解析失败、多数内容已索引）正是 API 的适用面。

#### 备选：如果坚持用 CLI，才需要处理坏文件（下面的方法）

**现象**：脚本测 Jev/LLM 都 OK，但 sag 报 `目录索引未就绪 / 未能索引 N 个文件`，deep 检索被拒。

**根因**：sag 的 deep 检索有硬门槛——只要目录 `index_ready=false`（哪怕只有一个文件失败）就拒绝检索。用 `sag check <目录> --json` 看真实失败原因。实测这批 MSP430 文档的 7 个失败文件分两类：

1. **加密/损坏的 Office 文件（5 个）**：`.doc` magic number 错（`88 7d 1c...` 是加密文件特征）、`.docx` zip 无 EOCD——**装 Docling 也救不了**，本质是文件损坏/加密。
2. **扫描 PDF（2 个）**：基础文本其实已抽出并索引，只差 OCR 表格增强；但"增强失败"标记拖累 `index_ready`。

**三条解法（按推荐顺序）**：

**① 排除坏文件（最快）**：`sag add` 加 `--types` 只索引可读格式，实测失败数 7→2（排除掉坏 Office）：
```bash
sag remove <目录>            # 先移除注册（不删本地文件）
sag add <目录> --types txt,md,pdf,xlsx
sag check <目录> --json      # 确认 index_ready
```

**② 装 Docling 解决扫描 PDF（根治，但 CLI 装不了）**：官方 CLI 的 `install` 只能装 CLI/skill，**没有装 Docling 的命令**。Docling 组件必须在 SAG-Wiki 桌面端 **Settings → File settings → Document parsing → Docling → Configure → Install** 装（装一次，CLI 共享）。装完重新 `sag add`，扫描页 OCR 成功、`index_ready=true`。若这台机器坚持只用 CLI，走解法③。

**③ 用已转换的 `.pdf.md` 建纯文本知识库（不装桌面端的 workaround，已实测跑通）**：sag 建索引时已把 PDF 基础文本抽到 `<文档根>/.sag-converted/**/*.pdf.md`（内容完整，本次 6 个文件共几 MB）。把这些 md 复制到一个**独立根目录**（关键：不能放在含坏文件的目录下，因为 sag 按注册的根算覆盖），只索引 md：
```bash
mkdir -p /独立路径/msp430_text_kb
cp <文档根>/.sag-converted/**/*.pdf.md /独立路径/msp430_text_kb/
sag add /独立路径/msp430_text_kb --types md
sag check /独立路径/msp430_text_kb --json     # index_ready=true
sag "SBW 进入时序的时钟要求" /独立路径/msp430_text_kb -m 5   # deep 检索走 Jev，实测返回带标题层级/行号的证据段落
```
> 代价：PDF 转换产物是快照，原 PDF 更新后要重新拷 md；扫描页里纯图片部分（无文本层）仍搜不到，需 Docling 才能覆盖。

**结论**：这不是模型/网络问题——Jev 和 Coder390 都正常，纯粹是文档解析。优先解法①排除损坏文件；要根治扫描 PDF 用解法②（桌面端装 Docling）；坚持纯 CLI 用解法③。

### 9.4 两个必须注意的坑

1. **代理**：用户机器的 HTTP_PROXY 可能把 `<内网网段>` 请求误发给代理导致超时（本项目反复踩）。官方文档明确：桌面端/CLI 遵循系统代理；`NO_PROXY` 要加上 `<服务器IP>`。诊断用 `curl --noproxy '*'`。
2. **鉴权矛盾**：Coder390 启动参数带 `--api-key`，服务介绍文档却写"未启用"。配 answer model 前先确认到底要不要 key，否则 Test connection 必然 401。

### 9.5 安全取舍

把 Jev 绑到 `<服务器IP>` + 放行 30000，意味着**检索命中的文档片段会发到 GX10 并经过内网**——这是"模型集中"的必然代价，但仍在内网、不出内网。相比方案一（文档也在 GX10），方案二的好处是文档不用搬家、各人自主维护；代价是片段要过网、Jev 要对内网开放。按实际合规要求选择。

> 一句话：**SAG 跟着文档走（在文件所在机），模型集中在 GX10。** 这和官方"SAG 本地 + Jev 云端"完全同构，只是把云端 Jev 换成了自己的 GX10，且多了一个自己部署的 Coder390 做问答。
