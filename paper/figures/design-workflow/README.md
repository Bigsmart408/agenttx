# Lancet 的可编辑设计图

正文使用四张单栏设计图，包括 OverlayFS 集成、LANCET 总览、版本保留、文件系统与上下文重建。总览展示执行期间如何维护依赖图，以及收到文件或步骤 ID 后如何沿图选择受影响的调用。细节图中红色表示撤销、绿色表示保留、蓝色表示恢复，箭头不用绿色。实现和上下文同步的独立图保留为可编辑素材。

## 贯穿三图的例子

| 调用 | 操作 |
|---|---|
| E1、E2 | 检查基线 |
| E3 | 错误写入 f1，返回输出文件名 report.json |
| E4 | 读取 f1，把 f 覆盖为 f2 |
| E5 | 独立更新 g1，穿插在受影响调用之间 |
| E6 | 读取 f2，删除 h |
| E7 | 复用返回的文件名，创建 p1 |
| E8 | 读取 p1 |

p 是返回文件名对应路径的简记。文件边为 E3→E4、E4→E6、E7→E8，以及同一路径历史产生的 E3→E6；结果边为 E3→E7。用户报告需要回退文件 f，参考 checkpoint C0 位于 E3 前；E3 和 E4 都是此后对 f 的修改。以二者为根，恢复集合为 S={E3,E4,E6,E7,E8}，E1、E2、E5 保留。turn 分组是 (E1,E2,E3)、(E4)、(E5,E6,E7,E8)。共享定义保存在 generate_diagrams.py 的 EXAMPLE 中，各图的布局报告记录同一份定义。

## 图的分工

| 图片 | 主要表达 |
|---|---|
| Overview of LANCET（图 4，§4.2） | State tracer 更新依赖图并在用户态管理检查点。图中展开 C0 和 C1 的文件版本。文件 f 和参考检查点 C0 选中 E3、E4，步骤 E7 直接选中 E7。按文件回滚时取用 C0 的 f0，同时保留当前的 g1。 |
| Rollback Selector（图 5，§4.4） | 并列展示按文件和按步骤回滚，从请求确定起始调用，沿依赖图搜索并输出回滚集合。 |
| Version Capture（素材） | 区分增量对象历史与显式检查点，展示 retained mounts 的管理 |
| State Synchronizer（图 6，§4.5） | 用回滚集合 S 选择文件版本，经隔离验证后恢复文件系统并同步上下文。 |
| LANCET on OverlayFS（图 7，§4.7 Implementation） | 左侧展示 OverlayFS 层，右侧展示 LANCET 的执行和恢复流程。底部并列展示 Ext4 文件复制和 XFS reflink。 |
| Implementation（素材） | 原 Ext4/XFS 实现图，正文在 §4.7 介绍 Ext4 和 XFS 实现 |

图 6 的各版本展示同一 lower 上的 merged view：

| 版本 | 时点 | f | g | h | p |
|---|---|---|---|---|---|
| V0 | E3 前 | f0 | g0 | h0 | 不存在 |
| V1 | E6 前 | f2 | g1 | h0 | 不存在 |
| V2 | E7 前 | f2 | g1 | 不存在 | 不存在 |
| 恢复结果 | 在当前状态上组合 | f0 | g1 | h0 | 不存在 |

红色单元格标出选中的 f/V0、h/V1、p/V2。g1 取自当前 upper。此例的目标历史 upper 条目为空，移除当前 f2、h 的 whiteout 和 p1 后，merged 露出 lower 的 f0/h0，并恢复 p 的不存在状态。图中 WH 表示 whiteout，∅ 表示不存在。

## 样式与输出

正文图共用固定的字体和连接线标准。黑实线表示流程，黑虚线表示文件依赖，红实线表示结果复用。层间映射使用细灰线。

总览的两条通栏灰底分别对应执行和恢复，白色单元标出数据或操作，红色箭头标出恢复请求及集合 S 的流向。图 6 沿用这一样式，黑色虚线框表示隔离验证。

- 图 4–6 的面板标题、框内文字和连线标注使用与正文相同的 Nimbus Roman，黑色粗体标题使用 DejaVu Sans。PPT 中的 ∅ 使用数学字体 Cambria Math。
- 所有箭头的线宽为 1.60 pt，头部长 9.0 pt、宽 7.2 pt；方向、颜色、路径长度和转折均不改变头部尺寸。
- 箭头头部使用相同的原生三角形坐标输出 PPT 与 SVG，线身在三角形底边终止。不用随线宽缩放的 marker 或 Office 自动箭头头部。
- 所有箭头直接连接节点边框。细节图的曲线在 PPT 与 SVG 中使用同样的原生路径，分隔线和分组边框使用较细的线。

