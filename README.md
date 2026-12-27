# Glass Score · 玻璃琴谱

把 MusicXML 钢琴谱变成可编辑的 Blender 跟拍动画。黑底白谱铺在有倒角和反光的玻璃板上，金色和蓝色小球落在对应的符头。镜头沿谱面平滑横移，保持俯角、焦距和拍摄距离稳定。

![随附练习谱的 Blender 实渲，第 93 帧](docs/preview.jpg)

**直接预览**　[下载可编辑的 Blender 示例](https://github.com/ceryszhao-png/glass-score/raw/refs/heads/main/examples/exercise.blend)。打开后停在上图所示的第 93 帧，按 Shift + 左方向键回到开头，空格播放。示例为 20 秒静音练习动画，已经内嵌谱面，只需要 Blender 5.2。换自己的乐谱时再安装生成工具。

## 第一次运行

使用 Blender 5.2 和 Python 3.12。以下流程在 macOS 和 Blender 5.2.2 LTS 上验证过。生成过程在本机完成，首次安装依赖需要联网。

**Mac 选谱**　安装好 [Blender](https://www.blender.org/download/) 和 [uv](https://docs.astral.sh/uv/) 后，双击 `Glass Score.command`，选择自己的 MusicXML 文件。可以先试 [随附练习谱](examples/exercise.musicxml)。如果系统限制双击，或 Python 没有 Tk，请用下面的命令行方式。

**命令行**　在本仓库根目录执行以下命令。把最后的文件名换成自己的谱子即可。

```sh
uv run --no-project --python 3.12 --with-requirements requirements.txt python glass_score.py examples/exercise.musicxml
```

已经有 Python 3.12 也可以用虚拟环境。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python glass_score.py examples/exercise.musicxml
```

程序在谱子旁边创建 `build/<谱名>/`。重复生成时会加上 `-2`、`-3` 等后缀，保留已经编辑过的工程。可用 `--output` 指定空目录，或用 `--blender` 指定 Blender 可执行文件或 macOS 的 .app 路径。

| 输出文件 | 用途 |
| --- | --- |
| `score.blend` | 可单独打开。谱面贴图和选配的录音都已打包 |
| `assets/scroll.json` 和分块贴图 | 查询符头坐标、起音时间和持续时长，检查排谱 |
| `check.json` | 重新打开工程后的逐帧核验结果，包括小球出框、镜头倒退和固定参数漂移 |

## 在 Blender 里预览和修改

1. 打开生成的 `score.blend`，保留加载文件界面设置的选项。进入 **Follow**，按空格播放或拖动时间轴。按 F12 查看当前帧的反光、景深和发光效果。材质预览与最终渲染会有差异。
2. 切到 **Edit** 工作区转动视角、检查模型或编辑灯光。回到 **Follow** 继续看跟拍。如果手动离开了相机视图，选择「视图 → 摄像机 → 活动摄像机」或按数字小键盘 0。
3. 相机变换默认锁定以减少误操作。需要改镜头时，在变换面板解锁相应通道，再编辑关键帧。小球、尾迹、玻璃材质和灯光均可独立编辑。修改音符请在制谱软件中改谱并重新生成。
4. 渲染动画默认生成 `frames/` 下的 PNG 序列。工程无需启用自动执行脚本。生成时请从 `glass_score.py` 运行，各 Blender 脚本由它在独立后台进程中调用。

## 换谱和调整镜头

从制谱软件导出单谱表或双谱表的 MusicXML，文件可以是 `.musicxml`、`.xml` 或 `.mxl`。使用按声部组织的 `score-partwise` 格式，解压后主谱文件上限 32 MiB。照片、PDF、MIDI 和音频不能直接作为谱面输入。

```sh
.venv/bin/python glass_score.py "my-score.mxl" --audio "performance.wav" \
  --hop-scale 0.55 --look-ahead 0.35 --view-width 11.5 \
  --width 1920 --height 1080 --fps 24 --samples 32
```

- `--hop-scale` 控制弹跳高度，默认 0.8，调小可贴近谱面。`--look-ahead` 控制镜头提前量，默认 0.35 秒。
- `--view-width` 是最小取景宽度，默认 11.5 个场景单位。程序用全曲小球的运动范围确定一个固定机位距离，给球体边缘留出余量。默认输出 1280 × 720、24 fps、16 采样。
- 默认静音。可用 `--audio` 加入有权使用、已对齐速度的本地录音，从第一帧开始。工具不合成演奏，也不会自动匹配录音的自由速度。工程包含该音频，Blender 还可能保存本机路径信息。公开分享前请检查工程内容及元数据。
- 按书写顺序播放一遍。需要反复、跳房子或返始时，请先展开并导出完整演奏顺序。上下谱表分别用金色、蓝色表示，跨谱表时以谱表为准。每个谱表最多同时显示四颗球，较大和弦保留最高四个音的球，白色谱面仍显示完整和弦。无独立时值的装饰音可能没有单独的落点。

## 实现与验证

`engrave.py` 使用 [Verovio](https://www.verovio.org/) 取得符头边界与时间信息，处理延音线和速度变化，再由 resvg-py 分块光栅化。`scene.py` 创建 EEVEE 场景，将小球、光带、灯光与相机运动烘焙到原生关键帧。`preview.py` 分设预览和编辑工作区。`verify.py` 重新加载保存后的文件，逐帧检查相机和球体范围。几何检查无法判断录音是否对齐，也不能评估材质观感。

```sh
.venv/bin/python -m unittest discover -s tests
.venv/bin/python glass_score.py examples/exercise.musicxml
```

## English quick start

[Download the editable 20-second demo](https://github.com/ceryszhao-png/glass-score/raw/refs/heads/main/examples/exercise.blend) to preview the animation with just Blender 5.2. Press Shift + Left Arrow to rewind, then Space to play.

Generate a self-contained, editable Blender 5.2 scene from a one- or two-staff MusicXML score. Install Blender and uv, then run the following command from the repository root.

```sh
uv run --no-project --python 3.12 --with-requirements requirements.txt python glass_score.py examples/exercise.musicxml
```

Open `examples/build/exercise/score.blend`. Play in **Follow**, navigate freely in **Edit**, and use Numpad 0 to return to the camera. Pass a different MusicXML path to reuse the scene style. Unfold repeats before export. Add an aligned local recording with `--audio` if needed. The default animation is silent. The generator reopens the saved project and checks every frame. See `check.json` in the output directory.

## License

Glass Score and its included practice example are distributed under [GPL-3.0-or-later](LICENSE). Third-party dependencies retain their own licenses. Use scores and recordings you have permission to process and share.
