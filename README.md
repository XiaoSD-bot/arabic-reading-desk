# 阿语阅读台

面向中国现代标准阿拉伯语学习者的本地阅读与复习应用。导入老师的 Word 原稿后，原文保持主视图；选中阿语词语或句子，右侧会组合老师词表、本地词形分析和可选的 AI 语境讲解。值得记的内容可以连同原句进入生词本，并用间隔复习再次遇见。

## 第一版已经具备

- 导入 `.docx`、文字型 `.pdf`、`.pptx`、`.png`／`.jpg`、`.txt` 和 `.md`。
- 旧版 `.ppt` 会在本机安装 Microsoft PowerPoint 时自动转换为 `.pptx` 后导入；无 PowerPoint 时需先手动另存。
- PDF 保留页面图像、文字坐标、划词与黄色高亮；PPTX 读取文本框、表格、备注并显示为幻灯片阅读视图。
- 扫描 PDF、整页图片及 PPTX 中嵌入的图片文字使用本地 Tesseract OCR 兜底；普通电子文档优先读取原文字层，不重复 OCR。
- 自动识别 `序号—中文—阿拉伯语` 三列表格，把原文后的词表变成高优先级老师词库。
- 原文中央显示，右侧固定讲解栏；支持划词和划句，不依赖遮挡原文的悬浮弹窗。
- CAMeL Tools 在本机给出原形、词根、词性与前后缀分析候选。
- 右侧词卡顶部统一显示词典原形，复数、人称和属格代词收回到原形；原文保留实际词形。
- 如果默认词形选错，可以直接点选其他 CAMeL 候选；选择会持久保存，之后跨句子、跨文稿和重启仍会自动沿用。
- 划词后先即时返回本地结果；AI 在后台补充，不会阻塞老师释义和词形的显示。
- 可选接入任意兼容 OpenAI `/chat/completions` 的模型，只发送选中内容、所在句和本地候选。
- 默认“快速解释”只生成语境义、一条用法和一个短例句；“深入解释”按需补充搭配、语法与整句翻译。
- 快速模型与深入模型可分别配置，常规查词和困难语法可以使用不同模型。
- 生词按“原形 + 释义 + 词性”归并，同时保存实际遇到的词形、老师原句和文档位置。
- 点击词卡右上角星标即可收藏；高亮只对收藏该词的那份文稿生效，重新打开仍保留，其他文稿不会自动高亮。
- 基础间隔复习：忘记、模糊、想起、熟悉四档反馈；支持空格翻面与数字键 `1—4`。
- 导入文稿默认使用原文件名，并可在阅读台重命名；最近文稿以数字序号展示。
- 启动时静默检查 GitHub Release，设置页可手动检查更新；有新版本时显示安装包下载入口。
- SQLite 本地存储，AI Key 不写入前端代码，但会保存在本机数据库 `data/nur.db`。

## 打开应用

GitHub Releases 提供 Windows 64 位安装包：下载后运行 `阿语阅读台-1.2.0-win64-Setup.exe`，安装程序会创建桌面快捷方式，不需要单独安装 Python。安装版把文稿、生词和设置保存在 `%LOCALAPPDATA%\ArabicReadingDesk`。

Windows 下双击 `start.bat`。它会启动本地服务，并优先用 Edge 的应用窗口打开；没有应用窗口模式时退回 Chrome 或默认浏览器。

桌面快捷方式名为 `阿语阅读台`，通过 `launcher.vbs` 隐藏命令行窗口启动。若快捷方式被删除，可运行 `tools\create_desktop_shortcut.ps1` 重新创建。

首次运行：

1. 安装 Python 3.13（64 位）。
2. 双击 `start.bat`，或运行 `powershell -ExecutionPolicy Bypass -File .\setup.ps1`。
3. 首次安装会下载约 40 MB 的 CAMeL MSA 词形数据库。

手动启动：

