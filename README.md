# Blender Cinematic Tour

一个可安装的 Codex 技能和一套独立命令行脚本。从白模试拍和镜头规划开始，用 Blender Cycles 渲染写实校园或街景，逐镜头降低闪烁、调色，输出 MP4、关键帧、下载页和校验报告。

项目包含一个用 Python 从零生成的虚构庭院、东北大学波士顿校区的十镜头参数，以及为新地点准备的[场景制作配方](skills/blender-cinematic-tour/references/scene-craft.md)。原校园的场景、地图、第三方人物、音频和视频未随代码分发。新地点需要依据参考资料建模。

## 在 Codex 里调用

从仓库根目录把技能目录复制到个人技能目录。已有同名技能时先检查原目录。

```bash
target="${CODEX_HOME:-$HOME/.codex}/skills"
mkdir -p "$target"
test ! -e "$target/blender-cinematic-tour" && cp -R skills/blender-cinematic-tour "$target/"
```

开启新会话后可以这样说。

> 用 $blender-cinematic-tour 给我做一段秋日傍晚的校园漫游。工程在 ./campus，沿用镜头时间，检查树叶闪烁和车距，给我高清 MP4 和离线下载页。

> 用 $blender-cinematic-tour 按我提供的校园平面图和照片建立新场景，先做白模，再完善材质、光线、行人和交通，完成 40 秒成片。

## 直接运行

在有 FFmpeg、ffprobe 和 Blender 4.5 的机器上，以下命令生成两段各 24 帧的示例，共 2 秒，无需下载模型。也可以用带有 bpy 模块的 Python 代替 Blender 可执行文件。

```bash
cd skills/blender-cinematic-tour
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python scripts/tour.py --project demo --mode final --out output/demo --offline
```

打开 `output/demo/offline.html` 播放和下载。首次接入新工程时，将 `--project` 改为含 `tour.json` 的目录。

```bash
python scripts/tour.py --project /path/to/campus --mode smoke --clay --out output/clay
python scripts/tour.py --project /path/to/campus --mode preview --out output/preview
python scripts/tour.py --project /path/to/campus --mode final --out output/master --offline
```

- [技能指令](skills/blender-cinematic-tour/SKILL.md)包含从地点到交付的制作流程。
- [运行说明](skills/blender-cinematic-tour/references/run.md)列出环境、分镜格式、GPU 分配、断点续渲、音轨和原生 4K 片段的配置方式。
- [波士顿预设](skills/blender-cinematic-tour/presets/boston.json)保留了各镜头的帧号、采样、尺寸和调色设置。已有完整工程时可配置 `TOUR_BOSTON_DIR`，随后用 `--project boston`。

时间滤波以镜头为边界，利用前后各两帧的双向运动估计，对遮挡和快速运动降低权重。调色沿用 AgX 显示输出。脚本会检查编码、解码、帧时间、音轨和文件哈希。几何穿插、人物步态与建筑还原度仍要通过画面复核。

在仓库根目录运行 `python -m unittest discover -s tests -v`，可在没有 GPU 和 bpy 的环境下测试剪辑、音频、缓存和下载页。
