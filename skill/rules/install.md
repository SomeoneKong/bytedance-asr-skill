---
name: bytedance-asr-install
description: |
  Install the bytedance-asr CLI and configure the 5 required Volcengine config values (Doubao API key + IAM access key pair + TOS bucket + TOS region) plus 3 optional ones (key_prefix / gc.enabled / pricing.cny_per_hour). Bilingual (中英) step-by-step walkthrough that bakes in the URL / permission blacklists future Claude sessions tend to hallucinate.
---

# bytedance-asr — install + configure

The CLI lives at `~/.bytedance_asr_cli/` (a venv plus a `config.toml`). All commands in this skill assume that path.

## 1. Install the CLI

The CLI is a small Python package (only depends on `requests`). Install in an isolated venv at `~/.bytedance_asr_cli/`.

```bash
# create venv + install (one-time)
python -m venv ~/.bytedance_asr_cli/venv
~/.bytedance_asr_cli/venv/Scripts/python -m pip install --upgrade pip
~/.bytedance_asr_cli/venv/Scripts/python -m pip install -e <path-to-bytedance_asr_cli-repo>
# verify
~/.bytedance_asr_cli/venv/Scripts/bytedance-asr --version
```

> On Linux/macOS the binary path is `~/.bytedance_asr_cli/venv/bin/bytedance-asr` — this skill examples use the Windows `Scripts/` form.

## 2. Generate the config template

```bash
~/.bytedance_asr_cli/venv/Scripts/bytedance-asr init
```

This writes `~/.bytedance_asr_cli/config.toml` with the 5 required fields. Now fill them in by following the 3 console walkthroughs below.

```toml
[credentials]
api_key = ""              # Step 1 — Doubao API Key (UUID)
access_key_id = ""        # Step 2 — IAM AKLT...
secret_access_key = ""    # Step 2 — paired secret

[tos]
bucket = ""               # Step 3 — TOS bucket name
region = "cn-hongkong"    # Step 3 — must match bucket region
key_prefix = ""           # optional sub-path; "" = bucket root
                          # actual object: <key_prefix>bytedance-asr-cli-<ts>-<uuid>.<ext>

[gc]
enabled = true            # lazy GC before each transcribe (3h TTL); set false to disable

[pricing]
cny_per_hour = 0.8        # used by the cost line in done log AND `cost.cny` in --format json output
```

---

## 3. Console walkthroughs (do not skip — these save 1-2 hours of doc-hunting)

### Step 1: Doubao ASR API Key

**中文：**

⚠️ **正确地址是 `/speech/new/`（新版控制台），不是 `/speech/app`（旧版，认证方式完全不同）**

1. 打开 https://console.volcengine.com/speech/new/（确认进入的是新版「豆包语音」控制台）
2. 左侧菜单 →「语音识别」
3. 点击「开通模型」，开通「录音文件识别 2.0」
4. 点击页面右上角「API 调用」
5. 在 Step 1「获取 API Key」中，点击创建 API Key
6. 复制生成的 UUID 格式 Key（如 `57e620a4-179c-4b3d-bd8d-990bd1f9a1e2`）

**English:**

⚠️ **CORRECT URL is `/speech/new/` (new console), NOT `/speech/app` (old console, completely different auth method)**

1. Open https://console.volcengine.com/speech/new/ (make sure you are in the NEW "Doubao Speech" console)
2. Left sidebar → "Speech Recognition"
3. Click "Activate Model", activate "Audio File Recognition 2.0"
4. Click the "API Call" button at the top-right of the page
5. In Step 1 "Get API Key", click to create an API Key
6. Copy the generated UUID-format key (e.g. `57e620a4-179c-4b3d-bd8d-990bd1f9a1e2`)

```toml
[credentials]
api_key = "57e620a4-179c-4b3d-bd8d-990bd1f9a1e2"
```

### Step 2: IAM Access Key (for TOS uploads)

**中文：**

⚠️ **不要添加 `TOSFullAccess` 等 IAM 权限策略！** 权限将在 Step 3 通过 TOS 桶策略配置（最小权限，仅单桶读写）。

1. 打开 https://console.volcengine.com/iam/usermanage
2. 点「新建用户」，填写用户名（如 `bytedance-asr`）
3. 访问方式确保勾选「编程访问」和「允许用户管理自己的 API 密钥」，其他选项保持默认即可
4. 点击确定，创建成功后页面会显示 Access Key ID（以 `AKLT` 开头）和 Secret Access Key，**复制保存**——Secret 只会展示一次
5. 这一步**不需要添加任何 IAM 权限策略**，权限将在 Step 3 通过 TOS 桶策略授予

> 提示：如需再次查看密钥，进入用户列表 → 点击子用户名 → 切换到「密钥」tab。Secret Access Key 之后无法重新查看，只能新建。

**English:**

⚠️ **DO NOT add `TOSFullAccess` or any IAM policy.** Access will be granted via TOS bucket policy in Step 3 (least privilege, single bucket read/write only).

