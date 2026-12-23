# 研发罗盘 · R&D Compass

给研发罗盘一个产品问题、必须满足的条件和可核查的资料，它会把不同技术路线的工作方式、适用条件和待验证的问题整理成报告。可以从两件专利开始，也可以研究一条产品线的技术演进和研发机会。

## 真实案例｜清理水壶滤件，要先打开壶盖吗？

这个例子用两件真实公报来回答一个假设的设计问题。**如果要求用户清洗滤件时壶盖保持原位，哪种取件方式能满足这项要求？**

| 清洗时的约束 | 公报中的取件动作及选择依据 |
| --- | --- |
| 壶盖必须保持原位 | [US5672274A](https://patents.google.com/patent/US5672274A/en) 的滤件 44 插在连接框架 46 的槽里。握住滤件顶部向上抽，框架留在壶体上，壶盖可保持原位。见图 2、3、4A–4B。 |
| 允许先开盖 | 除了从壶嘴取出的路线，还可考虑 [EP0676161A1](https://patents.google.com/patent/EP0676161A1/en) 公开申请中图 2、9 所示的可拆结构。滤件装在盖上，开盖时随盖离开壶嘴内壁，随后可从盖上拆下。 |

**下一步怎么选？** 如果允许开盖，研发还要比较壶嘴上方的抽出空间和开盖所需空间，并测量清洗耗时、过滤效果或寿命。这两件公报能解释取件动作；要判断哪种更好用，还缺同等工况下的测试。

[核对两件公报的权利要求和附图](docs/kettle/README.md) · **[在线打开互动报告](https://htmlpreview.github.io/?https://github.com/KrisMiao97/rd-compass/blob/b98e532c4417757f80e1bcd86ad156ef80183ef6/docs/kettle/index.html)** · [在 Codex 复现案例](#安装并试问)

**[看两种滤件怎么取出来 · 专利产品三维图解](https://krismiao97.github.io/patent-review-kit/studio-kettle.html)**　转动模型，切换到“取出时”，观察固定框架、壶盖和滤件各自的位置。

[GitHub 通用安装包 v0.8.0](https://raw.githubusercontent.com/KrisMiao97/rd-compass/e10782188c1c7f02fc2a00c38244968b65a88d23/downloads/rd-compass-v0.8.0.zip) · [WorkBuddy 手动上传包 v0.8.0](https://raw.githubusercontent.com/KrisMiao97/rd-compass/e10782188c1c7f02fc2a00c38244968b65a88d23/workbuddy/rd-compass-workbuddy-0.8.0.zip) · [WorkBuddy 分享页（独立更新渠道）](https://www.workbuddy.cn/share/asset?shareCode=esemC6pAN0SejrTocd72G5&sig=wvpo9epwGbdBVx04)

简体中文 · [English](README.en.md) · **v0.8.0**

<details>
<summary>想扩查其他申请人采用的滤件结构？</summary>

已给的两篇公开文本足以复现本例。扩展到其他申请人或境外同族时，可提供更多公报，也可使用已有的授权检索来源。需要申请智慧芽 MCP 权限时，可从下方表单申请积分。已有权限可直接查看配置教程，按提示添加服务地址和 MCP Key，再检查客户端能否列出专利工具。

[申请智慧芽 MCP 积分（推广链接）](https://app-u.jingsocial.com/surl/dcbC6k7e) · [智慧芽 MCP 官方配置教程](https://open.zhihuiya.com/devportal/guides/mcp-installation)

</details>

## 安装并试问

在 Windows 上准备 Codex 和 Python 3.10 或更新版本。在空的项目文件夹中打开 PowerShell。脚本下载固定版本的 ZIP，校验 SHA-256 后安装技能。

~~~powershell
if (Get-ChildItem -Force | Select-Object -First 1) {
    throw '请在空的项目文件夹中运行安装命令。'
}
$rdPackage = Join-Path ([IO.Path]::GetTempPath()) ("rd-compass-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $rdPackage -ErrorAction Stop | Out-Null
try {
    $rdZip = Join-Path $rdPackage 'rd-compass-v0.8.0.zip'
    Invoke-WebRequest 'https://raw.githubusercontent.com/KrisMiao97/rd-compass/e10782188c1c7f02fc2a00c38244968b65a88d23/downloads/rd-compass-v0.8.0.zip' -UseBasicParsing -OutFile $rdZip -ErrorAction Stop
    $rdExpected = 'd8f32dbb1c821d59ee7dba1183345c8aa716d5e29ebf6338559b4c152d664a09'
    if ((Get-FileHash -LiteralPath $rdZip -Algorithm SHA256 -ErrorAction Stop).Hash -ne $rdExpected) {
        throw '研发罗盘 ZIP 的 SHA-256 不匹配。'
    }
    $rdExtracted = Join-Path $rdPackage 'source'
    Expand-Archive -LiteralPath $rdZip -DestinationPath $rdExtracted -ErrorAction Stop
    New-Item -ItemType Directory -Path '.agents/skills' -ErrorAction Stop | Out-Null
    Copy-Item -LiteralPath (Join-Path $rdExtracted 'rd-compass') -Destination '.agents/skills/rd-compass' -Recurse -ErrorAction Stop
} finally {
    Remove-Item -LiteralPath $rdPackage -Recurse -Force
}
~~~

在 Codex 打开同一个文件夹，新建对话并发送下面这段任务。

```text
请使用当前项目安装的 $rd-compass，读取 .agents/skills/rd-compass/assets/kettle-case.json，复现「取出水壶滤件，需要先打开壶盖吗？」案例。使用案例包已有证据，保留两件专利的公开号和来源，说明不移动壶盖、允许开盖两种条件下怎样选路线。请用 Skill 自带的 Python 脚本生成报告包到 kettle-report，并检查报告包的完整性。完成后给出 kettle-report/report.html 的打开路径。
```

打开 `kettle-report/report.html` 查看结果。这次练习自带案例材料，无需专利数据库账号。在线演示与复现报告使用同一份案例数据，在线保留历史版式，本地以 0.8.0 重建。

<details>
<summary>进阶练习：直接从两件公开专利做分析</summary>

```text
请用 $rd-compass 比较下面两件专利的电水壶滤件方案。
https://patents.google.com/patent/US5672274A/en
https://patents.google.com/patent/EP0676161A1/en
分别说明滤件装在哪里、倒水时水怎么经过滤网、清理时怎么取出。
对比必须保持壶盖原位和允许开盖两种情形，说明各条路线适用的条件。
给出对应权利要求和附图编号，并指出还缺哪些性能数据。
```

</details>

## 三种研究目的

| 目的 | 报告重点 |
|---|---|
| 技术理解与演进 | 产品背景、实际问题、技术时间、现有路线及其变化 |
| 研发机会探索 | 拟改善的能力、比较依据、代价与成立条件 |
| 路线比较与立项准备 | 明确目标和约束下的取舍，任务需要时单列验证安排 |

模式可以组合。现有技术路线与未来研发方向分别组织，不把每类专利自动变成一个机会，不默认写成试验任务书。研究优先、比较基准和性能优越使用不同依据。

## 无需账号的新版演示

[下载离线互动演示](docs/rd-compass-synthetic-demo.zip?raw=1) · [查看新版合成输入](rd-compass/assets/report-data.v2.example.json)

[![过滤与维护合成演示：产品背景、现有路线、候选方向和可回查证据。](docs/preview.png)](docs/rd-compass-synthetic-demo.zip?raw=1)

本例比较固定连接与可拆连接怎样影响滤面维护。材料、标识和日期全部虚构，用来演示阅读顺序、日期类型、证据定位，以及阅读状态和复核状态的区别。下载并解压后打开 `index.html`；查看页面不需要账号、API 密钥或 Python。旧版桌面加湿器数据仍保留用于兼容检查。

## v0.8.0 的变化

- 前瞻报告以技术方向和选法组织阅读，可查看结构化趋势图、放大蓝图附图，并打开独立逐件台账。
- 报告可下载内嵌研究数据，空白预研填写簿可单独导出。常规报告和历史前瞻格式继续可读。
- 提供通用安装包、WorkBuddy 手动上传包和新版合成演示。公开版本及校验以仓库提交和文件清单为准。

## 使用与更新

- **Agent Skills 宿主**：安装 [rd-compass](rd-compass/) 目录，使用 `$rd-compass` 或“研发罗盘”调用。
- **WorkBuddy**：使用[手动上传包](workbuddy/rd-compass-workbuddy-0.8.0.zip?raw=1)或访问[独立更新的分享页](https://www.workbuddy.cn/share/asset?shareCode=esemC6pAN0SejrTocd72G5&sig=wvpo9epwGbdBVx04)。包已做解压和渲染验证，客户端导入待验证。

可独立使用，也可复用 [专利棱镜](https://github.com/KrisMiao97/patent-perspectives) 和 patent-batch-reader 的材料、版本及实际阅读记录。真实检索依赖宿主的已授权来源，不会因安装技能获得数据库权限。

## 本地生成与检查

在源码仓根目录使用 Python 3.10+。合成演示写到仓库旁的 `rd-compass-demo` 目录。正式打包从当前提交的不可变 `rd-compass` Git 树读取源码。干净检出使用同版本的 Python 和 zlib 可复建与提交逐字节一致的五项产物。无参打包适合本地可写草稿，源码按文件复查。通用 ZIP 提供技能目录。

```sh
python -B rd-compass/scripts/render_report.py rd-compass/assets/report-data.v2.example.json --bundle ../rd-compass-demo
python -B rd-compass/scripts/render_report.py --check-bundle ../rd-compass-demo
python -B -m unittest discover -s rd-compass/tests -v
python -B scripts/package_release.py --source-tree HEAD:rd-compass
```

通用安装包解压后通过 209 项自动测试。新版合成演示已用 Chromium 检查宽屏与窄屏。专利事实和阅读质量按对应的原件复核流程核验。

[研究工作流](rd-compass/references/research-workflow.md) · [设计规范](rd-compass/DESIGN.md) · [数据约定](rd-compass/references/output-format.md) · [版本记录](CHANGELOG.md) · [WorkBuddy 双语文案](workbuddy/marketplace-copy.md)

## 下载校验

三份 ZIP 均固定到提交 **e10782188c1c7f02fc2a00c38244968b65a88d23**。

| 文件 | SHA-256 |
| --- | --- |
| [通用安装包](https://raw.githubusercontent.com/KrisMiao97/rd-compass/e10782188c1c7f02fc2a00c38244968b65a88d23/downloads/rd-compass-v0.8.0.zip) | `d8f32dbb1c821d59ee7dba1183345c8aa716d5e29ebf6338559b4c152d664a09` |
| [WorkBuddy 手动上传包](https://raw.githubusercontent.com/KrisMiao97/rd-compass/e10782188c1c7f02fc2a00c38244968b65a88d23/workbuddy/rd-compass-workbuddy-0.8.0.zip) | `1e8e5b2f8bb300e3ff6641c08b50aa2ef2c0c5f4f36818f0362ca83c90c1916d` |
| [离线演示](https://raw.githubusercontent.com/KrisMiao97/rd-compass/e10782188c1c7f02fc2a00c38244968b65a88d23/docs/rd-compass-synthetic-demo.zip) | `22deae2a60cf23bebd3f9a2395e845d47476b2c9796704729190f014e797dc5d` |
