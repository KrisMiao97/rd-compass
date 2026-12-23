# R&D Compass · 研发罗盘

[General install ZIP v0.8.0](https://raw.githubusercontent.com/KrisMiao97/rd-compass/e10782188c1c7f02fc2a00c38244968b65a88d23/downloads/rd-compass-v0.8.0.zip) · [WorkBuddy manual upload ZIP v0.8.0](https://raw.githubusercontent.com/KrisMiao97/rd-compass/e10782188c1c7f02fc2a00c38244968b65a88d23/workbuddy/rd-compass-workbuddy-0.8.0.zip) · [WorkBuddy share (separate release channel)](https://www.workbuddy.cn/share/asset?shareCode=esemC6pAN0SejrTocd72G5&sig=wvpo9epwGbdBVx04)

[简体中文](README.md) · English · **v0.8.0**

**Explain why a product needs a technology, how existing approaches work and evolve, and which product changes are worth investigating.** Choose a report structure that fits the research question.

## Real case | Do you need to open the lid to clean the kettle filter?

**[Open the interactive report (Chinese)](https://htmlpreview.github.io/?https://github.com/KrisMiao97/rd-compass/blob/b98e532c4417757f80e1bcd86ad156ef80183ef6/docs/kettle/index.html)** · [Reproduce it with Codex](#install-and-try-a-first-prompt) · [GitHub text version](docs/kettle/README.md)

- **Remove the filter at the spout.** In [US5672274A](https://patents.google.com/patent/US5672274A/en), the filter lifts out from the top of the spout while the mounting frame stays on the kettle body.
- **Move the filter with the lid.** In [EP0676161A1](https://patents.google.com/patent/EP0676161A1/en), the lid supports the filter. Opening the lid moves the filter away from its engagement with the inner wall near the spout.

The demo compares maintenance steps and points to relevant claims and figures in the two published documents. Cleaning performance and service life would require measurements. The online case keeps its historical layout. Rebuild it locally with v0.8.0 to use the current layout.

## Install and try a first prompt

On Windows, install Codex and Python 3.10 or later. Run the following in PowerShell from an empty project folder. The script downloads the pinned ZIP and verifies SHA-256 before installation.

~~~powershell
if (Get-ChildItem -Force | Select-Object -First 1) {
    throw 'Open PowerShell in an empty project folder.'
}
$rdPackage = Join-Path ([IO.Path]::GetTempPath()) ("rd-compass-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $rdPackage -ErrorAction Stop | Out-Null
try {
    $rdZip = Join-Path $rdPackage 'rd-compass-v0.8.0.zip'
    Invoke-WebRequest 'https://raw.githubusercontent.com/KrisMiao97/rd-compass/e10782188c1c7f02fc2a00c38244968b65a88d23/downloads/rd-compass-v0.8.0.zip' -UseBasicParsing -OutFile $rdZip -ErrorAction Stop
    $rdExpected = 'd8f32dbb1c821d59ee7dba1183345c8aa716d5e29ebf6338559b4c152d664a09'
    if ((Get-FileHash -LiteralPath $rdZip -Algorithm SHA256 -ErrorAction Stop).Hash -ne $rdExpected) {
        throw 'R&D Compass ZIP checksum mismatch.'
    }
    $rdExtracted = Join-Path $rdPackage 'source'
    Expand-Archive -LiteralPath $rdZip -DestinationPath $rdExtracted -ErrorAction Stop
    New-Item -ItemType Directory -Path '.agents/skills' -ErrorAction Stop | Out-Null
    Copy-Item -LiteralPath (Join-Path $rdExtracted 'rd-compass') -Destination '.agents/skills/rd-compass' -Recurse -ErrorAction Stop
} finally {
    Remove-Item -LiteralPath $rdPackage -Recurse -Force
}
~~~

Open the same folder in Codex and send this prompt. The skill includes the case data, so you can reproduce it without a patent database account. [Chinese installation instructions](README.md#安装并试问).

```text
Use the project's $rd-compass skill to reproduce the kettle filter case from .agents/skills/rd-compass/assets/kettle-case.json. Keep both patent numbers and source links. Compare the routes when the lid must stay in place and when it can be opened. Run the skill's Python report generator, save the bundle to kettle-report, check its integrity, and give me the path to kettle-report/report.html.
```

<details>
<summary>Research exercise using the two patent publications</summary>

```text
Use $rd-compass to compare the electric-kettle filters in these two patents.
https://patents.google.com/patent/US5672274A/en
https://patents.google.com/patent/EP0676161A1/en
Explain where each filter sits, how water flows through it while pouring,
and how to remove it for cleaning. Compare cases where the lid must stay
in place and where it can be opened. Cite the relevant claims and figures,
and identify what performance measurements are still needed.
```

</details>

## Three research purposes

| Purpose | Main questions |
|---|---|
| Technical understanding and evolution | Product context, problems, dated disclosures, mechanisms and changes |
| R&D opportunity exploration | Proposed capabilities, comparisons, costs and conditions |
| Route comparison and project preparation | Trade-offs under stated goals and constraints, with a plan when requested |

Modes can be combined. Existing approaches and future opportunities are distinct, linked concepts. Research priority and a comparison baseline do not mean superior measured performance. A technical explanation does not automatically become a test assignment.

## A fictional demo

[Download the offline demo](docs/rd-compass-synthetic-demo.zip?raw=1) · [View the new synthetic input](rd-compass/assets/report-data.v2.example.json)

[![A synthetic filter-maintenance report with context, approaches, opportunities and evidence.](docs/preview.png)](docs/rd-compass-synthetic-demo.zip?raw=1)

Fixed and removable connections illustrate how maintenance access differs. All sources, identifiers and dates are fictional. Unzip and open `index.html` to explore the Chinese-language report without an account, API key or Python. The earlier humidifier input remains available for compatibility checks.

## What's new in v0.8.0

- Foresight reports organize findings by technical direction and decision criteria. They include structured trend charts, zoomable technical figures, and a separate source-reading catalog.
- Download embedded research data from a report or export a blank research workbook. Standard reports and earlier foresight formats remain supported.
- This release provides a general install ZIP, a WorkBuddy manual upload ZIP, and an updated fictional demo. The repository commits and package manifest identify the public release.

## Get started

Install the [rd-compass](rd-compass/) folder in an Agent Skills host. For WorkBuddy, use the [manual upload ZIP](workbuddy/rd-compass-workbuddy-0.8.0.zip?raw=1) or visit the [separately maintained share page](https://www.workbuddy.cn/share/asset?shareCode=esemC6pAN0SejrTocd72G5&sig=wvpo9epwGbdBVx04). Extraction and rendering have been tested. WorkBuddy client import remains unverified.

Use the skill independently or reuse records from [Patent Perspectives](https://github.com/KrisMiao97/patent-perspectives) or patent-batch-reader. Real research uses your material and authorized data sources. Instructions and report text are primarily Chinese; the WorkBuddy entry has bilingual discovery metadata.

Run these commands from the source checkout root with Python 3.10+. The demo goes into the adjacent `rd-compass-demo` directory. The release command reads the immutable `rd-compass` Git tree from the current commit. In a clean checkout with the same Python and zlib versions, it reproduces all five committed outputs byte for byte. Use the default command for writable local drafts, where it checks source files individually. The general install ZIP contains the skill directory.

```sh
python -B rd-compass/scripts/render_report.py rd-compass/assets/report-data.v2.example.json --bundle ../rd-compass-demo
python -B rd-compass/scripts/render_report.py --check-bundle ../rd-compass-demo
python -B -m unittest discover -s rd-compass/tests -v
python -B scripts/package_release.py --source-tree HEAD:rd-compass
```

All 209 automated tests passed on the extracted general install ZIP. The current synthetic demo was checked in Chromium at wide and narrow viewport sizes. Patent facts and reading quality require source review.

[Changelog](CHANGELOG.md) · [Data format](rd-compass/references/output-format.md) · [WorkBuddy listing copy](workbuddy/marketplace-copy.md)

## Package checksums

These ZIP files are pinned to commit **e10782188c1c7f02fc2a00c38244968b65a88d23**.

| Package | SHA-256 |
| --- | --- |
| [General install](https://raw.githubusercontent.com/KrisMiao97/rd-compass/e10782188c1c7f02fc2a00c38244968b65a88d23/downloads/rd-compass-v0.8.0.zip) | `d8f32dbb1c821d59ee7dba1183345c8aa716d5e29ebf6338559b4c152d664a09` |
| [WorkBuddy](https://raw.githubusercontent.com/KrisMiao97/rd-compass/e10782188c1c7f02fc2a00c38244968b65a88d23/workbuddy/rd-compass-workbuddy-0.8.0.zip) | `1e8e5b2f8bb300e3ff6641c08b50aa2ef2c0c5f4f36818f0362ca83c90c1916d` |
| [Offline demo](https://raw.githubusercontent.com/KrisMiao97/rd-compass/e10782188c1c7f02fc2a00c38244968b65a88d23/docs/rd-compass-synthetic-demo.zip) | `22deae2a60cf23bebd3f9a2395e845d47476b2c9796704729190f014e797dc5d` |
