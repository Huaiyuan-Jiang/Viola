# wc：最小样例插件

数一个文本文件有多少行、多少个字。它是给写插件的人照抄的，不是真能力，所以 `plugin.json` 的 `evidence` 写的是「样例，不对应真实问题」。

## 它演示了什么

- `plugin.json` 五个字段，一个都不能少。`usage` 以 `python {kit}/tool.py 名字` 开头。
- `main.py` 只有一个 `run(args, ctx)`，只用标准库。
- 返回一段文字，或者（文字，退出码）。参数不对、文件不存在、路径跑到工作目录外面，都用一句人话说清原因和下一步。
- 用 `ctx['work']` 找文件，不用进程当前目录。用 `ctx['emit']` 往这件活的记录里记一条事件，界面的时间线会显示。
- `test_main.py` 不花额度。里面有一条给坏输入的测试，名字带 `bad`。测试用相对引用 `from .main import run`。

## 怎么试

在软件根目录里（有 `core/` 和 `plugins/` 的那一层）：

    python -B -m unittest plugins.wc.test_main

项目的 `.creator/project.json` 里写 `"plugins": ["wc"]` 就启用。AI 在工作目录里敲：

    python .creator/kit/tool.py wc 稿子/旁白.txt

## 大小

`main.py` 17 行，`test_main.py` 30 行。
