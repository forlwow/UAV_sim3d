# UAV_sim3d 开发索引

- 用户要求只在本机开发，不配置 Git 远端，不上传 GitHub。分支名按用途取 `feat/`、`fix/`、`test/` 等。录像、报告和环境留在本机忽略目录。
- [使用说明](README.md)和[首次验证](docs/2026-12-16.md)。本项目与相邻 UAV_vision 各自版本管理。不要把仿真依赖或资源写入飞机仓库。
- 入口为 `./run`。任务只经 [mission.py](sim3d/mission.py) 在独立子进程加载相邻仓库的 sim/stubs 和 sim/run_sim.py。不得连接真机或单独运行飞行入口。校验路径失败应退出。
- [场景](sim3d/world.py) → [渲染](sim3d/renderer.py) → [本机 IPC](sim3d/transport.py) → 原项目双目检测、定位、任务 → 模拟位置环。世界单位为米，Z 向上，机身 X 前 Y 左，四元数 xyzw。相机输入为校正后图像。真值用于成像、打分和回放，识别与飞行只能读取正常传感和感知接口。
- [任务与录像](sim3d/session.py)、[手动观察](sim3d/inspect_scene.py)、[回放](sim3d/replay.py)、[视频导出](sim3d/movie.py)。测试用 `.venv/bin/python -B -m unittest discover -s tests -v`。闭环保留原场景断言。发生遮挡或验收失败，保留证据和退出码。
