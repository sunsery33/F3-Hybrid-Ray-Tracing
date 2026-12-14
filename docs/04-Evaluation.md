# 04 · 如何验证屏幕外的光确实有贡献？

**组员 C · Experimental evaluation · 建议 2 分 30 秒**

把“功能存在”“定位准确”“实机可用”拆成三个问题。先看有几何参考的灯板实验，再看普通地图和性能记录。每张图都标清版本、采样窗口与单位。

## 1 · 隔离离屏镜面贡献

P2 在 OpenArena 灯板房里先看灯板，再低头看地面。游戏按 1280 × 720 渲染，在 640 × 360 网格取样。亮灯与暗灯各跑一次。每帧在同一坐标分别计算完整输出和去镜面输出，两支共享光照历史。

令 $D$ 表示效果图相对于输入的 $R-G$ 增量。先用两条分支隔离镜面项，再扣除暗灯对照

$$
S=(D_{on,full}-D_{on,matte})-(D_{off,full}-D_{off,matte})
$$

在整个有效地面上检测 $S\ge2$ 的点。对照[几何投影](../experiments/openarena/measurement.py#L41-L54)、[差分计算](../experiments/openarena/measurement.py#L187-L205)和[形状指标](../experiments/surface/compare.py#L38-L58)。

## 2 · 复算灯板早期窗口

打开 [P2 阈值表](../evidence/panel/sensitivity.csv)，筛选 stage 为 early、threshold 为 2 的行。下表使用全地面统计。new 指本次实验中的 V3.2。

| 模式 | 命中 TP | 框外 FP | 漏检 FN | IoU |
|---|---:|---:|---:|---:|
| p1 · V3.1 | 1,185 | 2,572 | 1,532 | 0.224 |
| new · V3.2 | 2,717 | 503 | 0 | 0.844 |
| f7 · 仅屏幕 | 0 | 0 | 2,717 | 0 |

覆盖率 $TP/(TP+FN)$ 只看目标内漏掉多少。交并比 $TP/(TP+FP+FN)$ 还惩罚框外误检。V3.2 覆盖率为 100%，IoU 仍只有 $2717/3220\approx0.844$。其外溢比例为 $503/3220\approx15.6\%$。F7 没有检测点，外溢比例分母为零，应记为未定义。

**独立练习**　对每种模式画出 early 与 middle 两个窗口的 IoU 曲线，横轴使用阈值 1、2、4、8。比较不同阈值下的排名。每个条件只有一轮回放，连续帧不能当成独立重复试验。

## 3 · 四种模式和两个版本怎么比较？

| 证据 | 读图时先问什么？ |
|---|---|
| [V3.2.1 四模式记录](../evidence/four-modes/metrics.csv) | OpenArena 的 F4 是适配后的 DH。POSTAL 2 的 F4 将 F3 镜面强度设为零。F2 仍保留宿主和插件。F7 保留网格更新。 |
| [V3.3.0 新旧合成对照](../evidence/lighting/lighting.csv) | 五个 OpenArena 机位只统计各版本输入一致且八帧稳定的像素。POSTAL 2 无静态波动统计。暗部均值合并时需按暗部像素数加权。 |

![V3.2.1、V3.3.0 和 DH 在两个固定机位的实机结果](../evidence/lighting/preview.png)

[画面统计](../tests/view_compare/summary.py#L34-L75)显示，V3.2.1 的五个 OpenArena 固定机位中，F3 与 F7 的平均绝对 RGB 差约为 0 至 0.554 色阶。这个差值衡量静态画面的变化幅度，不能推断转身过程中倒影的准确性。V3.3.0 的[亮度统计](../tests/view_compare/relight_report.py#L42-L63)则关注合成效果。

**性能如何解读？** [计时实现](../tests/view_compare/summary.py#L77-L101)按平均呈现间隔计算 FPS，按排序后第 $\lceil0.95n\rceil$ 个样本计算 P95。GPU 列仅覆盖 ReShade 效果阶段。例如四模式表中 oa_dm1 的 F3 平均间隔是 4.413 ms，对应约 226.6 FPS，GPU 中位数是 3.004 ms。五图短测和 V3.2.1 两款游戏各 61 秒的稳定性记录应分别报告。

**能否断言 F3 在所有场景更好？** 受控实验支持近期观察过的静态表面在离屏后参与反射。薄物体、动态遮挡、不同地图与其他硬件仍需分别验证。
