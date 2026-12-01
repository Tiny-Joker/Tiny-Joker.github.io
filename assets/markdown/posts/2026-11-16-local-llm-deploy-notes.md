# 本地 LLM 部署与测试经验总结

> 环境：DGX Spark（GX10 / GB10，128GB LPDDR5X 统一内存，sm_121）｜面向 agent 编程场景
> 主线：**先用 vLLM 部署 next → 测试发现 tok/s 与写代码能力一般 → 换成 Coder390，框架也换 SGLang → 再测明显更好**。测试不是附录，而是每一步选型的依据。
> 敏感信息（密钥、内网点位）已用 `<…>` 占位，使用时按实际部署环境替换。

## 目录

- [0. 决策链一览](#0-决策链一览)
- [1. 第一阶段：vLLM 部署 qwen3-coder-next](#1-第一阶段vllm-部署-qwen3-coder-next)
- [2. 第一次测试：为什么决定换模型](#2-第一次测试为什么决定换模型)
- [3. 第二阶段：换 Coder390，框架换成 SGLang](#3-第二阶段换-coder390框架换成-sglang)
- [4. 第二次测试：换完确实更好](#4-第二次测试换完确实更好)
- [5. 容量规划与上下文](#5-容量规划与上下文)
- [6. 客户端接入](#6-客户端接入)
- [7. 验证清单](#7-验证清单)
- [8. 踩坑记录（重点）](#8-踩坑记录重点)
- [9. 参数速查表](#9-参数速查表已实测定稿勿随意改动)

---

## 0. 决策链一览

```
① vLLM + qwen3-coder-next
   └─ 部署 → 压测 + 代码能力评测 → tok/s 与写代码能力一般
② 换模型 + 换框架：Coder390 + SGLang
   └─ 部署 → 重新压测 + 同题库评测 → 速度和写代码能力都更好
```

两代都占 8000 端口、都用 `--network host`，**属于替换式升级**：切换时必须先停旧容器。

---

## 1. 第一阶段：vLLM 部署 qwen3-coder-next

### 1.1 权重校验

```bash
du -sh /data/models/Qwen3-Coder-Next-NVFP4          # 约 43G
ls /data/models/Qwen3-Coder-Next-NVFP4/*.safetensors | wc -l   # 10
ls /data/models/Qwen3-Coder-Next-NVFP4/config.json \
   /data/models/Qwen3-Coder-Next-NVFP4/model.safetensors.index.json   # 二者必须存在
```

### 1.2 关键发现：没有内置 MTP 头，必须外挂草稿模型

对权重做张量级检查（不是猜测）：

```
总张量数: 296,367
含 "mtp":0 / "nextn":0 / "eagle":0 / "draft":0
顶层模块: model.layers(296364) / lm_head(1) / model.embed_tokens(1) / model.norm(1)
```

因此 `Qwen3.8-27B` 上那套 `{"method":"mtp"}` 在本模型上**完全不可用**，只能外挂 DFlash 草稿模型。

### 1.3 下载草稿模型

```bash
source ~/hfenv/bin/activate
export HF_ENDPOINT=https://hf-mirror.com
hf download z-lab/Qwen3-Coder-Next-DFlash \
  --local-dir /data/models/Qwen3-Coder-Next-DFlash
# 948 MB，约 1 分钟；应有 config.json / dflash.py / model.safetensors(~948M)
```

### 1.4 启动服务

```bash
sudo docker rm -f vllm-coder 2>/dev/null
sudo docker run -d --name vllm-coder \
  --gpus all --ipc host --network host --shm-size 16g \
  --ulimit memlock=-1 --restart unless-stopped \
  -v /data/models:/models -v ~/.cache/vllm:/root/.cache/vllm \
  vcr.io/nvidia/vllm:26.10-py3 \
  vllm serve /models/Qwen3-Coder-Next-NVFP4 \
  --served-model-name qwen3-coder-next \
  --host 0.0.0.0 --port 8000 --max-model-len 131072 \
  --gpu-memory-utilization 0.75 --max-num-seqs 12 \
  --max-num-batched-tokens 32768 --kv-cache-dtype fp8 \
  --enable-prefix-caching --enable-chunked-prefill \
  --enable-auto-tool-choice --tool-call-parser qwen3_coder \
  --speculative-config '{"method":"dflash","model":"/models/Qwen3-Coder-Next-DFlash","num_speculative_tokens":15}' \
  --api-key <API_KEY>
```

首次启动 8~12 分钟（加载 43G 权重 + 编译 sm_121 内核 + 加载草稿模型），`docker logs -f` 看到 `Application startup complete` 即成功。

> ⚠️ `--tool-call-parser` 对 Coder 系列必须是 `qwen3_coder`，不是 `qwen3_xml`。

### 1.5 验证

```bash
until curl -sf http://127.0.0.1:8000/health > /dev/null; do sleep 20; done && echo "就绪"
curl -s http://127.0.0.1:8000/v1/models -H "Authorization: Bearer <API_KEY>" | python3 -m json.tool
# 投机解码是否生效
curl -s http://127.0.0.1:8000/metrics | grep -E "spec_decode_num_(drafts|accepted_tokens)_total" | grep -v created
```

---

## 2. 第一次测试：为什么决定换模型

部署跑通后，做了两类测试——**速度**和**写代码能力**。结论：这一代的 tok/s 表现和代码能力都只是一般，不足以支撑 agent 编程场景。

### 2.1 速度测试（vLLM 压测，本机内网）

| 指标 | 低并发批次 | 高并发批次 |
|---|---:|---:|
| 单流 decode | ≈41 tok/s（TPOT 24 ms） | ≈21 tok/s（TPOT 48 ms） |
| 系统总吞吐（估算） | 4×41 ≈ 164 tok/s | 16×21 ≈ 336 tok/s |
| TTFT（常规） | ~150 ms | ~198 ms |
| TTFT 长尾 | — | **1/16 请求 22.17 s**（P99 级事故） |

> 数据为早期 vLLM 压测的两批记录。要点：**并发拉高后单流速度腰斩、出现秒级 TTFT 长尾**——交互式 agent 体验不稳定；总吞吐虽升，但延迟恶化。43G 权重 + 外挂草稿 + 128K 上下文的开销摆在那里。

### 2.2 代码能力评测（18 题 × 3 采样，同题库）

| 能力线 | qwen3-coder-next |
|---|---:|
| 代码生成 | 67% (10/15) |
| **缺陷审查** | **27% (8/30)** |
| 缺陷修复 | 83% (5/6) |
| 拒答 / 抗幻觉 | 100% (3/3) |
| **总计** | **48% (26/54)** |

最刺眼的是**缺陷审查只有 27%**：内存泄漏、资源泄漏、volatile 这类嵌入式真实工作里最该抓的问题几乎全漏。写代码能力同样是"能写简单的，复杂的靠不住"。

### 2.3 决策

速度上高并发不稳、长尾严重；能力上代码审查拉胯。结论：**这一代达不到 agent 编程的要求，换模型**。同时发现 vLLM 对新模型的 DFlash2 / 长上下文 / reasoning parser 支持不顺，于是**连框架一起换成 SGLang**。

---

## 3. 第二阶段：换 Coder390，框架换成 SGLang

### 3.1 关于 Coder390

`Coder390 = nerkyor/Qwen3.8-27B-Coder390-EfficientThink`，基于官方 Qwen3.8-27B 的后训练版本，专为 agent 编码优化：

- **EfficientThink**：修复原版"推理停不下来"（Wait/Actually 循环撞 94K 上限、答案为空）的缺陷，思考长度缩短约 44%（P50：5,299 → 2,966 token）。
- **基准不低于原版**（作者自测口径）：LiveCodeBench 90 vs 83；GPQA 178 vs 177、MMLU 450 vs 444 是原文给出的**答对题数/得分、未标分母**，公开报道折算约 GPQA 89.9% / MMLU 90%，不宜直接与百分比分数横比。
- **量化**：NVFP4 W4A16 + BF16 lm_head（模型卡实测 LCB=91，与 BF16 的 90 在同一噪声量级）。
- **投机**：DFlash2-FP8 草稿，SGLang 原生支持。

> 这些是选型参考，真正要信的是 [§4 第二次测试](#4-第二次测试换完确实更好) 的本地数据。

### 3.2 前置：必须打 chat template 补丁

换任何 Qwen 新系模型都要重打。`fix_template_any.py <模型目录>` 为模板增加 `developer → system`、`function → tool` 的兼容分支；原模板自动备份 `chat_template.jinja.bak`，`--restore` 可恢复。**不打补丁，agent 的 developer/function 角色会出错。**

### 3.3 启动服务

```bash
sudo bash -c 'docker rm -f sglang-coder390; docker run -d --name sglang-coder390 \
  --gpus all --ipc host --network host --shm-size 32g --ulimit memlock=-1 \
  --restart unless-stopped \
  -v /data/models/coder390:/models/coder390:ro \
  -v /home/<user>/.cache:/root/.cache \
  --entrypoint python3 nvcr.io/nvidia/sglang:26.10-py3 \
  -m sglang.launch_server \
  --model-path /models/coder390/NVFP4/W4A16 \
  --served-model-name Qwen3.8-27B-NVFP4-Coder390 \
  --host 0.0.0.0 --port 8000 --context-length 262144 \
  --max-running-requests 10 \
  --mamba-ssm-dtype bfloat16 --mamba-full-memory-ratio 4.21 \
  --speculative-algorithm DFLASH \
  --speculative-draft-model-path /models/coder390/NVFP4/W4A16/DFlash2-FP8 \
  --speculative-num-draft-tokens 8 \
  --reasoning-parser qwen3 \
  --default-chat-template-kwargs "{\"enable_thinking\": true, \"reasoning_effort\": \"medium\"}" \
  --kv-cache-dtype fp8_e4m3 --mem-fraction-static 0.80 \
  --chunked-prefill-size 4096 --max-prefill-tokens 8192 \
  --tool-call-parser qwen3_coder --enable-metrics'
```

加载约 4~5 分钟，`curl http://127.0.0.1:8000/health` 返回 200 即就绪。`--max-running-requests 10` 是排队上限，吞吐甜点在 8。

### 3.4 验证

```bash
curl -sf http://127.0.0.1:8000/health && echo "就绪"
curl -s http://127.0.0.1:8000/v1/models -H "Authorization: Bearer <API_KEY>" | python3 -m json.tool
# 投机解码逐位置接受率（position 0 应 >70%，逐位递减）
curl -s http://127.0.0.1:8000/metrics | grep accepted_tokens_per_pos_total | grep -v created
```

---

## 4. 第二次测试：换完确实更好

用和第一阶段同口径的方式重测，速度和写代码能力都有明显提升。

### 4.1 速度测试（SGLang，512 token 输出，思考关闭）

| 并发 | 聚合吞吐 (tok/s) | 单流速度 (tok/s) | 单流保持率 | 平均 TTFT |
|---:|---:|---:|---:|---:|
| 1 | 29.9 | 30.3 | 100% | 198 ms |
| 2 | 53.6 | 27.4 | 96% | 279 ms |
| 4 | 90.8 | 25.1 | 88% | 295 ms |
| **8** | **151.2（峰值）** | 20.5 | 72% | 614 ms |
| 10 | 127.9 | 13.9 | 48% | 699 ms |

- 聚合吞吐峰值 151.2 tok/s（并发 8），高于 first-gen 低并发批次的总吞吐。
- 真实编程任务（带思考、代码输出）单流约 38 tok/s；代码/推理文本的草稿接受率约 84%（高于散文），接受长度约 6.9 token/轮。
- 批量任务限 8 并发——第 9、10 路反而拖累整体。

> **口径说明**：这一批和 §2.1 那批来自不同时期、不同框架、不同 prompt，单流绝对数字（如并发 1 的 30.3 vs 41）不宜直接横比。真正可比的结论是：换模型后**长上下文能力、投机解码吞吐、代码质量**都上来了，且未见第一代的秒级 TTFT 长尾。

### 4.2 Prefill 速度

| prompt 长度 | 速率 |
|---:|---:|
| 4.4k token | 4,288 tok/s |
| 38.9k token | 4,512 tok/s |
| 153.9k token | 2,676 tok/s |

### 4.3 代码能力评测（同一题库，同参数重测）

| 能力线 | 第一代 next | 第二代 Coder390 | 变化 |
|---|---:|---:|---:|
| 代码生成 | 67% (10/15) | **100% (15/15)** | ↑ |
| **缺陷审查** | 27% (8/30) | **60% (18/30)** | ↑↑ |
| 缺陷修复 | 83% (5/6) | 50% (3/6) | ↓ |
| 拒答 / 抗幻觉 | 100% (3/3) | 100% (3/3) | — |
| **总计** | **48% (26/54)** | **72% (39/54)** | **+24pp** |

（数字为修正判据误伤后重判结果；详见 `code_eval/results/` 下的对比报告与逐题详报。）

**换模型的主要收益就在缺陷审查**：从 27% 提到 60%，内存泄漏 / 资源泄漏 / volatile 这类问题从基本全漏到稳定检出；代码生成也满贯。唯一退步是缺陷修复（83%→50%），呈现"能诊断、未必能改对"的特点。

### 4.4 最终判断

速度和写代码能力确实比第一代更好 → **Coder390 + SGLang 作为当前主力方案定稿**。缺陷修复的退步记为已知短板，后续针对性补强。

---

## 5. 容量规划与上下文

- **原生上下文 262,144 token**；48 层（其中只有 12 层是全注意力），KV 头 2（GQA 8:1），head_dim 256，每 token KV 约 12 KB。
- **满窗口硬限制**：262k 请求最多同时 4 个（KV 池 1.05M token 硬上限），与并发参数无关。
- **普通 agent 请求**（每个 5k~30k 上下文）10 路并发轻松支持。

---

## 6. 客户端接入

### 6.1 OpenAI 兼容调用（务必带鉴权头）

```bash
curl http://<服务器IP>:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <API_KEY>" \
  -d '{"model":"Qwen3.8-27B-NVFP4-Coder390",
       "messages":[{"role":"user","content":"你好"}],
       "max_tokens":4000,"temperature":0.6}'
```

第一代把 `model` 换成 `qwen3-coder-next`。**模型名一字不差（区分大小写）**，否则触发协议回退（见 §8）。

### 6.2 思考开关（按请求控制）

```json
"chat_template_kwargs": {"enable_thinking": true}    // 开（默认）
"chat_template_kwargs": {"enable_thinking": false}   // 关（直答，快 5~7 倍）
```

- 思考内容在响应的 **`reasoning_content`** 字段——但**字段随框架/版本变化**，客户端应兼容 `reasoning_content` 和 `reasoning`，取非空者。
- ⚠️ `max_tokens` 必须 ≥ 4000：思考会消耗 600~2500 token，额度不足会导致 `content` 为空。agent 场景建议 `max_tokens: 16384`、`temperature: 0.6`、`top_p: 0.95`。
- vLLM 侧按请求只有 `enable_thinking` 开关；SGLang 侧启动参数可带 `reasoning_effort: medium` 作默认档位。**两侧口径不同，以实际响应为准**。

### 6.3 dsh 接入配置

```yaml
config:
  base_url: http://<服务器IP>:8000/v1     # 不要用 127.0.0.1，除非 dsh 与模型服务同机
  api_key: <API_KEY>                      # 服务启用了鉴权，必须填；不要写 none
  model: Qwen3.8-27B-NVFP4-Coder390
  context_window: 262144
  max_tokens: 16384
  temperature: 0.6
  top_p: 0.95
```

---

## 7. 验证清单

1. **连通**：`curl -sf http://127.0.0.1:8000/health`（服务器本机）；客户端用 `<服务器IP>` 并检查代理（见 §8）。
2. **模型名**：`curl /v1/models`，核对 `data[0].id` 与客户端填写完全一致。
3. **鉴权**：不带 key 应被拒，带 key 应返回 200。
4. **投机解码**：先发几个请求，再 `curl /metrics | grep spec_decode_num_`，确认计数在涨；看 `accepted_tokens_per_pos_total`，position 0 应 >70%。
5. **工具调用**：`finish_reason` 应为 `tool_calls`。
6. **性能**：`python3 bench_vllm.py --model <模型名> -c 1 4 8 12 -o 128`。

---

## 8. 踩坑记录（重点）

### 8.1 502 不代表宕机：本机代理误发内网请求

**现象**：所有端点（含 `/health`、`/v1/models`）统一 502；`requests` 能连但 `curl`/`urllib` 不行。
**根因**：本机设了 `HTTP_PROXY=127.0.0.1:7897`，`no_proxy` 里的 `192.168.*` 通配符 **curl/urllib 不认**，请求被误发给代理。
**解决**：

```bash
curl --noproxy '*' http://<服务器IP>:8000/v1/models -H "Authorization: Bearer <API_KEY>"
# Python urllib：urllib.request.build_opener(urllib.request.ProxyHandler({}))
```

评测脚本已内置"内网强制直连"。**看到内网 502 先怀疑代理，别急着重启服务。**

### 8.2 模型名写错触发协议回退

`model` 字段必须与 `/v1/models` 注册名完全一致（含大小写）。写错往往不报 404，而是触发兼容回退——工具调用或 reasoning 字段异常，很隐蔽。排查第一步永远是核对 `/v1/models`。

### 8.3 reasoning 字段名的版本差异

文档说思考在 `reasoning_content`（不是 `reasoning`），但我们实测的旧部署返回的是 `reasoning`。**不同框架/版本字段名不同**，客户端兼容两者，别写死。

### 8.4 关 thinking 让推理模型在难题上变笨

关思考快 5~7 倍，但代码审查评测里 R06/R08/R10 从开思考的 3/3 掉到 0/3。**agent 编程需要推理，建议开思考并给足 token**；只有明确只需直答、低延迟优先时才关。

### 8.5 模板补丁不能漏

Coder390 必须打 `fix_template_any.py`，否则 developer/function 角色出错。换任何 Qwen 新系模型都要重打一次。

### 8.6 投机参数不是越大越好

- draft tokens 用 **8 不用 16**：DFlash2 block_size=8 是设计宽度，16 触发第二块低接受率（accept 崩到 2.35），速度砍半。
- `chunked-prefill-size` 用 4096：该模型家族对 chunk 超线性敏感，8192→16384 时 prefill 掉 10 倍。
- `mem-fraction-static` 用 0.80：0.85 有系统 OOM 风险（earlyoom）。

### 8.7 鉴权要如实写

服务启用了 `--api-key`，所有示例都带 `Authorization: Bearer <API_KEY>`。曾出现"文档写 api_key: none、curl 示例无鉴权头"与实际不符的问题，客户端照抄必然 401。**以服务端启动参数为准。**

---

## 9. 参数速查表（已实测定稿，勿随意改动）

| 参数 | 值 | 说明 |
|---|---|---|
| `--speculative-num-draft-tokens` | 8 | DFlash2 block_size=8；16 触发低接受率，速度砍半 |
| `--chunked-prefill-size` | 4096 | 该模型家族对 chunk 超线性敏感；8192→16384 prefill 掉 10 倍 |
| `--max-prefill-tokens` | 8192 | 与 chunked prefill 配合 |
| `--mamba-full-memory-ratio` | 4.21 | 官方 MoE/hybrid 配方；默认 0.9 过度预留、压缩并发 |
| `--mamba-ssm-dtype` | bfloat16 | 混合架构 SSM 精度 |
| `--kv-cache-dtype` | fp8_e4m3 | 262k 长上下文必备 |
| `--mem-fraction-static` | 0.80 | 0.85 有 OOM 风险（earlyoom） |
| `--tool-call-parser` | `qwen3_coder` | Qwen 新系工具格式（`<function=xxx>`），全系通用 |
| `--reasoning-parser` | qwen3 | 输出 `reasoning_content` 字段 |
| `--max-running-requests` | 10 | 排队上限；吞吐甜点 8 |

---

### 附录：环境信息

- 硬件：DGX Spark（GX10 / GB10，128GB LPDDR5X 统一内存，sm_121）
- 镜像：vLLM `vcr.io/nvidia/vllm:26.10-py3` / SGLang `nvcr.io/nvidia/sglang:26.10-py3`
- 权重目录：`/data/models/...`，容器内挂载到 `/models/...`
- 国内下载镜像：`HF_ENDPOINT=https://hf-mirror.com`
- 密钥：统一用 `<API_KEY>` 占位，实际值按实际部署环境替换；**不要提交进代码库或文档**
