# beatcut：卡点混剪辅助工具

按歌词和镜数排拍，核对挑段单子和时间线。命令在本地运行，不联网、不调模型。

    python {kit}/tool.py beatcut lyrics 素材/歌词手册.md --in 130 --dur 66 --out .creator/scratch/歌词.srt
    python {kit}/tool.py beatcut snap .creator/scratch/挑段单子.tsv --beats .creator/scratch/拍点.tsv --in 130 --dur 66 --max-window 14 --batch-rows 12 --batch-span 150 --out .creator/scratch/挑段单子_踩拍.tsv
    python {kit}/tool.py beatcut check .creator/scratch/挑段单子_踩拍.tsv --dur 66 --bpm 120
    python {kit}/tool.py beatcut merge .creator/scratch/挑段单子_踩拍.tsv .creator/scratch/画面单子_批1.tsv .creator/scratch/画面单子_批2.tsv --dur 66 --out .creator/scratch/画面单子_全.tsv
    python {kit}/tool.py beatcut audit 集名 --beats .creator/scratch/拍点.tsv --in 130

## 按歌词排拍

先用 `lyrics` 截出时间线上的字幕。假设两句分别唱 4 秒和 6 秒，第一句要 2 镜，第二句要 3 镜，运行下面的命令。

    python {kit}/tool.py beatcut plan --lyrics 歌词.srt --shots 2,3 --dur 10 --bpm 120 --min 1 --max 3 --out 排拍.tsv
    python {kit}/tool.py beatcut snap 排拍.tsv --dur 10 --bpm 120 --min 1 --max 3

`--lyrics` 也收 UTF-8 制表符表格，每行写起秒、止秒，可加第三列歌词。起止从时间线零秒算，按顺序写，不能重叠。`--shots` 用逗号分隔，每句一个正整数。`--dur`、`--min`、`--max` 最多写三位小数，镜长默认 1 到 3 秒。

总拍数取片长乘 BPM 再除以 60，四舍五入。切点按累计拍号取到毫秒，片尾余量算进末镜。比如 120 BPM 的 47.013 秒共 94 拍，最后一拍长 0.513 秒。前奏归第一句，尾奏归最后一句，句间空白优先平分。切点会为镜长让位，每组必须和本句有交集。排不下时不写表。

不传素材时，默认写入 `.creator/scratch/排拍.tsv`，逐镜列出句号、歌词、起止秒、拍数和镜长。`snap` 可直接对齐这张时间表。此时素材未核，不能拿它去挑段或上轨。

有素材时用下面的命令生成六列挑段单子。

    python {kit}/tool.py beatcut plan --lyrics 歌词.srt --shots 2,3 --dur 10 --bpm 120 --candidates 候选.tsv --max-use 2 --out 挑段.tsv
    python {kit}/tool.py beatcut snap 挑段.tsv --dur 10 --bpm 120 --min 1 --max 3 --batch-rows 12

候选表用挑段单子的表头，另可加一列「句号」，填从 1 开始的歌词序号，留空表示任何一句都能用。用几秒可以空着，程序会填。示例行如下。

```tsv
素材	从第几秒	到第几秒	用几秒	靠近第几秒	为什么	句号
素材/街景.mp4	3	15		8	开场全景	1
```

每行只用一次。`--max-use` 限制同一文件合计可用几次，默认不限。程序先定镜长，再按窗口长度、句号和文件次数分配素材。分配时可以交换已选窗口。缺窗口时会列出这版排拍缺哪几镜，不会自动改变镜长或重复用同一行。画面内容仍要用 `look` 核对。

`snap` 在平均镜长低于 1 秒时提醒，并给出按时长最多能放几镜。传了 `--min` 或 `--min-dur` 后按指定值提醒。提醒不阻止写表，原有默认吸附范围仍是 0.5 到 6 秒。需要逐镜严格限制时先用 `plan`。

## 其他命令

- `lyrics`：从带时间戳的歌词手册、表格、LRC 或旧字幕里截取 `[起点, 起点+时长]` 区间内的歌词，自动减去起点并裁齐在时长内，解开微小重叠，写出标准 `.srt`，同时列出每句在时间线上的精确秒数；如果窗口落进半句、没有匹配到词句，或者末尾空出超过 6 秒、夹进重复哼唱，回话里直接提醒。
- `snap`：把 6 列挑段单子或 5 列画面单子的各镜时长按累计时间对齐到拍点网格，保证总时长精确等于目标秒、全部切点落在拍上且各镜不发生累计漂移（歌词与画面保持对应）；支持 `--max-window` 收紧过宽的扫描范围，并用 `--batch-rows` / `--batch-span` 自动按序拆成小批单子防 `look pick` 超时，直接给出每批 `look pick` 和 `beatcut merge` 命令。
- `check`：检查 `挑段单子.tsv`（6 列）或 `画面单子.tsv`（5 列）：核对表头格式（拦住把画面单子误当挑段单子）、核对每行素材文件都在项目内且起止不超片长、检查每行挑段窗口宽窄和总扫描跨度防超时、检查镜数不超挑段总览图上限、核对是否踩拍，以及所有行「用几秒」总和是否精确等于目标片长。
- `merge`：当 `look pick --list` 分批或补挑出多份画面单子时，照原挑段单子的行顺序把多份画面单子合并成一份，检出缺行并核对总时长，回话给照抄的 `cut add --rows` 命令。
- `audit`：出片前只读核对 `时间线/集名.json`：核对画面轨和音乐轨总长是否一致（提前发现片尾黑屏或画面写超）、主轨内部有无空档或重叠、画面原声是否已静音、切点是否落在拍点上、字幕有无超长或重复空词、多条文字轨是否在同一高度互相叠字。

## 不做的

不改写时间线文件（修改一律走 `cut`），不解码视频画面（挑画面走 `look`），不编码导出。

## 读工作目录以外的位置

不读工作目录以外的项目文件。`ffprobe` 从系统 `PATH` 或环境变量 `LOOK_FFPROBE` 查找并调用，不安装也不改系统设置。

## 依赖和测试

只用 Python 标准库。`plan` 配素材、`snap` 和 `check` 核对素材时长时调用 `ffprobe`（未装时仍核对表头、路径、范围与总时长并如实说明未核片长）。

```
python -B -m unittest plugins.beatcut.test_main
```
