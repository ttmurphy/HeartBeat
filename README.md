# MaaXTXL

基于 [MaaFramework](https://github.com/MaaXYZ/MaaFramework) 的 720×1280 游戏自动化项目，提供登录、自动刷体力和广告奖励流程。项目使用 Pipeline v2 组织界面状态，复杂事件由 Python Agent 处理。

Windows 发布包通过 `MaaXTXL.exe` 启动，内置 Python 3.12、MaaFw 和 NumPy，无需用户额外安装 Python。UI 会从当前仓库的 [Releases](https://github.com/lad-coder/MaaXTXL/releases) 检查资源更新。

启动程序会通过 `MuMuManager.exe` 读取正在运行的 MuMu 实例与 ADB 端口映射，并对监听中的实例执行 `adb connect`。对于被 MaaToolkit 误判为 Androws 的 MuMuPlayer v5+ 已保存设备，启动器会自动修正为 MuMu 原生 IPC 截图配置；若设备列表仍为空，可查看程序目录下的 `adb-launcher.log`。

## 功能

- **登录**：校验当前区服，必要时滚动选择配置区服，登录后自动关闭弹窗并进入刷体力流程。
- **自动刷体力**：自动设置可用最高倍率，持续监听体力和随机广告，处理贴纸、约会、抉择及寻找宝藏事件，体力归零后停止。
- **看广告**：读取免费体力剩余次数，循环获取体力、等待广告结束并领取奖励。
- **抉择题库**：未知题目会自动写入 `agent/choice/questions.json`，填写 `correct_answer` 后即可继续自动选择。

## 项目结构

```text
assets/interface.json              UI 任务与区服配置
assets/resource/pipeline/          Pipeline v2 工作流
assets/resource/image/             模板与绿幕素材
agent/choice/                       抉择题库与识别动作
agent/stamina/                      体力倍率逻辑
agent/treasure/                     宝藏事件算法
agent/common/                       广告等公共 Agent 能力
```

## 使用方式

1. 使用 MaaFramework 兼容客户端加载本项目的 `assets` 目录。
2. 选择设备和资源版本，并确保画面按短边 720 像素缩放。
3. 运行“登录”“自动刷体力”或“看广告”任务。
4. “登录”任务需要填写不含空格的完整区服名称。

源码调试时，客户端会从 `assets/` 通过 `python ../agent/main.py` 自动启动 Agent；打包脚本会将发布包配置改为根目录下的 `python ./agent/main.py`。手动调试时，socket ID 由 MaaFramework 宿主提供：

```powershell
python agent/main.py <socket_id>
```

## 开发与验证

建议使用 Node.js 22 和当前 Python 3 环境。提交 Pipeline、Interface 或 Agent 修改前运行：

```powershell
npm ci
python -m compileall -q agent
npx @nekosu/maa-tools check
python tools/validate_schema.py --schema-dir deps/tools --resource-dirs assets/resource --exclude-dirs assets/resource/announcement --interface-files assets/interface.json
git diff --check
```

所有 ROI、点击和滑动坐标均以 720×1280 为基准。新增 Python 代码应包含简洁注释或 docstring；Pipeline JSON 保持严格 JSON，复杂流程说明放在同目录 Markdown 文件中。

## 鸣谢

本项目由 [MaaFramework](https://github.com/MaaXYZ/MaaFramework) 驱动。
