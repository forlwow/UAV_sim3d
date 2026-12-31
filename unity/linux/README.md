# Ubuntu 日间玻璃光追

在 UAV_sim3d 根目录运行。先按 [部署说明](../../docs/DEPLOY.md) 准备 Python 环境及 NVIDIA 驱动。需要 NVIDIA 独显，程序会拒绝回退到核显或 CPU。开发机已安装以下依赖。

```bash
sudo apt-get install g++ libvulkan-dev vulkan-tools glslang-tools spirv-tools mono-mcs libmono-system-numerics4.0-cil
nvidia-smi
vulkaninfo --summary
.venv/bin/python -B unity/linux/run.py --out runs/rt-house corner:3840:128:1 open:3840:96:1 left:960:64:1 right:960:64:1
.venv/bin/python -B unity/linux/run.py --scene curtain --out runs/rt-office edge:3840:128:1 front:3840:64:1 left:960:64:1 right:960:64:1
.venv/bin/python -B unity/linux/check.py runs/rt-house runs/rt-office
```

省略 `--out` 会自动生成时间戳目录，指定目录必须尚未存在。每个任务依次写镜头名、宽度、每像素采样数、重复测量次数，用冒号连接。按 16∶9 出图。重复测量使用同一相机和随机种子，只保存最后一帧。

- 住宅支持 `facade balcony open tower soft oblique dark clear corner`。
- 办公楼支持 `edge front entry office`。
- 两个场景都能用 `left right`，固定为校正后的 960×540，焦距 838.91728 px，基线 60.845 mm。
- `report.json` 给出每次计时、相机、预热和转换保存耗时。`render_ms` 包含提交、光追、等待和读回，排除资源准备、初次单采样预热、临时文件写入、PNG 编码、网络与网页显示。双目耗时可按左右眼中位数相加估算，不能直接当作端到端帧率。
- `geometry.json` 只供后台评估。单位为米，X 向右，Y 向上，Z 朝楼内。id 是本次渲染的图元编号，跨渲染器请按空间位置匹配。检查程序验证角点共面、法向、尺寸和双目特征视差，未进行检测模型精度评估。

## 本机提交远程渲染

需要运行九组窗户录像或动态闭环时，见[远程实验命令](../../docs/remote-window.md)。下述不带子命令的静态渲染流程保持独立。

Agent 在本机 WSL 的 UAV_sim3d 工作区改场景、相机或着色器，保存后运行以下命令。可从相邻 UAV_vision 用 `../UAV_sim3d/run remote` 调用。使用现有免密 SSH 别名 `uav-dev`，可用 `--host` 换成等效开发机。客户端只依赖 Python 3、Git 和 OpenSSH。无需浏览器、SSH 端口转发或 Git 提交。

```bash
# 本地预检，显示将传送的源码列表和 SHA-256，不连接开发机
./run remote --dry-run --scene curtain left:960:64:1 right:960:64:1

# 同时生成校正双目和一张 4K 转角图
./run remote --scene curtain --transmission 0.45 --spin 0.60 left:960:64:1 right:960:64:1 edge:3840:128:1

# 住宅外开窗与住宅转角
./run remote --scene residence open:3840:96:1 corner:3840:128:1
```

命令等待任务结束。日志写入 stderr，成功时 stdout 仅返回一行 JSON，字段 `out` 是本机绝对目录，`gpu` 是渲染设备，`frames` 是 PNG 文件名列表。相对 `--out` 按 UAV_sim3d 根目录解析，目录必须不存在。默认每次新建 `runs/<时间>-remote/`。以下示例从 UAV_vision 调用，并把图像路径交给本机分析程序。

```python
from pathlib import Path
import json
import subprocess

driver = Path("../UAV_sim3d/run").resolve()
result = json.loads(subprocess.check_output([
    driver, "remote", "--scene", "curtain", "left:960:64:1", "right:960:64:1",
], text=True))
left, right = [Path(result["out"]) / name for name in result["frames"]]
print(left, right)
```

