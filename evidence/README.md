# 实验数据与版本

从[仓库首页](../README.md)安装依赖，在仓库根目录运行 `python tools/verify_offline.py`。程序从本目录读数据，不启动游戏。下面区分能直接复算的指标与只供读图的汇总结果。

| 路径 | 版本和用途 | 能复核的内容 |
|---|---|---|
| [panel/p2](panel/p2) | V3.1 与 V3.2 的灯板对照 | 三种模式各四个窗口。用采样数组重建差分信号、覆盖率、IoU 和框外误检数 |
| [panel/v33](panel/v33) | V3.3.0 灯板回归 | 两种模式各四个窗口，单独核对新版结果 |
| [denoise](denoise) | V3.2 降噪消融 | A 至 D 每组 48 对静态样本与 60 对切断镜面输入后的样本，共 432 对。复算 RGB 标准差、边缘宽度和残留帧数 |
| [stability/openarena](stability/openarena) · [stability/postal2](stability/postal2) | V3.2.1 双游戏实玩 | 重算两段帧序列的完整性、混合模式与呈现间隔分布 |
| [lighting](lighting) | V3.2.1 与 V3.3.0 合成对照 | 从每场景统计和像素数重算 OpenArena 五图汇总 |
| [four-modes/metrics.csv](four-modes/metrics.csv) · [materials](materials) · [深度对照](stability/depth-comparison.json) | 其他对照与诊断 | 供读图或自行分析，离线脚本未重跑这些采集实验 |

## 灯板的两个批次

`p2` 的 `p1` 对应 [V3.1](../versions/openarena-v3.1/ArenaLighting.fx)，`new` 对应 V3.2，其着色器与 [V3.2.1 存档](../versions/openarena-v3.2.1/ArenaLighting.fx)字节一致。`v33` 的 `new` 对应[当前主着色器](../core/ArenaLighting.fx)。各批次的 `f7` 均关闭世界查询。脚本先根据各自 `metrics.json` 中的 SHA-256 核对主着色器版本。

游戏渲染尺寸为 1280 × 720，采样网格为 640 × 360。以相机低头为起点，`early` 取第 12–60 帧，`middle` 取第 84–126 帧，`expired` 取第 186–234 帧。`visible` 是灯板仍在视野内的阳性对照。每种灯板状态只有一次回放。计算细节见[测量代码](../experiments/openarena/measurement.py)和[评估手册](../docs/04-Evaluation.md)。

- 采用红绿差阈值 2 时，早期窗口的 V3.2 和 V3.3.0 都命中 2,717 个参考点，框外分别有 503 和 499 个检测点。两次实验的 IoU 分别约为 0.844 与 0.845。一次回放不足以支撑新版显著改善定位的结论。
- V3.3.0 晚期窗口中没有超过阈值的镜面检测点，但 `non_specular_red` 仍约为 4.80。结论只限于镜面检测。
- 沿用 P2 的配准要求时，V3.3.0 晚期窗口的时间端点跨度约为 0.147 秒，超过 0.1 秒。可见对照的位置偏差约为 6.21 像素，超过 5 像素。保留这两组作诊断，跨模式定量比较以配准合格的早期和中期窗口为主。

[阈值敏感性表](panel/sensitivity.csv)、[置信度记录](panel/confidence.json)与[三列对照图](panel/comparison.png)来自 P2。[新版离屏对照图](lighting/offscreen-comparison.png)属于 V3.3.0。

## 时间和亮度的统计口径

实玩数据来自 RTX 5070 Ti、1280 × 720。每款游戏各记录约 61 秒。OpenArena 有 7,625 帧，POSTAL 2 Demo 有 12,196 帧。用 [soak_metrics.py](../tests/soak_metrics.py) 在存档规定的区间内读取 `frames.csv` 和 `observed.csv`，P95 分别为 8.361 ms 和 5.257 ms。整帧呈现间隔包含游戏本身的工作。只有标为 GPU 的列描述效果阶段的 GPU 时间。

[lighting.csv](lighting/lighting.csv) 保存每个机位的亮度指标。[scenes.csv](lighting/scenes.csv) 补充静态像素占比、暗部像素数和 V3.3.0 短测计时。用暗部像素数给各图的 `shadow` 加权，其余指标按五个机位求算术均值，与 [pooled.json](lighting/pooled.json) 对照。POSTAL 2 的机位单列。原始全分辨率帧未全部收录，脚本核对的是汇总计算。

## 数据来源

选自原工程 `F3_Project/results` 中的 `20261212-P2`、`20261212-four-modes`、`20261212-lighting-v33` 和两次 `soak` 记录等实验目录。CSV 内的 `source`、`image` 或 `input` 沿用采集时的相对路径，供追溯来源。仓库只收录复算所需样本和选定的展示图。完整游戏、运行库和日志未随仓库分发。