```powershell
.\.venv\Scripts\python.exe app.py
```

默认地址是 `http://127.0.0.1:7860`，只监听本机。

重新构建 Windows 安装包：

```powershell
pip install -r requirements-build.txt
powershell -ExecutionPolicy Bypass -File .\tools\build_windows_package.ps1
```

构建脚本需要本机已安装 Inno Setup 6；PyInstaller 产物位于 `dist\`，最终安装包输出到 `release\`。

## 配置 AI 语境讲解

打开左侧“讲解设置”，填写：

- `Base URL`：例如 `https://api.deepseek.com/v1`，或本地 Ollama 的 OpenAI 兼容地址。
- `快速模型`：默认查词使用，例如当前 DeepSeek 接口提供的 `deepseek-flash`。
- `深入模型`：只有点击“深入”才使用；可以填写更强模型，留空则沿用快速模型。
- `API Key`：仅在本机使用。

也可以用环境变量 `NUR_AI_BASE_URL`、`NUR_AI_QUICK_MODEL`、`NUR_AI_DEEP_MODEL`、`NUR_AI_API_KEY`；旧版 `NUR_AI_MODEL` 仍兼容。环境变量优先于页面设置。

不配置模型时，老师词表和内置示范词库仍会给出可靠释义，CAMeL 仍会给出词形候选；没有本地释义的词只显示词形，并明确提示“尚未配置”，不会假装已经理解语境。配置模型后，没有老师释义的词会先显示词形，再由快速模型异步补充本句意思。

## 数据与实现

```text
app.py                 Flask 本地接口与桌面窗口启动
nur/documents.py       Word 原稿、表格与老师词表提取
nur/language.py        CAMeL 词形分析、归并和本地词库匹配
nur/ai.py              受约束的语境讲解、结构化输出与本地缓存
nur/review.py          生词、相遇记录和间隔复习
nur/db.py              SQLite 结构、内置示范材料和词库
static/                黑白灰阅读界面、荧光笔高亮与响应式交互
tests/test_app.py      API、导入、查词、生词与复习测试
```

设计上刻意区分了两类事实：

1. **语言事实**：原形、词根、词性优先来自 CAMeL 与本词典，通过 `/api/lookup` 即时返回。
2. **语境讲解**：通过 `/api/explain` 异步返回。模型只能从候选与老师释义中选义，再组织中文用法；若不确定必须降低置信度并标注。

这项区分也让复习卡保持稳定：同一个动词的不同变位归并到同一个原形；有歧义的词不会因为每次模型措辞不同而无限复制。

## 当前边界

- 旧版 `.doc` 需要先另存为 `.docx`；`.ppt` 自动转换依赖本机 Microsoft PowerPoint。暂不承诺手写阿语 OCR。
- Word 视图保留段落结构、方向、强调、标题和表格，但不是逐页像素还原打印版式。
- PDF 保留原页图像；PPTX 是文本、表格和备注的重排阅读视图，不会完整还原复杂动画、SmartArt 与装饰图片。
- OCR 主要面向印刷体；阿语元音符号可能识别不完整，低置信度文字不应直接当作可靠原文。
- 老师词表只对导入它的文稿生效；跨文稿的个人词库会在加入生词本后形成。
- 长句和短语的可靠释义依赖 AI；本地词形分析只对单词负责。
- 复习算法为轻量间隔调度，不等同于完整 Anki 规则；第一版没有导出 Anki 功能。

## 开源与许可

- [CAMeL Tools](https://github.com/CAMeL-Lab/camel_tools)：代码 MIT；本项目使用其 `calima-msa-r13` 现代标准阿语词形数据库，数据许可为 GPL v2。详见 `THIRD_PARTY_NOTICES.md`。
- 应用内置示范词条是为第一版手写的少量常用词，不替代正式出版的阿中词典。若将来分发正式词典数据，需要另行确认数据许可。

