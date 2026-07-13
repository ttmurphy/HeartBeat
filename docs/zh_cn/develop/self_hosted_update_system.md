# MaaXTXL 接入自建版本管理系统

本文说明如何把 MaaXTXL 接入以下自建服务：

- `xtxl-update-backend`：版本、平台包、增量包、更新检查和下载地址分发。
- `xtxl-license-service`：上传令牌校验、CDKey 生成和下载授权。
- 阿里云 OSS：保存正式发布包和后端生成的增量包。

本文基于当前 MaaXTXL、MFAAvalonia、`xtxl-update-backend` 和 `xtxl-license-service` 的实际代码整理，不假设官方 MirrorChyan 服务可用。

## 1. 结论

MaaXTXL 已包含 MirrorChyan 接入模板，但目前不能通过“取消注释”直接连接自建服务，原因有两个：

1. MaaXTXL 发布工作流中的 `MirrorChyan/uploading-action` 和 `MirrorChyan/release-note-action` 把上传地址固定为 `https://mirrorchyan.com/api`。
2. 当前下载使用的 MFAAvalonia 在 `VersionChecker.cs` 中同样把客户端更新地址固定为 `https://mirrorchyan.com/api`。

因此推荐按以下方式接入：

1. 服务端使用固定资源 ID `MaaXTXL` 创建更新资源和 CDKey。
2. MaaXTXL 仓库使用自己的上传脚本调用自建更新服务，不直接启用官方 MirrorChyan Actions。
3. 维护一个 MFAAvalonia 小型分支，把更新 API 地址改为自建域名；MaaXTXL 构建时下载该分支的发行包。
4. 在 `interface.json` 中启用 `mirrorchyan_rid` 和多平台更新。

接入完成后的调用链如下：

```mermaid
flowchart LR
    Tag["推送 MaaXTXL 版本标签"] --> Build["GitHub Actions 构建各平台 ZIP"]
    Build --> Release["创建 GitHub Release"]
    Release --> Upload["仓库内上传脚本"]
    Upload --> API["xtxl-update-backend"]
    Upload --> OSS["阿里云 OSS"]
    API --> MySQL["MySQL 版本记录"]
    API --> Redis["Redis 处理状态与临时下载地址"]
    API --> License["xtxl-license-service"]
    Client["MFAAvalonia 客户端"] -->|"版本、CDKey、平台"| API
    API -->|"更新信息与临时 URL"| Client
    Client -->|"下载正式包或增量包"| OSS
```

## 2. 当前 MaaXTXL 项目状态

### 2.1 已具备的能力

- `.github/workflows/install.yml` 已能构建 Windows、macOS、Linux 和 Android 包。
- `tools/install.py` 会把发布标签写入发行包根目录的 `interface.json`：

    ```python
    interface["version"] = version
    ```

- GitHub Release 的文件名格式为：

    ```text
    MaaXTXL-<os>-<arch>-<tag>.zip
    ```

- `assets/interface.json` 已保留以下配置模板：

    ```jsonc
    // "mirrorchyan_rid": "MaaXTXL",
    // "mirrorchyan_multiplatform": true,
    ```

- MFAAvalonia 已经实现更新源选择、CDKey 输入、版本比较、SHA-256 校验、全量更新和增量更新。

### 2.2 当前不能直接使用的部分

- `.github/workflows/mirrorchyan_release.yml` 仍使用 `MaaXXX`、`MaaXYZ` 模板值，并且作业条件是 `if: false`。
- `.github/workflows/mirrorchyan_release_note.yml` 同样处于禁用状态。
- `.github/workflows/install.yml` 中触发 MirrorChyan 上传的步骤也是 `if: false`。
- 官方 Actions 和 MFAAvalonia 客户端均使用官方固定域名，不能通过 GitHub Secret 切换到自建域名。

## 3. 统一标识和版本约定

以下值必须在服务端、CI、客户端和 CDKey 中完全一致，包括大小写。

| 项目          | 建议值              | 说明                                                                |
| ------------- | ------------------- | ------------------------------------------------------------------- |
| 资源 ID       | `MaaXTXL`           | 对应接口路径中的 `:rid`、`interface.json` 和 CDKey 的 `resource_id` |
| 稳定通道      | `stable`            | 正式版本，例如 `v1.2.0`                                             |
| 测试通道      | `beta`              | 测试版本，例如 `v1.3.0-beta.1`                                      |
| 开发通道      | `alpha`             | 内部或早期版本                                                      |
| Windows x64   | `windows` / `amd64` | 后端也接受 `win` / `x86_64` 别名                                    |
| Windows ARM64 | `windows` / `arm64` | 后端也接受 `win` / `aarch64` 别名                                   |
| macOS         | `darwin`            | 后端也接受 `macos`、`mac`、`osx`                                    |
| Linux         | `linux`             | x64 使用 `amd64`，ARM64 使用 `arm64`                                |

