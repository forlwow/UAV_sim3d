# UAV_sim3d 开发索引

## 本地记忆

| 需要了解 | 阅读入口 |
| --- | --- |
| Linux Vulkan 单窗巡检、四角选窗、双目抵近和复核 | [任务操作与验收](docs/remote-window.md) · [同场景九组结果](docs/remote-window.md#同场景九组结果) · [动态双目](docs/remote-stereo-check.md) · [Vulkan 渲染](unity/linux/README.md) |
| 仿真范围、版本、双目接入、已知失败、回放修复 | [三维项目记忆](docs/PROJECT_MEMORY.md) |
| 安装、运行、观察台和导出 | [部署](docs/DEPLOY.md) · [使用说明](README.md) |
| 首轮六个标准任务与固定环遮挡对照 | [2026-12-16 验证记录](docs/2026-12-16.md) |
| 20 cm 红点不同摆位与 45°、90° 扫视步长 | [静态双目对照](docs/2026-12-16-scan.md) |
| 起点与环心布置、原网页配置、交互脚本、GCS 与私网 | [工作台](README.md#三维工作台) · [联调记录](docs/2026-12-16-studio.md) · [Tailscale 单机免码](README.md#本机-tailscale-工作台) |
| 网页最高净空与交互仿真量程、预检失败及起降对照 | [激光辅助起飞复测](docs/2026-12-16-studio.md#激光辅助起飞预检复测) |
| 手动接管、单行状态、暂停后恢复或转停靠和冲刺、近距离和突发延迟对照 | [终端联调](docs/2026-12-16-studio.md#手动接管与任务交接) |
| 等待首帧、画面延迟与带宽不足时的预览 | [网页视频验证](docs/2026-12-16-studio.md#实时预览与首帧恢复) |
| 住宅六类窗型、日间光照与透光度、90 组样本、幕墙和巡检回放 | [玻璃楼实测](docs/2026-12-25-glass.md) |
| Unity 独立住宅样板、后台玻璃几何与日间样片 | [效果与复现](docs/2026-12-25-unity.md) |
| Unity HDRP、DXR 硬件路径追踪与 4K 窗格样片 | [资产、出图和后台参数](docs/2026-12-25-hdrp.md) |
| 按需生成 Unity 连续双目、反射清晰度、回放清单、角点真值和向导弹窗 | [本机 API 与实测](docs/2026-12-25-unity-stereo.md) |
| 连续双目单窗定位、横移量、漏检与错窗、3 m 门限 | [13 段离线定位对照](docs/2026-12-25-unity-stereo.md#连续单窗定位回放) |
| 跨越 3 m 边界、初次定窗视差角和不同窗型最近距离 | [近距观测与定窗门限](docs/2026-12-25-unity-stereo.md#近距观测与定窗门限) |
| 2 m 观测下限、3 m 安全距离、0.75° 视差角与悬停丢窗 | [一分钟悬停与恢复](docs/2026-12-25-unity-stereo.md#一分钟悬停与恢复) · [对照回放](runs/20261225-unity-hover/hover.mp4) |
| 位姿时间偏差、漂移与重建误差 | [28 组离线回放](docs/2026-12-25-unity-stereo.md#位姿时间偏差与慢漂) · [对照图](runs/20261225-window-stability/stability.png) |
| Unity 同一对图上的单格定位、误选边界与横移试算 | [观测和失败对照](docs/2026-12-25-unity.md#单格定位离线检查) |
| 查看已有录像 | [本机目录](runs/index.html) · [启动回放服务后访问](http://127.0.0.1:8766/) |
| 飞机侧比赛要求、任务逻辑和轻量 CI | [同级 UAV_vision 索引](../UAV_vision/AGENTS.md) |

## 开发约定

- 新的三维试验记录和决定只更新本仓库的记忆和索引，保留上游版本、场景条件及失败对照。
- 本项目独立维护在公开仓库 forlwow/UAV_sim3d。只提交源码、脚本、测试和文档。素材用清单下载，仿真数据、录像、本机凭据和上游工作区留在本地。分支名按用途取 `feat/`、`fix/`、`test/` 等。录像、报告和环境留在本机忽略目录。
- 入口为 `./run`。任务只经 [mission.py](sim3d/mission.py) 在独立子进程加载相邻仓库的 sim/stubs 和 sim/run_sim.py。不得连接真机或单独运行飞行入口。校验路径失败应退出。
- [场景](sim3d/world.py) → [渲染](sim3d/renderer.py) → [本机 IPC](sim3d/transport.py) → 原项目双目检测、定位、任务 → 模拟位置环。世界单位为米，Z 向上，机身 X 前 Y 左，四元数 xyzw。相机输入为校正后图像。真值用于成像、打分和回放，识别与飞行只能读取正常传感和感知接口。
- [任务与录像](sim3d/session.py)、[手动观察](sim3d/inspect_scene.py)、[回放](sim3d/replay.py)、[视频导出](sim3d/movie.py)。测试用 `.venv/bin/python -B -m unittest discover -s tests -v`。闭环保留原场景断言。发生遮挡或验收失败，保留证据和退出码。
