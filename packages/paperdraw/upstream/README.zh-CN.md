<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.svg">
    <img src="docs/logo-light.svg" height="72" alt="PaperDraw">
  </picture>
  <p>
  <a href="LICENSE"><img alt="License: Apache 2.0" src="https://img.shields.io/badge/License-Apache_2.0-b8472f?style=flat-square&labelColor=2b2f36"></a>
  <a href="requirements.txt"><img alt="Python: 3.10+" src="https://img.shields.io/badge/Python-3.10+-1f5561?style=flat-square&labelColor=2b2f36"></a>
  <a href="interface/claude_code.py"><img alt="Claude Code: supported" src="https://img.shields.io/badge/Claude_Code-supported-8a6d1f?style=flat-square&labelColor=2b2f36"></a>
  <a href="interface/codex.py"><img alt="Codex: supported" src="https://img.shields.io/badge/Codex-supported-5c4b86?style=flat-square&labelColor=2b2f36"></a>
  </p>
  <p><a href="README.md">English</a> &nbsp;|&nbsp; <b>简体中文</b></p>
</div>

PaperDraw 是一套绘制论文图表的 harness，供 Claude Code、Codex 等 agent 使用，适用于 LaTeX 论文的首图、实验图、实验表格和附录图表。多个模型独立绘制同一张图，人类从中选定一张，选定的图经过打磨和校对后装入论文。

<p align="center"><a href="#核心设计">核心设计</a> &nbsp;|&nbsp; <a href="#工作流程">工作流程</a> &nbsp;|&nbsp; <a href="#快速开始">快速开始</a> &nbsp;|&nbsp; <a href="#参考图">参考图</a> &nbsp;|&nbsp; <a href="#审美偏好">审美偏好</a> &nbsp;|&nbsp; <a href="#引用">引用</a></p>

<p align="center">
  <img src="docs/attention-figure-1.png" width="860" alt="用 PaperDraw 为 Attention Is All You Need 重新绘制的首图">
</p>
<p align="center">示例：根据 <a href="https://arxiv.org/abs/1706.03762">Attention Is All You Need</a> 的 LaTeX 源文件重新绘制的首图。<br>该图从四个初稿中选出，经过一次校对和一次小幅修改。</p>

## 核心设计

<table>
<tr>
<td width="50%" valign="top">

**主对话负责组织**

主对话与论文作者交流，分派任务，展示图片，传达意见，不承担直接作图的工作。论文图表往往需要多轮修改，精简的上下文有助于主对话在整个过程中准确理解作者的要求。

</td>
<td width="50%" valign="top">

**单次调用的上下文保持精简**

规划、绘图、校对和安装由独立的调用完成，每次调用只提供当前任务所需的材料。首图画手的材料包括论文正文、首图说明、参考图，以及作者对该图的意见。

</td>
</tr>
<tr>
<td width="50%" valign="top">

**多个画手独立绘制**

首图由四个画手同时绘制，各自确定内容、构图和配色。画手可以来自不同的模型家族，使初稿之间拉开差异。

</td>
<td width="50%" valign="top">

**参考图确立水准**

配色层次、排版疏密和细节的精致程度难以仅凭文字说明，参考图可以直观地传达这些要求。画手学习参考图的水准和手法，自行设计构图。实验图和表格根据结论和数据自由设计，不设参考图。

</td>
</tr>
<tr>
<td width="50%" valign="top">

**审美偏好写入说明**

绘制说明凝聚了本项目作者在长期作图中积累的美术偏好，涵盖配色、字体、图标、信息密度，以及需要避免的 AI 习惯。使用者可以根据自己的审美调整这些内容。

</td>
<td width="50%" valign="top">

**人类负责审美判断**

主对话展示全部初稿，由作者并排比较，决定图片的取舍和修改方向。选定之后进行一次校对，检查事实错误和技术错误。

</td>
</tr>
<tr>
<td width="50%" valign="top">

**实验图表统一规划**

正文的实验图表先整体规划，再同时绘制。每张图表达一个结论，使用现有数据中最详细的部分。图表类型、单双栏宽度和配色在规划时统一确定，避免正文出现重复的图表类型。

</td>
<td width="50%" valign="top">

**意见按原意传达**

作者的意见按原意交给画手，由画手结合整体画面决定修改方式。将意见转换为数值或固定规则会限制画手的设计空间，应当避免。

</td>
</tr>
</table>

## 工作流程

|  | 步骤 | 内容 |
|:-:|---|---|
| **1** | **绘制首图** | 四个画手阅读论文正文，确定内容和构图，按印刷尺寸绘制，并根据打印效果反复修改 |
| **2** | **选定** | 作者并排查看四张图，选定一张 |
| **3** | **规划** | 确定正文其余图表的结论、数据、图表类型、宽度和配色 |
| **4** | **绘制其余图表** | 每张图表由两个画手绘制，实验图的两个画手分别采用一种规划的图表类型 |
| **5** | **打磨** | 原画手根据作者的意见修改；需要整体提升时，增加三个画手，分别侧重配色、层次和细节 |
| **6** | **校对** | 两个模型和一个脚本对照论文和数据检查，原画手修正确认的错误 |
| **7** | **安装** | 将图表、图注和重新生成图表的命令装入 LaTeX 源文件，作者查看编译后的页面 |
| **8** | **附录** | 附录图表从简，每张绘制一次，统一安装 |