建议所有正式版本都使用 Git 标签作为版本名，例如 `v1.2.0`。同一个资源下不要在不同通道重复使用同一个版本名。

## 4. 服务端一次性初始化

以下示例假设公开更新域名为：

```text
https://update.example.com
```

实际部署时替换为真实 HTTPS 域名。客户端只访问公开域名，不应直接访问容器端口 `9999`。

### 4.1 健康检查

```bash
curl -fsS https://update.example.com/health
```

预期输出：

```text
OK
```

### 4.2 创建 MaaXTXL 资源

资源只创建一次：

```bash
curl -X POST https://update.example.com/resources \
  -H "Content-Type: application/json" \
  -d '{
    "id": "MaaXTXL",
    "name": "MaaXTXL",
    "description": "MaaXTXL multi-platform release",
    "update_type": "incremental"
  }'
```

`update_type` 可选：

- `incremental`：每次仍上传完整 ZIP，由后端异步生成差异信息和增量包。适合正式接入。
- `full`：客户端始终下载完整 ZIP，流程更简单，但流量更高。

当前后端没有公开的资源类型修改接口，创建前应确认选择。生产环境推荐先在测试资源上验证增量更新，再创建正式资源。

> 安全提示：当前 `POST /resources` 的实际代码没有上传令牌中间件。创建资源后，建议在反向代理中限制该路径只允许服务器本机或管理员 IP 访问。

### 4.3 生成测试 CDKey

授权管理服务仅绑定服务器回环地址时，先建立 SSH 隧道：

```bash
ssh -L 8080:127.0.0.1:8080 root@服务器地址
```

然后访问：

```text
http://127.0.0.1:8080/admin-ui
```

使用服务器 `.env` 中的 `ADMIN_TOKEN` 登录，生成 `resource_id` 为 `MaaXTXL` 的 CDKey。

也可以调用接口：

```bash
curl -X POST http://127.0.0.1:8080/admin/licenses/generate \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "count": 5,
    "resource_id": "MaaXTXL",
    "valid_days": 365,
    "remark": "MaaXTXL 联调"
  }'
```

`ADMIN_TOKEN` 和 `UPLOADER_TOKEN` 不能写入客户端或提交到仓库。

## 5. 客户端接入

### 5.1 启用 MaaXTXL 的资源标识

修改 `assets/interface.json`：

```jsonc
"github": "https://github.com/lad-coder/MaaXTXL",
"version": "1.0.0",
"mirrorchyan_rid": "MaaXTXL",
"mirrorchyan_multiplatform": true,
```

其中源码里的 `version` 只是开发默认值。正式发行包仍由 `tools/install.py` 写入实际标签。

### 5.2 为什么必须修改 MFAAvalonia

当前 MFAAvalonia 的更新请求在 `MFAAvalonia/Helper/VersionChecker.cs` 中直接构造：

```text
https://mirrorchyan.com/api/resources/{rid}/latest
```

Project Interface 没有配置更新 API 域名的标准字段，所以仅设置 `mirrorchyan_rid` 后，客户端仍会访问官方服务。

推荐维护一个 MFAAvalonia 分支，例如：

```text
https://github.com/lad-coder/MFAAvalonia
```

最小改动是在该分支中集中定义自建 API 地址，并把 `VersionChecker.cs` 的请求改为：

```csharp
public const string UpdateApiBase = "https://update.example.com";

var releaseUrl = isUI
    ? $"{UpdateApiBase}/resources/{resId}/latest?..."
    : $"{UpdateApiBase}/resources/{resId}/latest?...";
```

不要保留官方路径中的 `/api`，因为当前 `xtxl-update-backend` 的实际路由是：

```text
/resources/{rid}/latest
```

如果反向代理专门配置了 `/api/*` 前缀剥离，也可以继续使用 `/api/resources/...`，但客户端、CI 和反向代理必须保持一致。

完成 MFAAvalonia 分支发布后，修改 MaaXTXL 的 `.github/workflows/install.yml`：