| 原生 PPT | 正文 PDF | 预览 |
|---|---|---|
| Lancet overview.pptx | Lancet-Overview.pdf | overview-visual.png / .svg |
| Lancet-Dependency-Closure.pptx | Lancet-Dependency-Closure.pdf | dependency-closure-visual.png / .svg |
| Lancet-Rollback-Selector.pptx | Lancet-Rollback-Selector.pdf | rollback-selector-visual.png / .svg |
| Lancet-Version-Capture.pptx（素材） | Lancet-Version-Capture.pdf（素材） | version-capture-visual.png / .svg |
| Lancet-Design-Workflow.pptx | Lancet-Design-Workflow.pdf | design-visual.png / .svg |
| Lancet-Context-Alignment.pptx（素材） | Lancet-Context-Alignment.pdf（素材） | context-alignment-visual.png / .svg |

LANCET on OverlayFS 的 PDF/PNG 同步到 paper/img/FIG-Lancet-Overview.* 和 motivation/FIG-Lancet-Overview.*。其余设计图直接引用本目录 PDF。生成器检查文字宽度、行高与画布边界，输出 layout-check-*.json。正文图均按完整单栏宽度排版，节点文字约 8.2 pt、辅助标注约 7.0 pt。总览和细节图共用 generate_diagrams.py 中的 DetailStyle。

布局报告记录路径、箭头头部尺寸以及各段文字的字体、字号和字重。

图 6 的顶部文件依赖绕线与文件提示流程之间留出空间。正文中的单栏图和跨栏图均使用 `[t]`，由 LaTeX 安排在栏顶或页顶。图 8 的检查点行距为 0.43 英寸，格框之间留出 0.13 英寸间隔；验证和应用阶段相应下移，避免通过压缩行距容纳内容。图 6 简化前的素材与正文保存在 review/design-figure6-simplified-20261117/before/；补充流程衔接前的版本保存在 review/design-figure6-role-20261117/before/。

图 7 的历史框与文件值框之间留出 0.34 英寸，横向历史框也保持 0.34 英寸间距，让箭头线身与边框分开。下方 RO + pin / Detach + mount 标注分列在流程线两侧；Checkpoint C1 与 Lower L 之间留出 0.18 英寸，检查点关联通过独立的平滑虚线接入只读 U0。曲线与间距调整前的源码、正文及所有素材保存在 review/design-curves-20261118T063857Z/before/。

总览的右侧连线把执行期间记录的依赖图送入恢复查询。步骤 1 记录依赖，步骤 2 从文件或步骤请求选出的调用出发向前遍历。获得集合 S 后恢复文件系统并同步上下文。

## 重新生成

```bash
/tmp/agenttx-paper-check-20261027/bin/python paper/figures/design-workflow/generate.py
/tmp/agenttx-paper-check-20261027/bin/python paper/figures/design-workflow/generate_recovery_details.py
/tmp/agenttx-paper-check-20261027/bin/python paper/figures/design-workflow/generate_version_capture.py
make -C paper TECTONIC=/tmp/agenttx-paper-toolchain-20261027/tectonic
```

本轮修改前的 PPT、PDF、预览、生成器和正文保存在 review/design-figure-novelty-fix-20261110/before/。更早的样式历史可查该备份中的 README 和 paper/figures/backups/。视觉样式延续此前参考 YoloFS 的白底、细黑结构与语义配色。

## Ext4 / XFS 实现图

§4.7 Implementation 说明 Ext4 文件复制和 XFS reflink 的版本保存和恢复方式。`Lancet-Implementation.pdf` 不再用于正文，对应可编辑素材为 `Lancet-Implementation.pptx`，预览为 `implementation-visual.png` / `.svg`。素材中有四个框：Lancet、原生 OverlayFS、Ext4 文件复制、XFS reflink，突出恢复逻辑与存储实现的解耦；不再展开文件版本和数据块。黑实线表示控制流程。生成器沿用现有 Times New Roman、线宽和箭头几何，并核对文字及画布边界。

```sh
/tmp/agenttx-paper-check-20261027/bin/python paper/figures/design-workflow/generate_implementation.py
```

文件提示协议不再依靠 verifier 祖先搜索候选 step，也不以任务测试通过作为集合选择条件。隔离审计使用恢复前冻结的依赖、保存版本及 active call/result 标识；任务是否解出另行统计。正文 proof 证明指定文件回到参考 checkpoint、依赖残留清除和保留状态一致性，并把捕获完整性明确列为前提。
