# bytedance-asr

通过字节跳动火山引擎 **豆包录音文件识别模型 2.0**（Doubao Seed-ASR 2.0）转写音频文件的命令行工具。中文语音识别（普通话、粤语、四川话等方言）准确率业界领先，自带说话人分离，并支持 13+ 种语言。

转写结果**始终写入文件**，支持 5 种输出格式：`json`（项目自定义 schema，默认）、`plain-text`（带时间戳与说话人标签）、`raw-json`（豆包响应原样）、`srt`、`vtt`。

仓库内还附带一个 Claude Code skill（位于 [`skill/`](skill/)），让 AI agent 可以通过 skill 直接调用本 CLI。

## 特性

- **音频输入**：本地文件 或 HTTP(S) URL —— 本地文件通过 V4 presigned URL 自动上传到你自己的 TOS 桶（无 SDK 依赖）。
- **5 种输出格式**：结构化 `json` 给程序消费、`plain-text` 给人读、`raw-json` 用于 debug、`srt` / `vtt` 用于字幕。
- **说话人分离**默认开启；输出渲染时自动在文本前加 `Speaker N:` 标签。
- **超时可恢复**：`bytedance-asr resume <request_id>` 直接复用 server-side 已提交的任务继续 poll，无需重新上传与 submit。
- **对象生命周期管理**：每次 transcribe 后立即删除 + 每次 transcribe 前对超过 3 小时的旧对象做 lazy GC（TOS 不支持 sub-day 原生 TTL，此为客户端解决方案）。
- **费用展示**：done 日志与 `json` 输出的 `cost.cny` 字段都会显示估算费用，单价可配置。
- **stdout 沉默**：所有结果都写入文件（`./.bytedance-asr/<request_id>.<ext>` 或你 `--out PATH` 指定的路径）。运行日志走 stderr，统一带 `[bytedance-asr]` 前缀。

## 安装

要求 Python 3.11+（用到 stdlib `tomllib`）。唯一运行时依赖是 `requests`。

CLI 推荐安装在 `~/.bytedance_asr_cli/` 下的独立 venv：

```bash
git clone <this-repo>
python -m venv ~/.bytedance_asr_cli/venv
~/.bytedance_asr_cli/venv/Scripts/python -m pip install -e <repo-path>
~/.bytedance_asr_cli/venv/Scripts/bytedance-asr --version
```

Linux/macOS 下可执行文件路径为 `~/.bytedance_asr_cli/venv/bin/bytedance-asr`。

## 配置

```bash
bytedance-asr init        # 写出 ~/.bytedance_asr_cli/config.toml 模板
$EDITOR ~/.bytedance_asr_cli/config.toml
bytedance-asr status      # 验证凭据是否能跑通
```

5 个必填字段：

| 字段                            | 来源                                                              |
| ------------------------------- | ----------------------------------------------------------------- |
| `credentials.api_key`           | 豆包 API Key（UUID 格式），从 https://console.volcengine.com/speech/new/ 获取 |
| `credentials.access_key_id`     | IAM Access Key ID（以 `AKLT` 开头）                               |
| `credentials.secret_access_key` | 与 Access Key ID 配对的 secret                                     |
| `tos.bucket`                    | TOS 存储桶名称                                                    |
| `tos.region`                    | TOS 区域代码 —— 必须与桶所在区域一致                              |

3 个可选字段（有安全默认值）：

| 字段                       | 默认值     | 用途                                                                       |
| -------------------------- | ---------- | -------------------------------------------------------------------------- |
| `tos.key_prefix`           | `""`       | 桶内子路径。默认空 = 桶根目录。                                            |
| `gc.enabled`               | `true`     | 每次 transcribe 之前 lazy GC 清理 3h 之外的本 CLI 上传对象。               |
| `pricing.cny_per_hour`     | `0.8`      | 用于 done 日志中的 `cost` 行 + `--format json` 输出中的 `cost.cny` 字段。 |

skill 配套的 [`rules/install.md`](skill/rules/install.md) 内置了**中英双语**控制台分步引导，把后续 Claude 会话容易踩的几个坑（错误的控制台 URL、过宽的 `TOSFullAccess` 授权等）都写死了避免被 AI 幻觉再绕回去。

## 使用