```yaml
- name: Download MFAAvalonia
  if: matrix.os != 'android'
  id: download_mfa
  uses: robinraju/release-downloader@v1
  with:
      repository: lad-coder/MFAAvalonia
      fileName: "MFAAvalonia-*-${{ (matrix.os == 'win' && 'win') || (matrix.os == 'macos' && 'osx') || (matrix.os == 'linux' && 'linux') }}-${{ (matrix.arch == 'x86_64' && 'x64') || (matrix.arch == 'aarch64' && 'arm64') }}*"
      latest: ${{ env.MFAA_VERSION == '' }}
      tag: ${{ env.MFAA_VERSION }}
      out-file-path: "MFA"
      extract: true
```

建议固定 `MFAA_VERSION`，避免上游或分支发布新版本后未经测试自动进入 MaaXTXL 正式包。

### 5.3 客户端使用流程

完成上述改造后，用户在 MFAAvalonia 中：

1. 打开“设置”。
2. 进入“更新设置”。
3. 将更新源选择为 MirrorChyan 对应选项。
4. 输入为 `MaaXTXL` 生成的 CDKey。
5. 执行检查更新。

客户端会发送类似请求：

```http
GET /resources/MaaXTXL/latest
    ?current_version=v1.0.0
    &os=win
    &arch=x86_64
    &channel=stable
    &cdk=XTXL-XXXX-XXXX-XXXX
    &user_agent=MFA
```

后端会把 `win/x86_64` 规范化为 `windows/amd64`。

## 6. CI 发布接入

### 6.1 不直接使用官方上传 Actions

以下 Actions 当前都把域名固定为官方服务，不能通过输入参数切换：

- `MirrorChyan/uploading-action@v1`
- `MirrorChyan/release-note-action@v1`

因此不要直接把现有工作流的 `if: false` 改为 `true`。推荐在 MaaXTXL 仓库添加自己的 `tools/publish_update.py`，并由 `install.yml` 在 GitHub Release 创建完成后调用。

### 6.2 GitHub Secrets

在 MaaXTXL 仓库配置：

| Secret                 | 内容                                |
| ---------------------- | ----------------------------------- |
| `XTXL_UPDATE_BASE_URL` | `https://update.example.com`        |
| `XTXL_UPLOAD_TOKEN`    | 服务端 `.env` 中的 `UPLOADER_TOKEN` |

不要把以下内容放入该工作流：

- `ADMIN_TOKEN`
- OSS SecretKey
- 用户 CDKey

更新后端返回的 OSS 上传策略已经包含短期签名，CI 不需要长期 OSS 密钥。

### 6.3 上传脚本应完成的步骤

`tools/publish_update.py` 建议接受以下参数：

```text
--base-url
--token
--rid MaaXTXL
--version v1.2.0
--channel stable
--os win
--arch x86_64
--file MaaXTXL-win-x86_64-v1.2.0.zip
--release-note CHANGES.md
```

脚本按顺序执行：

1. 请求上传策略：

    ```http
    POST /resources/MaaXTXL/versions/
    Authorization: <UPLOADER_TOKEN>
    Content-Type: application/json

    {
      "name": "v1.2.0",
      "os": "win",
      "arch": "x86_64",
      "channel": "stable",
      "filename": "MaaXTXL-win-x86_64-v1.2.0.zip"
    }
    ```

    `Authorization` 的值是原始 `UPLOADER_TOKEN`，不要添加 `Bearer ` 前缀。

2. 从响应 `data` 读取：

    ```text
    host
    key
    access_key
    policy
    signature
    ```

3. 使用 multipart/form-data 把 ZIP 上传到 OSS：

    ```text
    key
    OSSAccessKeyId
    policy
    Signature
    success_action_status=200
    file
    ```

4. 通知更新后端：

    ```http
    POST /resources/MaaXTXL/versions/callback
    Authorization: <UPLOADER_TOKEN>
    Content-Type: application/json

    {
      "name": "v1.2.0",
      "os": "win",
      "arch": "x86_64",
      "channel": "stable",
      "key": "OSS 返回的 key"
    }
    ```

5. 读取 `data.status_key`，轮询：

    ```http
    GET /resources/MaaXTXL/versions/status?key=<status_key>
    Authorization: <UPLOADER_TOKEN>
    ```

    状态值：

    | 值  | 含义               |
    | --- | ------------------ |
    | `1` | 处理中             |
    | `2` | 完成               |
    | `3` | 失败               |
    | `4` | 状态不存在或已过期 |

6. 所有平台上传成功后更新版本说明：

    ```http
    PUT /resources/MaaXTXL/versions/release-note
    Authorization: <UPLOADER_TOKEN>
    Content-Type: application/json

    {
      "version_name": "v1.2.0",
      "channel": "stable",
      "content": "本版本更新说明"
    }
    ```

后端会把版本说明限制在 20,000 个 Unicode 字符以内。

