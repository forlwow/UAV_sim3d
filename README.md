# UAV_sim3d · 室外双目视觉闭环

在本地渲染体育场、彩色竞赛环、打印纸和带护桨的四旋翼。两台虚拟相机分别从同一三维环境生成画面。相邻 UAV_vision 仓库里的红点检测、定位、巡逻、停靠或穿环任务根据画面作出决策，模拟飞机响应后生成下一对图。

[本机回放目录](runs/index.html) · [首次验证和已知失败](docs/2026-12-16.md) · [开发索引](AGENTS.md)

## 直接使用

本机已安装独立环境。进入本目录后任选一条命令。手动观察或实时监看时，在浏览器打开终端打印的本机地址，默认使用 127.0.0.1 的 8765 端口。按 Ctrl+C 关闭服务。

```bash
cd /home/lwow/project/UAV_sim3d
./run replay
./run inspect
./run inspect --diameter 11 --live 8767
./run preview
./run dock --live
./run follow
./run dash
./run side_dash --live
./run loss
./run follow_loss
./run follow --fixed-ring
```

- **replay** 只浏览已有录像，不启动渲染或任务。默认打开 [本机目录](http://127.0.0.1:8766/)，可用 `./run replay --live 8767` 更换端口。浏览器读取完整 JPEG。
- **inspect** 是单帧双目观察台。W/S 调水平距离，A/D 绕目标，R/F 调高度，Q/E 调偏航。可隐藏纸张，保留整个彩环查看误检。候选只代表图像检测结果。预览和观察台支持 11–20 cm 直径。
- **preview** 保存六组预设机位画面，不执行任务。
- **dock** 从 10 m、45° 斜视处发现红点，抵近后调整到正面并停靠。**dash** 和 **side_dash** 分别从正面和另一侧 45° 接近并穿环。**loss** 在抵近时隐藏纸张，检查能否放弃本次任务。
- **follow** 先锁定独立静止的纸张，进入停靠后纸张移动，途中消失约 0.35 秒。**follow_loss** 在跟随时持续遮挡。**follow --fixed-ring** 额外保留固定环，移动纸张可能被环挡住，当前实测会丢失且退出码为 1。
- 六个标准任务使用上游 20 cm 固定验收条件。直接用文件打开 HTML 不需要启动服务。加 `--live [端口]` 可在任务期间监看，结束后保留 HTTP 服务直至退出。手动观察和网页都不向飞机发指令。
- `--view chase|field|side|overhead|gate` 选择外部观察机位，不会改变机载相机。可用 `--output runs/新的名称` 指定空白的新目录。输出受保护，不允许指向飞机仓库内。默认超时 150 秒。

## 录像和复盘

每次运行记录到独立的 `runs/` 子目录。打开其中的 `index.html`，从「跳转阶段」定位到抵近、精调、跟随或穿环。支持空格暂停、方向键逐帧、点击放大和倍速。单场次 HTML 内嵌每帧三路半分辨率预览，在预览器无法读取相邻文件时自动切换并提示。若要查看原图或完整目录，请保留 `media/` 和相关文件。只有目录页的副本不能打开其他场次，推荐使用 `./run replay`。画面中的青色小圈只表示左目像素候选。右侧数据为仿真真值。

- `meta.json` 保存版本、工作区状态、场景几何、渲染设备和标定摘要。`mission.json` 含原场景验收、时延、跟随误差、过环及降落结果。
- `detections.jsonl` 按采集时间记录每个已回传的像素包、目标状态、机体和目标真值。`telemetry.jsonl` 是任务遥测。`sim.conf`、`mission.log` 和 `uav_logs/` 用于复查现场档案和状态机。
- 输入为未压缩 BGR。回放用 JPEG 副本，常规阶段约 5 Hz，当前版在穿环和制动阶段保留每对采集图像。回放关闭后仍可离线浏览。每个完整任务的本机留档约 100–250 MB。
- 可用下列命令重建离线回放、刷新目录、按记录的位姿重新渲染外部视角 MP4。视频导出需要 ffmpeg，已有同名视频时拒绝覆盖。

```bash
.venv/bin/python -m sim3d.replay runs/side-dash
.venv/bin/python -m sim3d.catalog
.venv/bin/python -m sim3d.movie runs/新任务目录
```

## 安装与检查

已验证 WSL Ubuntu 24.04、Python 3.11 和 RTX 5080。依赖 Mesa EGL。默认走无窗口 EGL，WSL 检测到 /dev/dxg 时选用 D3D12。可用 `--backend cpu` 检查软件渲染或 `--backend system` 保留系统选项，软件渲染时需要检查实际延迟与丢帧。重建环境时从本目录执行以下命令。

```bash
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -B -m unittest discover -s tests -v
```

默认读取同级 `../UAV_vision`，也可用 `--repo` 或 `UAV_VISION` 指定兼容版本。只使用本地可信代码。任务子进程检查 ROS 模块是否来自仓库的仿真桩。新版任务若修改 sim/run_sim.py、dot20.Scene 或消息字段，应重新校验适配器。

## 范围

场景是基于参考照片比例构建的程序化校园运动场，红蓝棋盘格和支架参与遮挡。光照与阴影近似。当前使用 StereoRig 校正后的虚拟双目，未模拟原始镜头畸变、MJPEG 采集噪声、卷帘快门、运动模糊或真实无线链路。计划中的 120 m 全场搜索、随机布点、连续旋转策略尚未接入。

任务使用原有单航点回归档案和模拟终端。选点确认由上游测试脚本按巡逻档位模拟，不能作为全自主选点证据。仿真保留简化位置环和姿态变化，没有运行 PX4 固件、EKF2 或 VINS。撕纸后直接移除纸张，净空沿用上游离散包围球检查，未模拟纸张力学或桨罩实际接触。仿真结果不能推算实飞成功率。