```bash
# 默认 JSON 输出
bytedance-asr transcribe meeting.m4a

# 字幕
bytedance-asr transcribe video.mp4 --format srt
bytedance-asr transcribe video.mp4 --format vtt --out subs.vtt

# 人类可读
bytedance-asr transcribe interview.m4a --format plain-text

# 已经是公开的 URL（跳过上传）
bytedance-asr transcribe https://cdn.example.com/podcast.mp3

# 超时后恢复 —— 仅重新 poll，不重新上传/submit
bytedance-asr resume 8b0a-... --format json

# 手动 GC 超过 3h 的旧上传对象
bytedance-asr gc
```

默认输出路径：`./.bytedance-asr/<request_id>.<ext>`（扩展名跟随 `--format`）。可用 `--out PATH` 覆盖。绝对路径会写入 stderr 日志：`wrote output: <abs-path>`。

## 输出格式

| `--format`         | 扩展名      | 何时使用                                                                                          |
| ------------------ | ----------- | ------------------------------------------------------------------------------------------------- |
| `json`（默认）     | `.json`     | 程序消费。带版本号的项目自定义 schema，含 `cost.cny`、`audio.filename/duration_ms`、句子数组。    |
| `plain-text`       | `.txt`      | 人类阅读。每行 `[HH:MM:SS.mmm - HH:MM:SS.mmm] [Speaker N: ]text`。                                 |
| `srt`              | `.srt`      | SubRip 字幕，用于视频烧字幕。                                                                     |
| `vtt`              | `.vtt`      | WebVTT 字幕，用于 HTML 视频播放器。                                                               |
| `raw-json`         | `.raw.json` | 调试用，或当你需要 canonical schema 没暴露的豆包内部字段时。                                      |

### `json` schema（`bytedance-asr-cli/v1`）

```json
{
  "schema": "bytedance-asr-cli/v1",
  "request_id": "8b0a-...",
  "model": {"name": "bigmodel", "resource_id": "volc.seedasr.auc"},
  "audio": {
    "filename": "meeting.m4a",
    "duration_ms": 125000,
    "format": "m4a"
  },
  "cost": {"cny_per_hour": 0.8, "cny": 0.0278},
  "transcript": {
    "text": "...全文...",
    "sentences": [
      {
        "start_ms": 0,
        "end_ms": 3450,
        "speaker": "1",
        "text": "你好我们今天来聊一下这个话题",
        "words": [
          {"start_ms": 0, "end_ms": 200, "text": "你"}
        ]
      }
    ]
  }
}
```

字段说明：
- `schema` —— 版本标签；破坏性变更时会升版。
- `audio.filename` —— 输入文件的 basename（本地路径或 URL 末段）。`resume` 时为 `null`。
- `audio.duration_ms` —— 来自豆包 `audio_info.duration`（毫秒）。静音音频时为 `null`。
- `cost.cny` —— `duration_ms / 3600000 × cny_per_hour`，保留 4 位小数。任一输入缺失时为 `null`。
- `transcript.sentences[].speaker` —— 豆包返回的原值（字符串）；未开启说话人分离时为 `null`。

## 工作原理

本地文件场景：

```
gc → upload → submit → poll → render → delete
```

1. **gc**：LIST `<key_prefix>bytedance-asr-cli-` 前缀，DELETE 超过 3 小时的对象。
2. **upload**：通过 V4 presigned PUT 上传到 `<key_prefix>bytedance-asr-cli-<YYYYMMDDHHMMSS>-<uuid>.<ext>`。
3. **submit**：用 3 小时有效期的 presigned GET URL 提交给豆包。
4. **poll**：轮询直到 `20000000`（成功）、`20000003`（静音）或硬失败。
5. **render**：按 `--format` 渲染结果。
6. **delete**：尽力删除本次上传的对象（失败仅记日志）。

HTTPS URL 场景：CLI 完全跳过 1、2、6 步 —— URL 是你的，桶不归我们管。

## 对象生命周期

TOS **不**原生支持 sub-day 对象 TTL（lifecycle 最小粒度按天，无单 PUT 过期 header —— 已对照官方 Python SDK 验证）。本 CLI 用三层方案兜底：

1. **L1 即时删除**：每次 transcribe 退出（成功或失败）都立即删除本次上传。
2. **L2 lazy GC**：每次 transcribe 之前清理 L1 漏掉的（CLI 中途被 kill、网络抖动等遗留物）。
3. **L3 可选桶 lifecycle**：用户可在 TOS 控制台对 `bytedance-asr-cli-` 前缀配 `Days=1` lifecycle 作最终兜底，适合 CLI 调用频率低的场景。

Lazy GC 在 `key_prefix` 为空时**也安全**：LIST 范围限定为 `<key_prefix>bytedance-asr-cli-`，DELETE 仅在 basename 匹配 `bytedance-asr-cli-<14 位时间戳>-<uuid>.<ext>` 时才执行。物理上不可能动到桶内其他文件。