### 6.4 推荐的 Actions 位置

推荐在现有 `.github/workflows/install.yml` 中新增 `publish_update` job，并设置：

```yaml
publish_update:
    if: ${{ needs.meta.outputs.is_release == 'true' }}
    needs: [meta, release]
    runs-on: ubuntu-latest
    strategy:
        fail-fast: false
        matrix:
            os: [win, macos, linux]
            arch: [aarch64, x86_64]
```

每个矩阵任务从当前 GitHub Release 下载对应 ZIP，然后调用 `tools/publish_update.py`。

建议第一阶段暂不上传 Android 包，因为当前 MirrorChyan 模板本身也只覆盖 Windows、macOS 和 Linux。确认 Android 客户端的更新入口和包替换策略后再加入 `android/arm64`。

## 7. 手工发布联调

在 CI 自动化前，至少手工上传一个 Windows x64 包验证完整链路。

### 7.1 准备发行包

```text
MaaXTXL-win-x86_64-v1.0.0.zip
```

ZIP 解压后应直接看到 `interface.json`、程序文件、`resource/`、`agent/` 等内容，不要在 ZIP 外层额外套一层同名目录。

### 7.2 无 CDKey检查版本

```bash
curl "https://update.example.com/resources/MaaXTXL/latest?current_version=v0.0.0&os=win&arch=x86_64&channel=stable&user_agent=MFA"
```

无 CDKey 时可以获得最新版本号和版本说明，但不会返回可下载 URL。

### 7.3 带 CDKey检查版本

```bash
curl "https://update.example.com/resources/MaaXTXL/latest?current_version=v0.0.0&os=win&arch=x86_64&channel=stable&cdk=XTXL-XXXX-XXXX-XXXX&user_agent=MFA"
```

预期 `data` 至少包含：

```json
{
    "version_name": "v1.0.0",
    "url": "https://...",
    "sha256": "...",
    "filesize": 123456,
    "update_type": "full",
    "release_note": "...",
    "cdk_expired_time": 1798761600
}
```

首个版本即使资源类型为 `incremental`，也会以全量包形式提供；存在可比较的旧版本后才会生成增量更新。

## 8. 验收清单

### 服务端

- [ ] `https://update.example.com/health` 返回 `OK`。
- [ ] `MaaXTXL` 资源已创建，且只创建一次。
- [ ] MySQL、Redis、license-service 和 update-backend 均持续运行，没有重启循环。
- [ ] OSS Bucket、RAM 权限、回源域名和 CDN 域名可用。
- [ ] 反向代理正确转发 `/resources/*` 和 `/health`。
- [ ] `POST /resources` 已限制管理员来源。

### CI

- [ ] GitHub Release 文件名与上传矩阵匹配。
- [ ] `XTXL_UPDATE_BASE_URL` 和 `XTXL_UPLOAD_TOKEN` 已配置。
- [ ] 上传脚本会检查每一步 HTTP 状态码和业务 `code`。
- [ ] 上传脚本会等待状态 `2`，遇到 `3` 或 `4` 时让工作流失败。
- [ ] 上传失败时不会继续发布版本说明或宣告成功。

### 客户端

- [ ] 使用自建 API 的 MFAAvalonia 分支，而不是官方未修改二进制。
- [ ] `interface.json` 中的 `mirrorchyan_rid` 为 `MaaXTXL`。
- [ ] `mirrorchyan_multiplatform` 为 `true`。
- [ ] 发行包中的 `interface.json` 版本与 Git 标签一致。
- [ ] 无 CDKey可以检查版本，但不能取得下载地址。
- [ ] 正确 CDKey可以下载，错误、过期、禁用和资源不匹配的 CDKey均被拒绝。
- [ ] 下载完成后通过 SHA-256 校验，并能成功重启到新版本。

## 9. 推荐实施顺序

1. 创建测试资源，例如 `MaaXTXL-Test`，先使用 `full` 模式。
2. 手工上传 Windows x64 包，验证服务端、OSS 和 CDKey。
3. 建立 MFAAvalonia 分支并切换 API 地址。
4. 在 MaaXTXL 中启用 `mirrorchyan_rid`，构建一个测试发行包。
5. 验证客户端检查、下载、替换和重启。
6. 实现仓库内 `tools/publish_update.py` 和 CI 上传 job。
7. 使用两个连续版本验证增量更新。
8. 创建正式 `MaaXTXL` 资源并逐步开放其他平台。

采用该顺序可以把服务端上传问题、客户端兼容问题和增量更新问题分开验证，避免在第一次正式发布时同时排查多个环节。
