# 窗户回放和闭环的远程运行

本机写代码，开发机运行渲染、真实巡检插件、定位、控制、模拟动力学和事后评分。本机只做源码打包、查询和报告比对。启动入口只提交离线任务。开发机使用自己的仿真环境和素材缓存，任务不加载 ROS、MAVROS、实机入口或网络图传。除了 SSH 不需要开端口。

## 日常使用

客户端需要一份带 `tools/window_seed/fpv.py` 和 `vb09/perception/window` 的 UAV_vision 工作区。开发机需要独立的巡检插件和渲染环境，详见[部署说明](#更换开发机时的部署)。动态闭环不需要历史录像。回放需要预先归档的双目录像和传感记录。

在 UAV_sim3d 目录执行。也可以从相邻仓库用 `../UAV_sim3d/run`。客户端依赖 Python 3.10+、Git、OpenSSH，SSH 别名默认为 `uav-dev`。命令行 `--vision` 优先，其次是环境变量 `VISION_ROOT`，然后尝试当前用户的窗户工作树，最后才找相邻的 UAV_vision。准备比较两次修改时建议显式指定源码目录。

```bash
export VISION_ROOT="$(realpath ../UAV_vision)"
./run remote replay --dry-run
./run remote replay --suite window-nine --wait
./run remote closed-loop --suite window-nine --wait
```

- 客户端的 `--dry-run` 只在本机核对快照。实际提交时省略它。远端两个实验模块强制使用 `--dry-run` 模拟输入，和客户端预览是不同层次的选项。无需启动现场的 GCS、飞行脚本或任何飞控。
- 默认只提交任务，返回 ID 后可关闭 SSH。加 `--wait` 会轮询并自动取回结果。轮询时遇到 SSH 传输中断最多重试三次，绝不自动重新提交。断网后用 ID 继续查询，已提交的任务不依赖客户端存活。机房重启后重新提交中断的实验。单项任务获得 GPU 锁后，运行进程有 2 小时超时保护。
- 提交时会打包当前工作区的源码及参数，含未提交改动和未被忽略的新文件。范围见 [client.py](../deploy/window/client.py)。`source.json` 记录 Git HEAD、逐文件摘要与实际插件摘要。若修改了导入范围外的模块，先核对预览清单。任务之间使用不同目录，和静态渲染共用同一把 GPU 锁。
- 默认用远端缓存的巡检组 e51caf38，核对三份模块源码和权重。可用 `--plugin-dir /可信插件目录` 提交另一版接口兼容的插件。目录需要 inspection.py、quad_extract.py、onnx_detect.py、yolo26_dsE1280.pt，闭环基线固定权重摘要。只使用可信的插件和权重。无需复制整个视觉项目或 Git 历史。
- `--cases J2,J4` 指定子集。回放默认三路分组，`--workers 1` 可单路排障。闭环默认单路连续渲染，`--limit 8` 仅用于短冒烟。正式对比不要缩短长度。两种实验默认都含九组和独立接管 F9。

```bash
./run remote closed-loop --cases J2,J4
./run remote status
# 把任务号赋给 job 后执行
./run remote status "$job"
./run remote fetch "$job" --out "runs/$job"
./run remote fetch "$job" --images J4 --frames 1,12 --out "runs/$job-J4-1-12"
./run remote clean "$job" --dry-run
# 核实任务号及所需证据已归档后，显式删除这一项已结束的远端任务
./run remote clean "$job" --confirm
```

`status` 列出最近 30 个任务，按 ID 查询时含日志尾部。`fetch` 和 `--wait` 默认只拉汇总、逐帧 CSV、版本和运行日志，写入新目录 `runs/<任务号>/`。原始闭环图像留在远端，`--images` 可取某组双目，`--frames` 按 **从 1 开始的 seq** 筛选，PNG 文件名从 000000 开始。多次取同一组请分别指定未占用的 `--out`。取回检查 ZIP 完整性和任务号，失败不发布半套结果。新版客户端退出码 0 表示操作成功，1 表示闭环已评分但未全部通过，2 表示异常或中断。查询任务时以 JSON 里的状态为准。`clean` 拒绝活动任务，不删除公共录像、权重、环境、素材或其他任务。

| 状态 | 含义 |
| --- | --- |
| submitted / queued / running | 已接收、排队等待 GPU、执行中 |
| complete | 实验正常完成。回放只证明固定输入下的行为，不能由此计算新航迹通过率 |
| rejected | 已产生完整闭环评分，至少一项未通过。下载仍会完成并返回 1 |
| error / interrupted | 任务异常或中断。查看 worker.log 和 status.json，不能计成完整批次 |
| orphan-running | 管理进程中断但实验进程组仍在运行，禁止清理 |

## 四角选窗和单一世界目标

仅用于远程动态闭环。默认命令仍走原版，增加 `--simple` 可运行简版。参见[同场景九组结果](#同场景九组结果)。

```bash
./run remote closed-loop --simple --dry-run
./run remote closed-loop --simple --wait
```

批量实验在首个 SELECT 帧回放[预先人工读取的左图四角](../sim3d/window_loop/simple_clicks.json)。到达 READY 后下一拍模拟按 K，F9 另模拟按 M。原插件负责巡检候选，选中后按该格的投影在当前双目图重新测边、求视差并多帧拟合。没有读到对应帧或点选失败会记录失败，不改选另一格。按 K 后复用最近已送达的目标，持续按当前位姿生成速度。新曝光仍受 450 ms 限制，连续缺少新窗位的 5 拍内可续跟，第 6 拍开始平滑减速。平移合速度限 1 m/s，每秒最多变 0.8 m/s。M 接管当拍清零。原版控制参数保留在 `config`，简版实际控制值见 `run.json` 的 `simple_control`。

选中后每拍先在左图重新找边。左右竖框端点可沿边线法向搜索 ±11 px，同时衡量亮度突变和窄暗线。上下边沿用 ±5 px 范围。偏移代价抑制跳到相邻边线。

沿左右竖框分别取 9 个小块，在右图同一行搜索。至少 5 个结果与中值相差不足 0.5 px，且中值与四角初值相差不超过 1.5 px 时，用该侧的视差修正右图两角的横坐标。纵坐标仍由光流测量。竖边证据不足时，同侧上下角的光流视差相差超过 0.9 px 即放弃该帧。最后仍检查往返误差、行差与多帧拟合。

首个有效窗位直接初始化。此后每次收到有效新窗位，窗心新值占 50%，法向新值占 20%，混合后重新归一化法向。抵近和悬停用同一公式。详情见 `simple_control.center_weight` 与 `normal_weight`，旧任务的 `ema=0.2` 表示两者均为 20%。

单独重选某格时，从同一场景的旧任务取回 SELECT 帧，使用下载目录中的原始 960 × 540 左图。下面以 J2 第 7 拍为例，文件编号从 0 开始。点选界面使用本机仿真环境里的 Tk，须有可用桌面。按左上、右上、右下、左下点四次，右键撤回，Enter 采用，Esc 取消提交。四点只写进这次任务快照。客户端加 `--dry-run` 也可打开点选界面并核对打包点位。

```bash
./run remote fetch "$job" --images J2 --frames 7 --out runs/pick-J2
./run remote closed-loop --simple --cases J2 --pick runs/pick-J2/output/inputs/J2/left/000006.png --wait
```

简版保留场景、扰动、时延分布、运动积分、双目窗格身份与 60 秒真值评分。运动来源按[简版规则](../sim3d/window_loop/simple_audit.py)单独复核，有明确签收记录才允许续跟。不要把这项实验当成原控制器授权测试或实机结果。

## 验收和对照

录像回放读取历史批次的录像的左右 PNG、相机、模拟传感器、点击、按键和逐拍延迟，重新运行 Torch 和巡检插件。回放不能根据新指令改变下一帧画面。源日志中的历史决定只用于事后对照。核对 `status.json` 中 `inputs_prechecked` 和 `inputs_verified` 两项均为 true，再查看 `output/scores/report.json` 和 `cases.csv`。其中 diff_command 相对原 E 指令。若要比较上一轮 e51caf38 真插件回放，以如下逐拍对照为准。

动态闭环以 [动态双目](remote-stereo-check.md) 按模拟位姿重新出图，5 Hz 更新动力学。按原规则模拟点击和 K 授权，给控制算法的输入只有图像、标定、传感器与操作事件。场景真值用于渲染和封存后的独立评分。九组使用相同场景、种子、姿态抖动、气压和定位漂移、约 300 ms 平均延迟及 800 ms 突发。F9 为独立接管，使用原零网络延迟设置。默认图像每眼 960×540，4 spp，YOLO 输入 640，整图重拟合关闭，选中格补角开启，原版限速 0.8 m/s。简版限速 1 m/s。D5 交接下限 6.8 m，其他组 7 m。

从首次 DOCKED 起连续 301 拍覆盖 60 s。垂距 3.90–4.15 m，横向、高度绝对误差均不超过 10 cm，偏航绝对误差不超过 1.5°。另查点击、授权时刻左右眼的同窗性与世界锁点。九组统计中 J3 是上方小窗，大窗单列其余八组。完整结果在 `output/acceptance.json` 和 `acceptance.csv`。墙钟包括启动和 F9，另列模拟时间、拟合误差、渲染与处理耗时。Vulkan 的光照、玻璃和降噪与历史 Windows DXR 有差异，跨后端的结果不能单独归因于控制算法或显卡。

简版额外报告参考成绩 `reference_accepted`、合格拍数 `reference_in_bounds` 和逐轴越界拍数 `reference_failed_axes`。参考标准将横向、高度绝对误差上限调到 15 cm，偏航上限调到 2.5°。两套评分共用原垂距范围、首次到位时刻、连续 60 s 和双目身份审计。严格成绩 `accepted` 仍决定任务退出码。参考标准只用于封存后评分。

```bash
old=runs/20261229-window-e-hint
# replay 和 loop 分别指向两次 fetch 生成的目录，pair_dir 为新目录
.venv/bin/python -B -m sim3d.window_replay.compare --dry-run \
  --reference "$old/replay/integrated-03/full-e51" --scores "$replay/output/scores"
.venv/bin/python -B -m sim3d.window_loop.compare --dry-run \
  --reference "$old/unity/verified" --candidate "$loop/output" --out "$pair_dir"
```

比较工具会保留每批原始 `accepted`，并在 `dxr_rules_passed` 单列历史规则可通过的场景。`common_dxr_rules` 只统计双方按历史规则都通过的场景。历史 YOLO 来源允许没有显式右四角，左右都有数据时两眼都要命中目标。新的远程审计要求两眼都有证据。历史 DXR 批次如有缺眼，需要先复核它的授权来源，不能把旧版通过名单直接当成新审计结果。

## 同场景九组结果

在同一台 Linux Vulkan 开发机上验证。UAV_vision 使用 `6732663` 对应的运行文件，巡检插件为 `e51caf38`。原始日志、插件和模型权重均不随仓库分发。两次闭环使用相同的建筑、相机、光照、四角和扰动配置，已核对选窗帧左右图像摘要与重叠时段的延迟序列。抵近后的图像随各自模拟位姿变化。

| 指标 | 简版初次集成 | 竖框跟踪与窗心修订后 |
| --- | ---: | ---: |
| 选中、启动并到位 | 9/9 | 9/9 |
| 首次到位后录满 60 s | 8/9 | 9/9 |
| 严格通过 | 3/9 | 5/9 |
| 参考通过 | 8/9 | 9/9 |
| J4 确认到到位 | 76.6 s | 11.6 s |
| J4 抵近时零平移指令 | 335 拍 | 2 拍 |

修订后 D5、D8、J1、J5、J6 通过严格验收。D7 高度超限 8 拍，J2 横向或偏航超限 5 拍，J3 和 J4 分别有 2 拍和 1 拍偏航超限。J4 悬停垂距 3.998–4.066 m，偏航峰值 1.5117°。J5 抵近耗时由 5.4 增至 9.2 s。D7 悬停有 29 拍缺测制动。这批任务严格验收退出码为 1。

3,009 拍有效运动未发现错窗、可疑或来源缺失。独立 F9 按 M 接管后指令持续为零，模拟惯性向墙余移 36.28 cm。上述结果仅对应固定场景的仿真。

## 更换开发机时的部署

先按 [Linux 渲染说明](../unity/linux/README.md) 配置原生 NVIDIA、Vulkan、Mono、glslang、编译工具和 `~/project/dev/UAV_sim3d/assets`。独立目录为 `~/project/.sim-deploy/window`，可信用户私有。venv 使用 Python 3.12，实际验证的主要依赖为 torch 2.11.0+cu128、torchvision 0.26.0+cu128、ultralytics 8.4.259、opencv-python 5.1.0.95、numpy 2.4.6，另需 Pillow、PyYAML、pyzmq、msgpack。安装后确认 `torch.cuda.is_available()`。将 e51caf38 三个插件模块、版本信息和权重放在 `plugins/e51caf38/`，校验值见 [worker.py](../deploy/window/worker.py)。不将权重和素材加入 Git。

只有回放任务需要一次性传输历史录像。更换输入批次时使用新的独立数据目录并修改实验配置，避免覆盖已有基线。下面命令在保有录像的本机执行，目标为已经建好目录的新主机。PYTHONPATH 和 SSH 转发无需配置。

```bash
src=runs/20261229-window-rollback/selected/closed
base=project/.sim-deploy/window/data
python3 -B -m deploy.window.recordings --dry-run "$src" > runs/recordings.json
rsync -rt --partial-dir=.rsync-partial --exclude 'snapshot/' --exclude 'rig/' --exclude '*.py' \
  --exclude '*.log' --exclude 'trial/' "$src/" "uav-dev:$base/closed/"
rsync -rt runs/recordings.json "uav-dev:$base/"
```

不要对同一目录并行覆盖同步。上传完成后正式回放会在加载模型前和推理完成后两次核对两眼全部 PNG 的有序 SHA-256 摘要、原始操作及传感日志摘要、逐组帧数。后续迭代仅需重传小型源码快照。远端 `jobs/<任务号>/output/` 保留原图和完整预测，出现错窗、崩溃或其他验收失败时先保留证据。
