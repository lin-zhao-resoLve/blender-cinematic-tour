# 工程与运行说明

以下命令在技能目录中运行。系统需要 Python 3.10 或 3.11、带 libx264 的 FFmpeg 和 ffprobe。后期依赖见 `requirements.txt`。如已有可用环境可直接复用。

## 环境

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
ffmpeg -version
ffprobe -version
```

建模和渲染用 Blender 4.5 系列。可通过 `--blender /path/to/blender` 指定后台进程，或用带 bpy 的 Python。已测 bpy 4.5.3，可在受支持的 Python 3.11 环境执行 `python -m pip install bpy==4.5.3`。如果与后期环境分离，传 `--bpy-python /path/to/python`。也支持 `TOUR_BLENDER` 和 `TOUR_BPY_PYTHON`。本机临时环境消失时重建解释器并显式指定新路径。

```bash
python scripts/tour.py --project demo --out work/demo --mode final --offline
python scripts/tour.py --project demo --out work/clay --clay --mode smoke
```

示例生成两段各 24 帧的虚构庭院动画。想保留可编辑起点时，可另行执行 `python scripts/example_scene.py --out work/courtyard`，或用 `blender -b --factory-startup --python-exit-code 1 -P scripts/example_scene.py -- --out work/courtyard`。

## 分镜清单

`--project` 可指向工程目录中的 `tour.json` 或指定 JSON 文件。相对路径以清单所在目录为准。仅渲染可信的场景。外部贴图、人物 PC2 动画和链接库使用 Blender 的 `//media/...` 相对路径。每个镜头应连续，切镜处分开写。下面是单镜示例。

```json
{
  "title": "Campus",
  "fps": 24,
  "size": [1920, 1080],
  "samples": 64,
  "shots": [
    {"name": "Gate", "file": "gate.blend", "start": 97, "count": 96, "look": "campus"}
  ]
}
```

- `start` 是 Blender 上的实际起始帧号，`count` 是连续帧数。修改 fps 会改变播放节奏。按目标帧率设置相机关键帧和动作缓存，检查锁定的帧范围。
- `size` 为全片宽高，均为偶数。单镜可覆盖 `samples`，也可设置同宽高比的更大 `render_size`，例如 `[3840,2160]`。正式输出会先缩小原片再独立做全片时域处理，另存高分辨率原生片段。
- `look` 默认 `neutral`，保留 Blender 输出颜色。`campus` 使用通用曲线。仅原工程用 `boston-01` 到 `boston-10`，这些镜头的辉光位置与太阳方向相关。新场景先配置 AgX 并试曝。
- 可选 `shots[].overlay` 为全幅 8 位 RGBA PNG，调色后叠加。可选 `fade_out` 为结尾淡出帧数。`credits_file` 指定 UTF-8 署名文本。
- 可选 `audio` 按完整剪辑时间轴列出从零开始的音轨，例如 `["audio/score.wav","audio/ambience.wav"]`。最后一轨是环境声。先平衡音量再混合。选取部分镜头会按清单原顺序计算对应音频偏移。无音轨时输出静音视频。

## 波士顿工程

`presets/boston.json` 保存了终版十镜头的参数，源场景及第三方素材留在原工作区。移动工程时保留 `01.blend` 至 `10.blend`、`media/`、`credits.txt`、`titles/`、`audio/` 和 `tour.json`。若手头只有模型，可用预设建立清单并删去确实不存在的可选音轨与字幕，保留必要署名。仅有清单无法复原场景。

```bash
export TOUR_BOSTON_DIR=/path/to/AutumnLight_Project
python scripts/tour.py --project boston --out work/verify --mode final --check
python scripts/tour.py --project boston --out work/shots --mode preview --shots 2,4,5
python scripts/tour.py --project boston --out work/master --mode final --offline
python scripts/tour.py --project boston --out work/ambient --mode final --ambient-only
```

也可在本机 `~/.config/blender-cinematic-tour/local.json` 写入 `{"boston":"/path/to/project","bpy_python":"/path/to/python"}`。显式指定 `--project /path/to/dir` 可跳过别名。示例和本机已配置的项目均可直接运行。

## 运行与复核

| 选项 | 行为 |
|---|---|
| `--check` | 核对清单与对应文件，输出计划。demo 首次会生成小场景。内部资源在实际加载后检查 |
| `--mode smoke` | 默认。每镜取中间最多 4 帧，宽度上限 320，最多 3 样本，无声音和字幕 |
| `--mode preview` | 完整时间轴，宽度上限 640，最多 8 样本 |
| `--mode final` | 清单尺寸和样本上限，H.264、BT.709，音轨存在时编码 AAC |
| `--shots 2,4` | 仅按给出的顺序处理两个镜头，序号从 1 开始 |
| `--device CPU` | 强制 CPU。默认 AUTO 探测可用设备。驱动报错时可显式切换 |
| `--gpus 0,1 --threads 5` | 按镜头分配到已获配的 NVIDIA GPU，每个进程限制 CPU 线程。默认用 OptiX，也可指定 CUDA。单个镜头不拆帧 |
| `--clay` | 临时灰白漫反射材质覆盖，检查体量。玻璃和透明叶片也会变成不透明表面 |
| `--no-stabilize` | 跳过运动补偿降噪，便于比对 |
| `--offline` | 另存自包含的 `offline.html`。浏览器解码其中的媒体供离线播放和下载，体积约为媒体总量的 1.34 倍 |
| `--refresh` | 强制重渲，适用于外部缓存、渲染器或驱动改变后 |

输出目录应专用。重复相同命令会复用尺寸有效的缓存 PNG，重新做后期和编码。缓存键包括场景与 media 中文件的大小和修改时间、渲染参数及脚本。更改未纳入缓存的外部素材或依赖后使用 `--refresh`。避免并发写同一目录。日志在 `.tour-cache/shot-*/render.log`。正式制作前留足 GPU 显存、CPU 内存和 PNG 序列所需磁盘。

本地交付可直接打开 `offline.html`。静态网站用 HTTP 服务打开 `index.html`，检查播放和逐项下载。提交当前页面引用的 `tour.mp4`、`native-*.mp4`（若有）、`poster.jpg`、`contact.jpg`、`report.json`。只分发本次清单中的文件。报告中的哈希可核对下载完整性。镜头内时间戳和解码自动检查不能替代视觉检查。