## 日志

所有运行事件都写入 **stderr**，统一带 `[bytedance-asr]` 前缀：

```
[bytedance-asr] transcribe start: audio='meeting.m4a' no_speakers=False format=json timeout=600s
[bytedance-asr] gc: prefix='bytedance-asr-cli-' kept=0 expired=0 ttl=10800s
[bytedance-asr] upload start: bucket=my-bkt region=cn-hongkong object=bytedance-asr-cli-...m4a size=1234567B content_type=audio/mp4
[bytedance-asr] upload OK: object=... elapsed=4.2s
[bytedance-asr] submit: fmt=m4a speakers=True
[bytedance-asr] submitted: request_id=8b0a-...        ← 出问题时 grep 这行
[bytedance-asr] poll: state=in_progress request_id=8b0a-... elapsed=6s
[bytedance-asr] done: request_id=8b0a-... elapsed=58.3s chars=1842 utterances=27 audio_duration=125000ms cost=0.0278CNY @0.8CNY/h
[bytedance-asr] wrote output: /cwd/.bytedance-asr/8b0a-....json (3120 chars)
[bytedance-asr] deleted: object=bytedance-asr-cli-...m4a
```

失败日志总是带 `stage=` 与 `request_id=`：

```
[bytedance-asr] FAILED stage=poll request_id=8b0a-... error=timeout after 600s wall-clock
[bytedance-asr] server-side task may still be running; resume with: bytedance-asr resume 8b0a-...
```

恢复规则：`stage=poll` → `bytedance-asr resume <id>`；`stage=upload` 或 `stage=submit` → 重新跑 `transcribe`（任务从未到达服务端）。

## 退出码

| 退出码 | 含义                                                                       |
| ------ | -------------------------------------------------------------------------- |
| `0`    | 成功                                                                       |
| `1`    | `status` 报告不健康                                                        |
| `2`    | 用法错误（路径错、未知格式、配置错）                                       |
| `3`    | upload / submit / poll / gc 阶段的 AsrError（看 stderr 的 `stage=` 字段）  |

## 子命令

| 命令                                  | 用途                                                       |
| ------------------------------------- | ---------------------------------------------------------- |
| `bytedance-asr init`                  | 在 `~/.bytedance_asr_cli/config.toml` 写出配置模板         |
| `bytedance-asr status`                | 校验配置 + 探活豆包鉴权                                    |
| `bytedance-asr transcribe <audio>`    | 上传（本地文件时）+ 转写                                   |
| `bytedance-asr resume <request_id>`   | 对已 submit 的任务继续 poll                                |
| `bytedance-asr gc`                    | 手动清理 3h 之前本 CLI 上传的对象                          |

跑 `bytedance-asr <command> --help` 看完整 flag 参考。

## 项目结构

```
bytedance_asr_cli/
├── pyproject.toml
├── README.md                  # 本文件
├── src/bytedance_asr/
│   ├── cli.py                 # 子命令路由 + flag 解析
│   ├── config.py              # TOML 加载，~/.bytedance_asr_cli/config.toml
│   ├── api.py                 # 豆包 submit / poll / auth_probe
│   ├── tos.py                 # V4 presign / upload / list / delete / gc
│   ├── formatters.py          # 5 种输出格式渲染
│   ├── log.py                 # stderr [bytedance-asr] 日志 helper
│   └── __main__.py
├── tests/                     # pytest，无网络调用（所有 I/O 走 monkeypatch）
└── skill/                     # 配套 Claude Code skill
    ├── SKILL.md
    └── rules/
        ├── install.md         # 控制台分步引导（中英双语）
        └── security.md        # 音频与转写结果的安全使用建议
```

## 开发

```bash
python -m venv venv
./venv/Scripts/python -m pip install -e ".[dev]"
./venv/Scripts/python -m pytest tests/ -v
```

测试全部是纯逻辑 + monkeypatch 模拟 I/O —— 不打真实网络，不需要真实 config 文件。

## 参考链接

- [豆包 Seed-ASR 2.0 API 文档](https://www.volcengine.com/docs/6561/1354868)
- [火山引擎语音控制台（新版）](https://console.volcengine.com/speech/new/) —— **不是** `/speech/app`
- [火山引擎 TOS 控制台](https://console.volcengine.com/tos)
- [火山引擎 IAM 控制台](https://console.volcengine.com/iam/usermanage)