图表以网页、Python 脚本或 LaTeX 表格的形式绘制，图片输出为嵌入字体的矢量 PDF。

## 快速开始

**1. 下载**

```bash
git clone https://github.com/xzx34/PaperDraw
```

**2. 安装**：向 agent 发出指令。

```text
阅读 PaperDraw 中的 INSTALL.md，完成安装。
```

工作流程和绘制说明已经固定，agent 在安装时根据本机环境编写模型接口并完成测试。仓库内置 Claude Code 和 Codex 的接口，支持订阅账号和 API key，其他模型按照相同的格式编写接口。一个模型家族即可运行，建议使用两个，以增加初稿之间的差异。

**3. 绘制**

```text
使用 PaperDraw，为 /path/to/paper 中的论文绘制首图。
```

| 项目 | 说明 |
|---|---|
| **运行环境** | macOS、Linux 或 WSL；Python 3.10 及以上版本；Chrome 或 Chromium；`tectonic` 或 `latexmk` |
| **论文准备** | 画手从论文和数据中取材，建议在方法和主要结果基本完整后开始绘制 |
| **资料授权** | 画手需要读取稿件和数据；首次调用前，agent 列出所用的模型服务，并征求作者同意 |
| **用量参考** | 示例中的四个初稿各用时 4 至 20 分钟，共输出约 20 万 token，输入约 870 万 token（含重复读取的上下文） |

## 参考图

仓库附带一张参考图，使用者可以自由替换或增加：

1. 选择自己欣赏的论文插图，以 PNG 格式放入 [`kinds/first-figure/pool/`](kinds/first-figure/pool)。
2. 在[首图说明](kinds/first-figure/guide.md)的表格中写明字体、长处和绘制时的注意事项。

参考图有多张时，各个画手以不同的参考图为主要学习对象。建议准备三到四张风格不同的参考图，使初稿的风格更加丰富。

## 审美偏好

全部偏好以文字形式保存，可以直接修改。

| 调整内容 | 修改位置 |
|---|---|
| 各类图表的视觉要求和禁止事项 | [`kinds/`](kinds) 中的四份说明 |
| 实验图表的规划原则 | [`roles/planner.md`](roles/planner.md) |
| 主对话遵循的总体标准 | [`STANDARDS.md`](STANDARDS.md) |
| 单篇论文的要求 | 论文目录下的 `figures/author.md` |

## 引用

仓库附带的参考图来自 TrustGen 项目。该项目对生成式基础模型的可信度进行了系统而全面的研究，工作非常出色，系统总览图在内容、配色、排版和字体上都达到了很高的水准。参考图即这张总览图（下列论文的图 5），依据 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 协议收录，该协议允许在注明出处的前提下使用和转载。对应的论文为：

> Yue Huang, Chujie Gao, Siyuan Wu, et al. **On the Trustworthiness of Generative Foundation Models: Guideline, Assessment, and Perspective.** *arXiv:2502.14296*, 2026. [[arXiv]](https://arxiv.org/abs/2502.14296)

```bibtex
@misc{huang2026trustworthinessgenerativefoundationmodels,
  title={On the Trustworthiness of Generative Foundation Models: Guideline, Assessment, and Perspective},
  author={Yue Huang and Chujie Gao and Siyuan Wu and Haoran Wang and Xiangqi Wang and Yujun Zhou and Yanbo Wang and Jiayi Ye and Jiawen Shi and Qihui Zhang and Yuchen Ma and Yuan Li and Han Bao and Zhaoyi Liu and Tianrui Guan and Xiaonan Luo and Dongping Chen and Zixiang Xu and Ruoxi Chen and Kehan Guo and Andy Zou and Bryan Hooi Kuen-Yew and Caiming Xiong and Elias Stengel-Eskin and Hongyang Zhang and Hongzhi Yin and Huan Zhang and Huaxiu Yao and Jaehong Yoon and Jieyu Zhang and Kai Shu and Kaijie Zhu and Ranjay Krishna and Swabha Swayamdipta and Taiwei Shi and Weijia Shi and Xiang Li and Yiwei Li and Yuexing Hao and Zhihao Jia and Zhize Li and Xiuying Chen and Zhengzhong Tu and Xiyang Hu and Tianyi Zhou and Jieyu Zhao and Lichao Sun and Furong Huang and Or Cohen Sasson and Prasanna Sattigeri and Anka Reuel and Max Lamparth and Yue Zhao and Nouha Dziri and Yu Su and Huan Sun and Heng Ji and Chaowei Xiao and Mohit Bansal and Nitesh V. Chawla and Jian Pei and Jianfeng Gao and Michael Backes and Philip S. Yu and Neil Zhenqiang Gong and Pin-Yu Chen and Bo Li and Dawn Song and Xiangliang Zhang},
  year={2026},
  eprint={2502.14296},
  archivePrefix={arXiv},
  primaryClass={cs.CY},
  url={https://arxiv.org/abs/2502.14296},
}
```

## 许可

本项目采用 [Apache License 2.0](LICENSE)。参考图采用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)（[图片出处](kinds/first-figure/pool/README.md)），`fonts/` 中的字体采用 SIL Open Font License 1.1，依赖项 PyMuPDF 采用 AGPL。
