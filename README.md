# F3 · Hybrid Ray Tracing

**转身后，刚才看见的灯板还能映在新进入视野的地面上吗？** F3 从游戏的颜色、深度和相机矩阵重建表面。射线先查当前屏幕，落空时再查附近的三维缓存。这里收录 OpenArena 与 POSTAL 2 Demo 共用的 V3.3.0 着色器、C++ 适配器和可离线核对的实验数据。

[English guide](README.en.md) · [一帧的渲染流程](docs/Algorithm-Overview.md) · [证据与版本](evidence/README.md) · [12 分钟答辩大纲](presentation/Outline.md) · [20 个问答](presentation/Questions-and-Answers.md)

## 四人演讲分工

**每人 3 分钟，共 12 分钟，播放视频的时间计入个人时段。** 点击分工进入对应的学习手册。先看[逐段时间表](presentation/Outline.md)，再按题号练习[答辩问答](presentation/Questions-and-Answers.md)。

| 时间 | 分工与手册 | 本段要回答的问题 | 练习题 |
|---|---|---|---|
| 0:00–3:00 | [组员 A · 项目介绍与视觉演示](docs/01-Geometry.md) | 低头后，为什么仅靠当前画面找不到灯板？ | 1–5 |
| 3:00–6:00 | [组员 B · 核心算法创新](docs/02-Hybrid.md) | 找到灯板所在的格子后，怎样让倒影落在正确的位置？ | 6–10 |
| 6:00–9:00 | [组员 C · 降噪与画面优化](docs/03-Denoising.md) | 怎样减少闪烁和拖影，又让金属与泥地反射不同？ | 11–15 |
| 9:00–12:00 | [组员 D · 实机展示与实验评估](docs/04-Evaluation.md) | 两款游戏里效果如何，性能怎样，哪些情况还会出错？ | 16–20 |

学校电脑只需离线播放预录实机视频和图片。组员 A 的 40 秒开场与组员 D 的 70 秒双游戏展示均为待制作片段。仓库内已有实验图和数据可供排练。[协作说明](CONTRIBUTING.md)区分演讲分工与实际项目贡献。

## 灯板实验怎么读

![OpenArena 受控实验。上排为游戏画面，下排为红色镜面信号，青线为几何参考。](evidence/panel/comparison.png)

**读图方法**　左图为 V3.1，中央为 V3.2，右图为关闭世界查询的 F7。三者在同一轮灯板实验的离屏早期窗口中，倒影交并比分别为 **0.224、0.844、0**。中央图命中全部 2,717 个目标点，仍有 503 个框外检测点。观察橙色信号与青色轮廓的相对位置，就能理解为什么覆盖率 100% 和 IoU 0.844 可以同时成立。

## 在本地复算

先将仓库克隆到本地，或从 GitHub 下载 ZIP 并解压。在仓库根目录运行以下命令。已验证 Python 3.11.6、NumPy 2.4.6 和 Pillow 13.0.0。首次安装依赖需要访问软件源，复算时可断网，无需游戏、ReShade 或独立显卡。

**Windows PowerShell**

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe tools\verify_offline.py
```

**macOS / Linux**

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python tools/verify_offline.py
```

程序核对灯板实验的 20 组模式与时间窗口组合、432 对降噪样本、两段实玩帧记录和五图亮度汇总。末行出现 `PASS` 表示复算与存档一致。计算方法见 [verify_offline.py](tools/verify_offline.py)。

| 版本与条件 | 应看到的结果 |
|---|---|
| V3.2 · 受控消融 | 静态 RGB 标准差 4.041 → 0.174，运动时主动切断镜面输入后，残留从 28 帧降到 11 帧 |
| V3.2.1 · RTX 5070 Ti，720p，各约 61 秒 | 整帧 P95 为 OpenArena 8.361 ms、POSTAL 2 Demo 5.257 ms |
| V3.3.0 · 五个 OpenArena 固定机位 | 暗区亮度均值从旧版 23.59 变为 9.73，原画 9.47 |
| V3.3.0 · 离屏早期窗口 | IoU 0.845，目标内 2,717 点，框外 499 点 |

![旧版 F3、新版 F3 与 DH Play 在两张 OpenArena 地图上的同机位对照](evidence/lighting/preview.png)

## 研究范围

核心实现从 [ArenaLighting.fx](core/ArenaLighting.fx) 和 [runtime/shared](runtime/shared) 开始读。采集脚本和 [f3.py](f3.py) 用于追溯原始 Windows 工程的执行流程。这里省略了游戏、第三方运行库、SDK、部署预设和完整采集目录。请使用上面的离线入口。原工程的启动、发布和实机采集命令需要另外部署。

世界缓存只包含最近看过的表面，每个体素最多描述一个平面。输入颜色包含游戏原有的烘焙光照。灯板实验衡量受控场景的反射定位，普通地图仍需考虑薄物体、运动遮挡和材质估计误差。V3.3.0 只有短测，双游戏 61 秒成绩归属 V3.2.1。

## 来源

运行时基于 [ReShade](https://github.com/crosire/reshade) 6.8 的 add-on 接口。OpenArena 的 DH 对照基于 AlucardDH 的 [DH_UBER_RT](https://github.com/AlucardDH/dh-reshade-shaders)，由项目适配并调整预设。POSTAL 2 的 F4 为自研无镜面预设。游戏画面仅用于课程实验分析，原作及第三方组件归各自权利人所有。
