# 部署 UAV_sim3d

项目在 Linux 或 WSL 里运行。Panda3D 工作台与 Unity 离线渲染可以分开安装。克隆只会取得代码、配置模板、测试、文档和下载清单，不包含录像、渲染结果、飞行档案、素材或虚拟环境。

## 选择安装方式

| 目标 | 在项目根目录执行 | 额外依赖 |
| --- | --- | --- |
| 玻璃楼、红点场景、配置预览 | `./setup.sh` | Mesa EGL、兼容的 UAV_vision，默认安装脚本会准备 |
| Ubuntu 自定义光追样片 | `./setup.sh optics` 后按 [Vulkan 说明](../unity/linux/README.md) 安装编译工具 | NVIDIA 独显、Vulkan、Mono，无需 Unity Editor |
| 旧版 Unity 日间样板 | `./setup.sh unity` | WSL、Windows Unity Editor、D3D11 |
| HDRP 样片和连续双目接口 | `./setup.sh dxr` | WSL、Windows Unity Editor、DX12 硬件光追 |
| 一次准备全部依赖和素材 | `./setup.sh all` | 合并以上条件，Unity 编辑器和显卡驱动仍需另装 |

需要远程回放或动态闭环时，先按[远程任务部署](remote-window.md#更换开发机时的部署)准备仿真环境、匹配的视觉工作区和独立巡检插件。基础观察台安装不会安装这些外部依赖。

## 首次安装

推荐使用 Ubuntu 24.04 或 WSL2，代码放在 Linux 文件系统。下面使用 Ubuntu 自带 Python 3.12，也可以用 Python 3.11。可直接用 HTTPS 克隆公开仓库，无需登录 GitHub。

```bash
sudo apt-get update
sudo apt-get install -y git curl python3 python3-venv libegl1 libegl-mesa0 libgl1-mesa-dri libgl1 libglib2.0-0t64 ffmpeg
mkdir -p ~/project && cd ~/project
git clone https://github.com/forlwow/UAV_sim3d.git
cd UAV_sim3d
PYTHON=/usr/bin/python3 ./setup.sh
./run studio
```

打开 [玻璃楼](http://127.0.0.1:8767/glass) 或 [工作台](http://127.0.0.1:8767/)。启动命令在前台运行，Ctrl+C 结束。端口已占用时使用 `./run studio --live 8877`，以启动输出为准。没有显卡加速时可试 `./run studio --backend cpu`，帧率会降低。默认仅监听本机，局域网访问见 [README](../README.md#本机-tailscale-工作台)。

**上游版本很重要。** 玻璃楼依赖 [UAV_vision 的窗户模块](https://github.com/forlwow/UAV_vision/tree/0ef9df61b85c35b764a86eddb201ccc2150d6fb1)。当同级目录不存在且未设置 UAV_VISION 时，glass 和 all 会自动克隆该仓库并检出已验证的 0ef9df6。已有工作区不会执行 pull、checkout 或 reset。需要并存时在同一终端使用独立目录。

```bash
git clone --branch feat/window-localization https://github.com/forlwow/UAV_vision.git ../UAV_vision-window
git -C ../UAV_vision-window checkout --detach 0ef9df61b85c35b764a86eddb201ccc2150d6fb1
export UAV_VISION="$(realpath ../UAV_vision-window)"
./setup.sh
./run studio
```

**交互飞行的额外条件**　公开的 0ef9df6 提供玻璃楼、标准仿真脚本和配置预览。网页手动接管、起飞脚本和 GCS 联动还需要带有 `sim/run_sim.py` 的 `offline_session` 注入点与 `gcs_gate.main(offline=...)` 的 UAV_vision 工作区。目前这些改动只在原开发机的本地工作区。若已有兼容副本，将 UAV_VISION 指向它再启动。缺少接口时，工作台在创建交互会话前报错。不要改用机载起飞脚本。此项目仅运行本机仿真桩。

## 素材下载与离线使用

[素材清单](../sim3d/assets.json)固定了 Poly Haven 的 26 个 [CC0](https://polyhaven.com/license) 文件、来源 URL 与 SHA-256。实时玻璃场景首次加载检查两张 HDR，Unity 的两个 render.sh 也会分别自动检查。只下载缺失或不匹配的素材，校验成功才替换缓存。下载需要 HTTPS 访问 dl.polyhaven.org。Vulkan 高画质模式增加 16K 街景，完整缓存约 661 MiB，位于项目的 assets/。

```bash
.venv/bin/python -B -m sim3d.assets glass
.venv/bin/python -B -m sim3d.assets all
.venv/bin/python -B -m sim3d.assets all --check
```

最后一条命令只读本地文件。可把准备好的 assets/ 按原目录结构复制到离线部署机，在离线机上用相应组名加 `--check` 校验。初次准备 Python 包、上游代码及 Unity 包缓存需要独立的网络或离线安装源。下载失败先确认代理、证书和可用空间。校验一直失败时核对提供方版本，不要跳过校验。

## Unity 离线渲染

使用有可用授权的 Windows Unity 2022.3.62f3c1。HDRP 版本固定为 14.0.12。批处理从 WSL 调用 Windows 编辑器，需启用 WSL 互操作，使用独立的 Windows 盘目录。不要指向已有的其他 Unity 工程。下面的路径需按本机安装位置替换，新开终端时要重新设置。

```bash
export UNITY_EDITOR='/mnt/e/Unity/Editor/2022.3.62f3c1/Editor/Unity.exe'
export DXR_PROJECT='/mnt/e/Unity/Project/UAVGlassDXR'
export U='/mnt/e/Unity/Project/UAVGlassLab'
test -f "$UNITY_EDITOR"
./setup.sh dxr
./unity-dxr/render.sh 960 32 corner
```

脚本将 C# 和资源复制到独立工程，首次初始化管线、导入资源和编译着色器需要额外时间。不要同时在编辑器中打开同一个工程。输出目录由脚本打印。检查 render.log 中的 Direct3D12、DXR True、反射分辨率和实际采样数。执行 `./unity-dxr/render.sh` 默认生成六张 3840 × 2160 图。旧版 D3D11 样板使用 `./unity/render.sh`。两者依赖带 libwebp 的 ffmpeg 制作相册。

要按需生成连续双目，运行 `./run dataset`，另开终端进入同一仓库，先提交一对图作检查。

```bash
curl -fsS http://127.0.0.1:8771/v1/schema
.venv/bin/python -B -m sim3d.stereo_client '{"window":"corner","distance_m":4,"angle_deg":30,"lighting":"glare","frames":1,"spp":16}'
```

客户端等待完成并打印路径。服务只绑定 127.0.0.1，复用相同请求的结果。实际耗时取决于 GPU 和采样数。参数、坐标、缓存和评分输入见[接口说明](2026-12-25-unity-stereo.md)。只用 Unity 生成数据时不需要 UAV_vision，回放和识别需要另行准备它。

## 验证和更新

在准备好 glass 和上游版本后运行以下命令。第一条执行离线回归，第二条只生成预览，第三条仅在需要 90 对日间样本时执行。

```bash
.venv/bin/python -B -m unittest discover -s tests -q
./run preview --backend cpu
.venv/bin/python -B -m sim3d.glass_sweep --dry-run
```

回放用 `./run replay`，没有本机数据时目录为空。生成的 PNG、JSON、压缩包、日志和视频放在 runs/，控制档案和设备配置放在 .studio/。这些目录和 .venv/、assets/ 都不随 Git 同步。更新时先保存自己的改动，再执行 `git pull --ff-only` 和原来的 setup.sh 命令。UAV_vision 独立管理，变更版本后重新跑回归。
