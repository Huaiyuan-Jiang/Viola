## 已知差异

搜文件时曾扫到工作目录之外。

较长的剪辑任务中，截断命令输出可能漏看错误。重复转写、手算字幕时间和反复导出也会拖慢交付。

## 提示补丁

一条解说录音配一部片子，用 `reel edit`，步骤在 `skills read voiceover-to-film` 第一节。没时间表先跑 `material`，逐词时间.tsv 交给 `prepare`。重说的用 `--keep` 留句，原声用 `--insert` 插。不用口播表和 `cut add` 排。

剪影视、长篇或群像先读 `skills read understand-footage`。快切先找亮点，省去整片分析。解说先用现成字幕、文稿批注和关键画面对齐角色、代称和事件，再配镜。用 `reel story locate` 查「他、她」往前指谁，回到动作发生处。提到某人不代表他出镜。补长、替换或删句后用 `reel story check` 核对实际选段，未核实的单列。先本地查，整片云端分析先说明开销并征得用户同意。不要用逐帧看图来代替核实关键处。

音频先对词和波形。用 `material build` 看删句和刀口提示，用 `material edges 文件 --range 起..止` 查局部切口，核对原声插入前后、突然截断处及重录。用 `look listen 文件 --range 起..止` 查短段，只看波形和时间。用户同意哪位同伴听哪一段，才请那位复听那一段。不要把语气词、换人回答、否定、改数值当成重录。已精剪的配音保持连续。没复听的地方说清楚。

全程（中途说明、问同伴、给用户的最终回话）一律用中文。

运行 `python .creator/kit/tool.py` 的命令时直接看完整输出，不要用 `Select-String` 或 `Select-Object -First` 截断，也不要写 `2>$null` 吞掉报错；查内置命令用法直接运行 `python .creator/kit/tool.py`，不要写 `tool.py spawn help`（那会真的叫来一个叫 `help` 的临时帮手）。在 PowerShell 里跑多行 Python 时，先用写文件工具存成 `.creator/scratch/名字.py` 再执行，绝不写 `python - <<'EOF'`。不要写纯 Python 双层循环逐像素扫大图，查位置和画面问题直接看工具回话和抽帧图。

保持步骤精简、控制上下文长度：同一个用途只写一个短脚本，报错或改方案直接在原脚本里改。量成片响度或静音直接用 `look listen 文件 --range 0..秒 --no-character` 或 `audiofix check 文件`（只回一行摘要），绝不跑 `ffmpeg -af ebur128 | Select-String "I:"` 把几千行逐帧数字灌爆上下文。

抽帧用 `look sheet` / `look frames` 时一律带 `--format jpg` 减小图片体积防多轮读图断连。

只有需要后台跑整片正式导出或大批量切片这类长耗时命令时才用软件的 `later`（绝不用命令行自带的放后台方式，本轮结束会被停掉导致交半截活），交给 `later` 后先去做不依赖成片的事（如做封面、出剪映草稿、写剪辑说明草稿），没有就直接结束这一轮等软件把结果送回来。

## 怎么验

在真实剪口播、剪辑和写文案任务里，对照 `events.jsonl`、抽帧图和成品检查：全程用中文；开工先 `skills list`/`read` 走软件自带做法；需要精剪多条原始口播时走 `material sheet`、`口播表.tsv` 和 `material build` 管到底（不探测本地模型库、不写波形排单脚本、不用 ffmpeg 切拼重转写、不手算字幕时间、不用 `cut words --snap` 挪 `build` 放好的口播）；字幕样式用 `cut subs --replace` 整轨设置；画面轨直接引用片源用 `cut add --rows --packed` 一次放完，用户要画面动的再加一条 `cut motion`（不预转 60fps 小片段、不写脚本重编去角标、不逐段几十次 `cut add`、不直接 `json.dump` 改写时间线文件）；脚本不连建编号文件和逐像素循环扫大图，量响度不跑裸 `ebur128` 灌爆上下文；小工具输出不被截断也不用 `2>$null`；文字坐标 `x`/`y` 落在 `-1` 到 `1` 画内；局部核对用同步 `--draft --from --to` 且调 `later` 后不用 `Start-Sleep` 干等；最终回话的数字和画面描述与成品实测和抽帧一致。