- 任务使用当前 Git 工作区内的渲染源文件，包括修改未提交的文件和未忽略的新文件。范围为 `unity/Assets`、`unity/linux` 下的源码和 JSON、`unity-dxr/Assets/Editor/Curtain.cs`、`sim3d` 下的素材清单与加载器、幕墙参数。新增外部依赖时检查 `remote.py` 中的 SOURCES 和 EXTENSIONS。自定义机位可先在本地 `unity/linux/run.py` 的 `cameras()` 增加预设，再按镜头名调用。
- 不同步整个 UAV_vision、Git 历史、凭据、模型权重或录像。视觉算法在本机读取返回的图像。几何真值仅用于离线评分。每次重复测量只保存最后一帧，不能用重复次数表示连续运动。
- 开发机须有 `~/project/dev/UAV_sim3d/.venv/bin/python`、素材缓存 `assets/` 和本页所列系统工具。任务在 `~/project/.sim-deploy/render-jobs/` 下各自解包，校验源码，串行占用 GPU，渲染后执行 `check.py`。仅共享素材和编译缓存，不替换开发副本或常驻服务。不要在两个 agent 修改同一个本地文件期间提交，独立工作树可以分别提交。
- 成功后自动取回 PNG、同名相机 JSON、`geometry.json` 和 `report.json`，另存 `source.json` 记录参数与源码哈希。失败会返回非零退出码，不发布半套结果。SSH 中断后重新提交即可。
- 后端使用 Unity 工程的 C# 场景和计算着色器，由 Linux Vulkan 独立执行。命令不会启动 Unity Editor 或 HDRP/DXR，也不会启动飞行脚本。

## 反射和透射

默认 `--glass optical` 使用 16384×8192 HDR。以同一朝向采样相机与各次反射，不随视线跨越特定角度切换天空。用玻璃折射率 1.52、两片 8 mm 玻璃及 12 mm 空气层近似双层窗。着色器按入射角计算菲涅耳反射，用不同光路起点追踪内外反射，并保留每片玻璃的小幅弯曲。近景模型参与遮挡，远处街景来自半径 105 m 的全景球，不能还原每辆车或每棵树的真实深度。办公楼透射光线追踪室内实体模型，住宅室内使用环境贴图和程序窗帘。

- `--spin 0.60` 设全景朝向，单位为圈，范围 0 至 1。跨多次渲染时用同一个值保持环境方向一致。
- `--transmission 0.45` 设室内透射分量的相对强度，范围 0 至 1。设为 0 仍有表面反射。该参数没有经过实物透光率标定。
- `--glass legacy` 复现原 4K 全景和旧版反射算法。新旧模式的全景映射不同，固定机位比较时，倒影内容也会变化。

首次运行会按 SHA-256 校验素材并补齐缺失文件。可先从项目根目录运行 `./setup.sh optics`。16K 原图约 392 MiB，转换时另需约 1.25 GiB 临时空间。环境图不会附在源码或样片中。

## 实现边界

直接编译项目内的 `unity/Assets/Daylight.compute`，通过 OPTICAL_GLASS 编译选项启用 OpticalGlass.hlsl，Windows Unity 的默认分支保持旧版。使用 glslang 转为 SPIR-V，Vulkan 计算着色器自行遍历 BVH。无需启动 Unity Editor，也没有调用 DXR 或 Vulkan RT 硬件求交接口。没有替换观察台的实时渲染器。

Mono 通过少量数学兼容代码编译住宅 Building.cs、Courtyard.cs 的建模和相机代码，以及办公楼 Curtain.cs 和 sim3d/curtain.json。着色器与 C# 声明发生变动时，应复查 prepare.py 的适配及 96、32 字节的图元与节点布局。树木和灌木用程序几何替代 HDRP 网格，随机数实现与 Unity 有差异。

每次运行通过已有清单校验两张 HDR。首次运行编译 C++，缓存位于 runs/.linux-vulkan。修改 C++ 后按内容重新编译。中间缓冲在临时目录，批量任务每张 4K 图需要约 127 MiB 临时磁盘空间。

## 住宅动态双目

九组窗户闭环通过 [StereoRenderer](dynamic.py) 在同一开发机常驻 Vulkan 进程内逐拍渲染。每拍可更新完整相机姿态、位置和光照。仅此模式关闭第 48 格外开窗，对齐历史 DXR 编号。预设机位的静态命令保持原有行为。见[动态双目标定、运行及计时](../../docs/remote-stereo-check.md)。
