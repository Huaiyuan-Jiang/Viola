---
name: ui4a
description: 用户要挑选、试算、填信息，或要看比较卡、计算图时用。要留着以后再用的存成项目画布。
---

# 生成交互界面

当用户需要选择、试算或填写信息时，用界面。单纯汇报结论、列文件或回答一个问题，用文字。

## 行内和画布

一次用完的界面放在回复里的 `ui4a/tsx` 围栏。先写 import，再写一个默认导出的 React 组件。流式输出时，先给出一块可以操作的内容，再补后面的 JSX。一个回复可以包含多块界面。

```ui4a/tsx
import { Button, Card } from "$ui4a/ui";
import { sendMessage } from "$ui4a/chat";
export default function Choice() {
  return <Card title="选分镜"><Button onClick={() => sendMessage("用分镜 A")}>选 A</Button></Card>;
}
```

需要以后再打开的界面存到 `.artifacts/canvases/<id>.ui4a.tsx`。从聊天里告诉用户画布名。画布可以相对导入产物目录内的 TSX、TS、JSX、JS、JSON 文件。最多导入 128 个模块，保持依赖单向。文件路径从 `.artifacts` 起算，例如 `canvases/notes.json`。每个文本文件上限 2 MB。

## 可用模块

- `$ui4a/ui` 提供 `Button`、`Field`、`Card`、`Badge`、`Tabs`、`Disclosure`。可键盘操作的按钮。带标签的输入框。带可选标题的卡片。状态标签。带方向键的选项卡。可折叠内容。
- `$ui4a/ui/katex` 提供 `LaTeX`、`MathBlock`。行内公式，传 value 字符串。独立公式块，传 value 字符串。
- `$ui4a/ui/charts` 提供 `ChartContainer`、`LineChart`、`AreaChart`、`BarChart`、`ComposedChart`、`PieChart`、`Line`、`Area`、`Bar`、`Pie`、`XAxis`、`YAxis`、`CartesianGrid`、`Tooltip`、`Legend`、`ReferenceLine`、`ReferenceDot`、`Cell`。自适应宽度，height 默认 240。
- `$ui4a/state` 提供 `usePersistedState`。usePersistedState(key, initial) 返回状态和更新函数，按项目和界面隔离。
- `$ui4a/fs` 提供 `readFile`、`writeFile`。readFile(path) 读取文本。writeFile(path, content) 须在用户点击或键盘提交时直接调用。
- `$ui4a/chat` 提供 `sendMessage`。sendMessage(text) 须在用户点击或键盘提交时直接调用。
- `$ui4a/action` 提供 `dispatchAction`。dispatchAction({ component, stateRefs, payload, noAI, execution, label }) 提交可审计操作。

React、React DOM、JSX runtime、Scheduler、lucide-react 和 @headlessui/react 随应用提供。使用静态模块名。界面运行时无法联网。

## 提交和隐私

按钮标签写清会发生什么，例如「把选择发给 AI」。把调用放在真实点击或提交回调里，并在等待期间禁用提交按钮。一次手势提交一次。

execution.type 可取 local、sendMessage 或 fs_write。sendMessage 的 payload.text 是要发送的文字。fs_write 的 payload.path 和 payload.content 指定要保存的文件。stateRefs 是动作所依据的状态。宿主补写 origin 和 gesture，只发送 modelVisible 为真的动作。

noAI 是需要排除的字段名或点路径列表，例如 ["contact.email"]。也可在嵌套字段用 visibility.noAI: true 排除该字段。宿主会在发给模型和写操作记录前删除这些字段。敏感信息应放在独立字段，避免拼进 payload.text、label 或其他可见字符串。

## 在窄窗口里使用

分镜卡可用网格，窄窗口切成一列。响度试算图用同一份状态计算曲线和结果，控件和坐标都标明单位。信息补充表单给每个字段配标签，留空的数字保留为空。

用 surface、fg、muted、accent 等语义颜色，图表用 series-1 到 series-6。检查亮色、暗色和窄窗口的文字对比度。容器宽度跟随可用空间，图表给定高度，操作须能用键盘完成。