1. Open https://console.volcengine.com/iam/usermanage
2. Click "Create User", enter username (e.g. `bytedance-asr`)
3. Make sure "Programmatic Access" and "Allow user to manage own API keys" are checked. Leave all other options as default.
4. Click confirm. The success page shows the Access Key ID (starts with `AKLT`) and the Secret Access Key — **copy both**. The Secret is shown only once.
5. **No IAM permission policies needed here** — access will be granted via TOS bucket policy in Step 3.

> Tip: To view the Access Key ID again, go to the user list → click the sub-user name → switch to the "Keys" tab. The Secret Access Key cannot be viewed again — create a new key pair if you lose it.

```toml
[credentials]
access_key_id = "AKLTxxxxxxxx..."
secret_access_key = "xxxxxxxx..."
```

### Step 3: TOS bucket (for audio upload)

The Doubao API requires audio via URL. The CLI uploads to the user's own TOS bucket via presigned URL — audio stays inside Volcengine, no third-party services touched.

**中文：**

1. 打开 https://console.volcengine.com/tos
2. 首次进入会看到「开通对象存储」引导页，点击确认开通
3. 开通后如果页面没有自动跳转到管理控制台，请手动重新访问 https://console.volcengine.com/tos
4. 在左侧菜单栏找到「桶列表」。如果看不到已创建的桶，检查页面顶部的项目选择器，切换到创建桶时所用的项目
5. 点击「创建桶」，输入桶名称，**根据服务器位置选择区域**（见下方表格）
6. 创建完成后，点击桶名称进入桶控制面板
7. 左侧导航栏 →「权限管理」→「存储桶授权策略管理」→「创建策略」
8. 选择「文件夹读写」模板 → 下一步 → 授权用户选择「当前主账号」→ 资源范围选择「所有对象」→ 确定
9. 回到桶列表，复制桶名称

**English:**

1. Open https://console.volcengine.com/tos
2. First-time users will see an "Activate Object Storage" page — click to activate
3. If the page does not auto-redirect after activation, manually re-visit https://console.volcengine.com/tos
4. In the left sidebar, find "Bucket List". If you don't see your bucket, check the project selector at the top
5. Click "Create Bucket", enter a bucket name and choose region based on server location (see table below)
6. After creation, click the bucket name to enter the bucket dashboard
7. Left sidebar → "Permission Management" → "Bucket Authorization Policy" → "Create Policy"
8. Select "Folder Read/Write" template → Next → Authorized user: "Current main account" → Resource scope: "All objects" → Confirm
9. Go back to the bucket list, copy the bucket name

**Region selection / 区域选择：**

| Server location / 服务器位置        | Recommended TOS region                        | `region` value     |
| ----------------------------------- | --------------------------------------------- | ------------------ |
| China mainland / 中国内地           | cn-beijing, cn-shanghai, cn-guangzhou         | `cn-beijing`       |
| Hong Kong / 香港                    | cn-hongkong                                   | `cn-hongkong`      |
| Southeast Asia / 东南亚             | ap-southeast-1 (Singapore)                    | `ap-southeast-1`   |
| US / EU / other overseas / 其它海外 | any overseas region (e.g. cn-hongkong)        | `cn-hongkong`      |

> **Important / 重要**: For servers **outside China mainland**, use an overseas region. `cn-beijing` / `cn-shanghai` cross-border = ~15 KB/s, the upload step will dominate the entire transcription latency.

```toml
[tos]
bucket = "your-bucket-name"
region = "cn-hongkong"
```

---

## 4. Verify

```bash
~/.bytedance_asr_cli/venv/Scripts/bytedance-asr status
```

Healthy output (everything on stderr, prefixed `[bytedance-asr]`):

```
[bytedance-asr] version=0.1.0 config=C:\Users\<you>\.bytedance_asr_cli\config.toml
[bytedance-asr] bucket=<your-bucket> region=cn-hongkong prefix='' gc_enabled=True rate=0.8CNY/h
[bytedance-asr] status: OK API reachable (probe: <code> <message>)
```

The probe sends a `query` for a non-existent request_id, so the response code will not be `20000000` — what we are checking is that the API responded with **any** `X-Api-Status-Code` header, which proves the api_key + resource_id were accepted. A `status: FAIL` line here points to a credential problem, not a CLI bug.

## Summary table — what each field controls / 字段速查

| Field                          | Required | Default       | Source / purpose                                                          |
| ------------------------------ | -------- | ------------- | ------------------------------------------------------------------------- |
| `credentials.api_key`          | yes      | —             | NEW Speech console (`/speech/new/`) — UUID                                |
| `credentials.access_key_id`    | yes      | —             | IAM sub-user — starts with `AKLT`                                         |
| `credentials.secret_access_key`| yes      | —             | IAM sub-user — paired with the access_key_id                              |
| `tos.bucket`                   | yes      | —             | TOS console — the bucket name                                             |
| `tos.region`                   | yes      | —             | TOS region code, **must match where the bucket lives**                    |
| `tos.key_prefix`               | no       | `""`          | Optional sub-path. Final object name is `<key_prefix>bytedance-asr-cli-…` |
| `gc.enabled`                   | no       | `true`        | Lazy GC before each transcribe (3h TTL on CLI-uploaded objects only)      |
| `pricing.cny_per_hour`         | no       | `0.8`         | CNY per audio-hour, used to print the cost line in done logs              |
