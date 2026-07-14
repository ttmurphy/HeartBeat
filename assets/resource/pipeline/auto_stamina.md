# 自动刷体力 Pipeline 说明

MaaFramework 会将 `pipeline/` 下的 JSON 节点合并到同一命名空间，因此各事件文件可以直接引用核心文件中的公共节点。Pipeline 必须保持严格 JSON，不能添加 `//` 或块注释；复杂流程统一记录在本文档中。

## 核心流程

文件：`auto_stamina.json`

`AutoStaminaStart` 调用 `set_max_stamina_multiple` 动态设置当前页面允许的最大倍率。Agent 在 `[402,1109,49,50]` 读取 `X1/X2/...`，每次间隔 1–1.5 秒点击倍率按钮；数值停止变化或从较大值回绕到较小倍率时确定最大倍率。发生回绕后，Agent 会再次点击回已观测到的最大值，再由 `AutoStaminaBegin` 启动自动刷体力。`AutoStaminaEventMonitor` 是外层事件监听器，先检查随机广告，再用 `AutoStaminaActive` 快速确认仍在普通刷体力页面；只有体力栏消失时才继续检查贴纸、宝藏、抉择、约会、结算和体力耗尽状态，避免每帧执行整组事件识别。

- `AutoStaminaDepleted`：在 `[320,1232,75,28]` 将体力值作为整行识别；当前值为 `0`（兼容 OCR 结果 `O`、`〇`）时停止任务。
- `AutoStaminaActive`：使用相同窄 ROI 识别大于 `0` 的 `当前值/上限`；命中后直接返回外层监听下一轮，作为普通页面的快速路径。
- `AutoStaminaVisible`：使用相同窄 ROI 识别任意 `当前值/上限`，供贴纸和宝藏事件判断返回主页面。
- `AutoStaminaCloseAd`：在 `[484,29,236,325]` 以阈值 `0.78` 匹配 `close.png`；命中后在 `[142,1168,422,112]` 内随机点击。外层、贴纸、约会和宝藏完成路由均优先调用；倍率、宝藏和抉择 Agent 截图时也使用相同识别与点击区域，处理后重新截图。
- `EventSettlementPrompt`：在 `[218,1140,284,100]` OCR“点击空白区域继续”；命中后调用 `EventEnd`，若页面仍未关闭则外层监听会在下一轮再次处理。
- `EventEnd`：在 `[435,917,232,158]` 内随机点击，用于关闭事件结果页。

## 贴纸事件

文件：`auto_stamina_sticker.json`

命中 `StickerEventLogo` 后，优先点击单次收集按钮，否则点击倍数确认按钮。入口布局在 5 秒内未稳定时返回外层监听重试，不会终止整个任务。进入点击监听后，优先判断体力条是否恢复；若出现领取按钮则点击领取，否则调用 `EventEnd` 推进事件。

## 约会事件

文件：`auto_stamina_date.json`

外层监听直接在 `[185,984,366,187]` OCR“约会”按钮来判断约会事件，不再依赖容易受活动样式影响的顶部 Logo。入口命中后先 OCR 检查“一键约会”文字：文字存在时再判断未勾选或已勾选状态；文字不存在时直接点击“约会”。勾选状态模板识别失败时也会回退到按钮 OCR。点击后等待 3 秒，再调用 `EventEnd`。约会各阶段的超时限制均为 5 秒，并优先处理 `EventSettlementPrompt`；若页面已切换为约会纪念卡等完成状态，则超时恢复也会调用 `EventEnd` 关闭页面并返回外层监听，不再把单次识图超时升级为任务失败。

## 抉择事件

文件：`auto_stamina_choice.json`

先用三个绿幕模板确认题目和选项布局，再由独立的 `ChoiceEventHandle` 调用 `choice_event_handler`。布局在 5 秒内仍未稳定时返回外层监听重试，不再因一次识图超时终止整个任务。Agent 从 `agent/choice/questions.json` 查询题目并按答案文字匹配选项；只有未知题目或答案歧义导致处理动作失败时才进入 `ChoiceEventStopTask`，避免误选。

## 寻找宝藏事件

文件：`auto_stamina_treasure.json`

`treasure_event_handler` 负责 3×4 网格映射、奖励状态判断和动态高级奖励邻格搜索。高级、中级、低级的已获取和未获取共 6 张奖励模板已将 `#8ED8FF` 替换为 `#00FF00`，对应节点全部启用 `green_mask`。OCR 命中“点击空白区域继续”或体力条恢复时视为完成。完成路由会在体力条已出现时直接返回外层监听，否则调用 `EventEnd` 关闭结算页。

## 维护约定

- 所有坐标基于 720×1280。
- 新事件放入独立的 `auto_stamina_<feature>.json`。
- 跨文件节点名必须全局唯一。
- 公共识别或动作优先放在 `auto_stamina.json`，避免重复定义。
- JSON 中通过描述性节点名表达状态，算法细节写入对应 Agent 注释或本文档。
