<div align="center">

# DEM 3D Terrain Generator

**DEM 数字高程模型三维地形生成器**

[![Release](https://img.shields.io/github/v/release/Dayu89158/DEM_3D_APP?label=Release)](https://github.com/Dayu89158/DEM_3D_APP/releases/latest)
[![License](https://img.shields.io/badge/License-GPL--3.0-blue)](LICENSE)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D4)
![Python](https://img.shields.io/badge/Python-3-3776AB)
![OpenGL](https://img.shields.io/badge/Rendering-OpenGL-5586A4)

将真实地理高程数据转换为可用于 3D 打印的三维地形模型。

Transform digital elevation data into customizable 3D terrain models for 3D printing.

**[软件下载 / Download](https://github.com/Dayu89158/DEM_3D_APP/releases/latest)** · [问题反馈 / Issues](https://github.com/Dayu89158/DEM_3D_APP/issues) · [参与开发 / Contribute](#contributing) · [English](#english)

</div>

## 项目介绍 · Overview

DEM 3D Terrain Generator 是一款基于 Python、PyQt5 和 OpenGL 开发的桌面地形建模工具。通过导入 DEM（Digital Elevation Model，数字高程模型）数据，可以生成具有自定义外形、尺寸、地形高度和底座的三维网格模型，用于地形摆件、地理教学、三维可视化及 3D 打印。

## 软件展示 · Gallery

<p align="center">
  <img src="docs/images/interface.png" width="85%" alt="Software Interface">
</p>

<p align="center">
  软件操作界面 · Software Interface
</p>

| 三维地形模型 | 3D 打印成品 | 彩色地形成品 |
| :---: | :---: | :---: |
| <img src="docs/images/terrain-model.png" width="250"> | <img src="docs/images/printed-terrain.jpg" width="250"> | <img src="docs/images/terrain-with-color.jpg" width="250"> |
| 3D Terrain Model | 3D Printed Model | Colored Terrain Model |


## 软件下载 · Download

[![Download Windows](https://img.shields.io/badge/Download-Windows%20ZIP-238636?style=for-the-badge)](https://github.com/Dayu89158/DEM_3D_APP/releases/latest)

目前提供 Windows 打包版本，无需单独安装 Python 或开发环境。

1. 进入 [Releases](https://github.com/Dayu89158/DEM_3D_APP/releases/latest) 页面。
2. 在 Assets 中下载 `DEM_3D_Terrain_Generator.zip`（不是 GitHub 自动生成的 Source code 压缩包）。
3. 完整解压至本地文件夹，运行其中的 `DEM_3D_Terrain_Generator.exe`。
4. 保留 EXE 同目录下的依赖和资源文件，不要只单独移动 EXE。

开发者可通过仓库的 **Code → Download ZIP** 下载当前源码，或使用 Git 克隆仓库。v1.0.0 的 Release 标签早于源码上传，其自动生成的 Source code 附件并不包含随后提交的完整工程文件。

## 主要功能 · Features

| 模块 | 功能 |
| --- | --- |
| DEM 导入 | 支持 GeoTIFF / TIFF 高程栅格读取与预览 |
| 外形设计 | 矩形、圆角矩形、圆形、椭圆、正多边形 |
| 尺寸控制 | 模型宽度、深度、最大地形高度、基底厚度、网格细分 |
| 高程处理 | 高低百分位裁剪、平滑、反转、非线性高度曲线 |
| 投射控制 | 拉伸、等比例完整显示、等比例裁切填满，支持缩放、平移和交互编辑 |
| 底座设计 | 直壁、外扩斜坡、内收斜坡 |
| 边缘平缓 | 线性、柔和、更柔和过渡，可调宽度及边缘最低高度 |
| 三维预览 | OpenGL 渲染，旋转、缩放、平移、标准视图及预览精度切换 |
| 模型导出 | STL、3MF、带顶点颜色的 PLY；实验性 STEP 导出 |
| 项目管理 | JSON 项目文件保存与加载 |
| 打印检查 | 面数、预计 STL 文件大小、基底厚度等基础风险提示 |

## 使用方法 · Usage

```mermaid
flowchart LR
    A[导入 DEM] --> B[设置投射与外形]
    B --> C[设置地形与底座]
    C --> D[生成三维网格]
    D --> E[预览与检查]
    E --> F[导出模型]
```

1. 准备 `.tif` 或 `.tiff` 格式的 DEM 高程数据。请使用包含实际高程数值的栅格，而不是普通地图截图或彩色卫星影像。
2. 导入 DEM，按需拖动蓝色投射框；需要预裁剪原始高程数据时，可开启高级裁剪。
3. 选择模型外形，设置宽度、深度、地形高度、基底厚度及细分级别。
4. 按需调整高程处理、底座样式及边缘平缓参数。
5. 点击 **生成 3D 模型**，在预览窗口检查地形效果。
6. 查看打印检查结果，导出 STL 或其他所需格式。
7. 在切片软件中进一步检查尺寸、网格有效性、打印方向和支撑设置，再进行打印。

### 高程与投射参数

- **低端 / 高端裁剪**：通过百分位截断极端高程，减少异常值对整体起伏的影响。
- **平滑强度**：降低噪声和台阶感；设为 `0` 时不平滑。
- **高度曲线**：调整归一化高程的非线性分布。
- **高低反转**：交换高峰和低谷，可用于阴刻效果。
- **投射模式**：拉伸填满、保持比例完整显示、保持比例裁切填满。
- **投射框**：拖动蓝框移动投射区域，拖动角点缩放，右键重置投射。
- **圆角半径**：仅用于圆角矩形；该外形采用连续轮廓生成边界。

### 边缘平缓与底座

边缘平缓可以将模型边缘的地形高度压低，并向中心逐渐恢复起伏，适合制作需要与底座衔接的地形摆件。

| 参数 | 建议起点 |
| --- | --- |
| 边缘最低高度 | `0 mm`：边缘贴合底座；`0.5–2 mm`：保留部分起伏 |
| 平缓宽度 | 小摆件 `5–8 mm`，大摆件 `10–20 mm` |
| 过渡曲线 | 优先尝试柔和；需要更缓的过渡时选择更柔和 |
| 底座样式 | 直壁、外扩斜坡、内收斜坡 |

以上是原项目的参考参数，不是适用于所有模型的固定打印规范。

### 三维预览操作

| 操作 | 功能 |
| --- | --- |
| 左键拖拽 | 旋转视角 |
| Alt + 左键拖拽 | 围绕光标附近的模型位置旋转 |
| 中键拖拽 / Shift + 左键拖拽 | 平移 |
| 右键上下拖拽 / 滚轮 | 缩放 |
| `1` / `3` / `7` | 前视 / 右视 / 顶视 |
| `I` | 等轴测 |
| `F` | 模型回中 |

完整网格预览卡顿时，可以切换至流畅或均衡模式。若提示缺少 PyOpenGL，可在源码运行环境中安装 `PyOpenGL`，并视需要安装 `PyOpenGL_accelerate`。

### 导出格式

| 格式 | 用途与说明 |
| --- | --- |
| STL | 推荐用于常规 3D 打印切片；二进制三角网格 |
| 3MF | 三维制造模型文件 |
| PLY | 带 RGB 顶点颜色的网格，可用于三维可视化 |
| STEP | 实验性网格到 CAD 几何转换，需要额外依赖；并非光滑 NURBS 曲面重建 |

### 保存项目

通过“保存项目”将当前 DEM 文件路径和建模参数写入 JSON；通过“加载项目”恢复相关设置。项目文件不包含 DEM 栅格本身，若原始 DEM 文件移动，需要重新选择文件。

## 源码运行 · Development

建议使用独立 Python 虚拟环境。以下命令以 Windows 为例；其他平台尚未系统验证。

```bash
git clone https://github.com/Dayu89158/DEM_3D_APP.git
cd DEM_3D_APP
python -m venv .venv
```

激活虚拟环境（Windows CMD）：

```bat
.venv\Scripts\activate.bat
```

安装依赖并运行：

```bash
python -m pip install -r requirements.txt
python main.py
```

也可使用 `start.bat` 启动（该脚本通过 `py` 调用 Python，请确保它指向已安装依赖的环境）。

基础依赖：PyQt5、NumPy、SciPy、Rasterio 和 PyOpenGL。具体最低版本见 [requirements.txt](requirements.txt)。

如需在源码环境尝试 STEP 导出，可额外安装：

```bash
python -m pip install trimesh networkx cadquery
```

STEP 导出依赖 OCP/Open CASCADE，当前功能不保证对所有网格及 CAD 软件兼容。建议优先使用 STL。

### 工程结构

```text
DEM_3D_APP/
├── main.py                         # 程序启动入口
├── dem_app.py                      # GUI、交互与 OpenGL 预览
├── model_generator.py              # 核心地形网格生成及导出
├── requirements.txt                # 基础 Python 依赖
├── start.bat                       # Windows 启动脚本
├── build_exe.bat                   # Windows 打包脚本
├── DEM_3D_Terrain_Generator.spec    # PyInstaller 配置
├── .gitignore                      # Git 忽略规则
├── LICENSE                         # GPL-3.0 许可证
└── README.md                       # 项目说明
```

核心类 `DEMto3D` 位于 `model_generator.py`，负责高程重采样、形状裁剪、网格生成及文件导出，可以作为其他应用的开发基础。

### Windows EXE 打包

```bash
python -m pip install PyInstaller
```

在已安装项目依赖的环境中运行 `build_exe.bat`（需确保脚本的 `py` 使用该环境）。输出位置：

```text
dist/DEM_3D_Terrain_Generator/DEM_3D_Terrain_Generator.exe
```

分发时请保留完整输出目录。当前打包脚本直接向 PyInstaller 传入参数，仓库中的 `.spec` 另行提供配置参考；可选 STEP 依赖未必包含在现有发行包中。

## 已知问题与开发方向 · Roadmap

v1.0.0 是首个公开版本，欢迎试用与反馈。

- [ ] 改进部分外形的网格封闭性和三角面法线方向。
- [ ] 增加水密性、非流形边和退化三角面的检查。
- [ ] 完善 STEP 导出及兼容性。
- [ ] 优化大规模网格的生成与预览性能。
- [ ] 增加核心算法测试、应用图标和版本信息。
- [ ] 完善使用教程及示例数据说明。

目前的打印检查仅提供基础风险提示，不保证网格一定水密。部分外形可能需要在切片软件或网格修复工具中修复后使用。DEM 的高程会根据用户设置进行归一化及缩放，生成模型不应直接视作保持真实高程比例的测绘成果。

<a id="contributing"></a>

## 参与开发 · Contributing

欢迎所有对地形建模、GIS、Python 或 3D 打印感兴趣的朋友参与项目开发。

- 遇到 Bug 或有功能建议，可以提交 [Issues](https://github.com/Dayu89158/DEM_3D_APP/issues)。建议附上软件版本、系统环境、复现步骤和相关截图；请勿上传包含隐私或无权分发的数据。
- 希望改进代码，可以 Fork 本仓库，在独立分支完成修改，再提交 [Pull Request](https://github.com/Dayu89158/DEM_3D_APP/pulls)，说明修改内容和测试情况。

## 开源协议 · License

本项目采用 [GNU General Public License v3.0 (GPL-3.0)](LICENSE)。在遵守许可证的前提下，允许使用、研究、修改和再分发，包括商业使用；分发衍生程序时应履行相应的源码及许可义务。第三方依赖与 DEM 数据仍遵循各自的许可条款。

<a id="english"></a>

## English

**DEM 3D Terrain Generator** is a Python desktop application for converting DEM elevation rasters (GeoTIFF/TIFF) into customizable terrain meshes for 3D printing and visualization.

**Features:** five footprint shapes (rectangle, rounded rectangle, circle, ellipse and regular polygon), adjustable dimensions and elevation, terrain smoothing and clipping, interactive projection, configurable bases and edge fading, OpenGL preview, JSON project files, STL/3MF/colored PLY export, and experimental STEP export.

**Windows:** download `DEM_3D_Terrain_Generator.zip` from the [latest release](https://github.com/Dayu89158/DEM_3D_APP/releases/latest), extract the entire archive and run `DEM_3D_Terrain_Generator.exe`.

**From source:** clone the repository, install `requirements.txt` in a Python environment, and run `python main.py`. Windows build instructions and the optional STEP dependencies are documented above.

**Limitations:** v1.0.0 may produce open or incorrectly oriented mesh surfaces for some shapes. Check and repair meshes as needed before printing. STEP export is experimental and does not reconstruct smooth CAD surfaces. Non-Windows platforms have not been systematically tested.

**Contributions:** bug reports, feature suggestions and pull requests are welcome. The project is licensed under [GPL-3.0](LICENSE).

---

<div align="center">

Maintained by [Dayu89158](https://github.com/Dayu89158)

如果这个项目对你有帮助，欢迎点一个 Star，也欢迎分享你的地形模型和打印作品。

</div>
