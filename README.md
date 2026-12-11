# 上市公司非结构化文本挖掘与学术特征提取引擎

把 A 股年报、美股 10-K/10-Q 切成 MD&A / 风险因素，并导出报告披露版本面板（Parquet、Stata、DuckDB）。

这是研究管线，不是投资建议。仓库里的词表是可编辑种子词。英文语气若要对齐 Loughran-McDonald，请自行放入官方主词典，不要把本仓库的种子词写成官方词表。

## 安装

```powershell
cd listed-filing-textmine
python -m venv .venv
.\.venv\Scripts\activate
pip install -e .
```

FinBERT 是可选项，不装也能跑词典法：

```powershell
pip install -e ".[finbert]"
```

扫描件 OCR 也是可选项，需要本机安装 Tesseract 和语言包：

```powershell
pip install -e ".[ocr]"
python scripts/batch_parse.py --input data/raw --output data/output --ocr --ocr-lang chi_sim+eng
```

## 在网页里做自己的表

```powershell
streamlit run app/dashboard.py
```

设置环境变量 `FILINGTEXT_DEMO_ONLY=1` 时只显示样本案例和下载。目前线上版保留「我的面板」，工作区所有访客共用，重新部署后清空。

左侧「我的面板」可以按代码和年份抓取，或上传已有 PDF / HTML。结果写到 `data/workspace/output/`，不会改样本案例里的数字。抓取在后台跑，刷新页面还能看到进度。超过 24 份需要确认，超过 200 份用下面的脚本。已下载的原文按 SHA1 留在 `data/cache/originals/`。

```powershell
python scripts/build_factor_panel.py --codes 600519,600276,600887 --start 2022 --end 2024 --out data/factor_panel
```

`data/factor_panel/output/panel_factor.dta` 用因子工作台的主键：`ticker`、`fiscal_year`、`fiscal_quarter`、`available_date`。年报的 `fiscal_quarter` 为 4。`announce_date` / `filing_date` 为巨潮公告日；`available_date` 为公告日 T+1，与东财 `NOTICE_DATE` 对齐。不要用 `fiscal_year` 单独做时点对齐。`pit_ready=0` 表示没有公告日。文本过短、边界可疑、指引句或同比长度跳变时，每千词和语气比率为空，计数仍在。

版本路线见 `CHANGELOG.md`。当前是 **0.10.3**。网页底部的「版本记录」显示同一份日志。

### 披露版本与历史时点

每份报告用 `report_id`（市场、代码、报告期、报告类型）标识，每次披露用 `version_id` 标识。首次披露和修订稿都保留，`filing_role` 为 `initial` 或 `restated`。10-Q 的三个季度各占一行。

- `panel_factor.parquet`：全部披露版本
- `panel_factor_initial.parquet`：每份报告只留首次披露
- `panel_factor_latest.parquet`：每份报告只留最新版本
- `filingtext.panel.to_factor(frame, view="latest", as_of="2024-04-01")`：只取截止日已经可见的版本

`--corpus-mode historical` 是默认值：TF-IDF 的文档频率、同比相似度和质量标记只用 `available_date` 当天及以前的文本。加入新一年的年报，不会改动历史行。`--corpus-mode descriptive` 用全样本，适合描述统计，`scripts/eval_text_factors.py` 会拒绝这种面板。没有公告日的行单独成组，`pit_ready=0`。

每次导出先写入输出目录下的 `runs/<run_id>/`，完成后再复制到根目录，`CURRENT.json` 指向当前快照。`run_manifest.json` 记录 git 提交、代码与词表哈希、每个输入文件的哈希和依赖版本。解析结果按文件缓存在 `.parse_cache`，`--force` 强制重算。


源码：https://github.com/hantrleko/listed-filing-textmine 。词典版本写在 `data_version` / 因子表的 `dictionary_version`。

长表是一章一行。`panel_wide.dta` 是一行一个报告披露版本（`report_id + version_id`）：`mda_*` 与 `risk_*` 分开，A 股 `stkcd` 为 6 位字符串。A 股的 `risk` 取 MD&A 中风险小节到下一个同级标题之间的文字，没有这一标题时 `risk_found` 为 0。核对后确认没有这一节的，`section_status` 为 `absent`，每千词留空，不是强度 0。讨论章节结束之后的「风险管理」「风险因素」也不写入 `risk`。`regression_readiness.csv` 用同一套主键标明这年能不能把每千词放进回归。

美股抓取要在页面里填写联系邮箱，只保存在本次会话。

网页同一时间只运行一个后台任务，可以取消；失败、部分完成或心跳超过 5 分钟的任务可以恢复，已下载的文件会复用。任务运行时不能上传或清空面板，清空前需要勾选确认。看板的「面板时序」可以按披露版本和历史截止日筛选预览并下载因子 CSV。

## 先跑通示例面板

示例文本是合成的，用来检查切分和字段，不能当真实披露。

```powershell
python -m filingtext.demo
streamlit run app/dashboard.py
```

输出在 `data/output/`：

- `panel.parquet` / `panel.dta` / `panel.duckdb`
- `diagnostics.json`：样本量、分市场覆盖、指标均值和分位数
- `trend_by_year.csv` 与 `trends.png`

看板有四块：词典高亮、词云、章节标题诊断、面板时序。临时词写在侧栏即可验证，不必先改词表文件。

## 批量解析

文件名建议 `{代码}_{年份}_{类型}`，例如 `000001_2023_annual.pdf`、`AAPL_2023_10K.htm`。目录里如果有 `manifest.csv`，会优先用它的代码、公司名、年份和市场。

```powershell
python scripts/batch_parse.py --input data/raw --workers 4 --output data/output
```

常用参数：

- `--market CN|US|AUTO`
- `--sections mda,risk`：A 股默认只取 `mda`；美股 10-K 默认 `mda` 与 `risk`
- `--lm D:\LM\LoughranMcDonald_MasterDictionary.csv`：用官方主词典覆盖英文语气
- `--finbert`：只对英文章节附加 FinBERT-tone 概率。全文按模型的 token 上限切块，三类概率按块长加权，`finbert_coverage` 为参与编码的文字占比。模型只在本地已有或首次使用时由 transformers 下载
- `--corpus-mode historical|descriptive`、`--force`、`--ocr`、`--ocr-lang`

多进程的解析函数在 `filingtext.parse_job`，不要把工人函数写进 `scripts/batch_parse.py`，否则 Windows 会反复启动自身。

## 抓取原文

巨潮不需要密钥。SEC 要求 User-Agent 里带联系邮箱。

```powershell
python scripts/fetch_reports.py cninfo --codes 000001,600519 --start 2022 --end 2024 --out data/raw
$env:EDGAR_USER_AGENT = "YourName your.email@university.edu"
python scripts/fetch_reports.py edgar --tickers AAPL --start 2022 --end 2024 --forms 10-K,10-Q --out data/raw
```

下载结果会追加到该目录的 `manifest.csv`，写入时加锁。文件先核对大小、PDF 头尾或 HTML 内容，再原子写入；网络失败会重试。巨潮文件名带公告类别、日期和地址哈希，EDGAR 文件名带报告期和 accession，修订稿（10-K/A、10-Q/A）单独保存。请自行控制频率；脚本在请求之间留有间隔。

## 章节怎么切

A 股识别「第X节」标题。`管理层讨论与分析` 优先于 `经营情况讨论与分析` 和旧格式的 `董事会报告`。目录行（点线或行末页码）不当正文起点。`社会责任` 这种没有「第X节」的小节标题不会把 MD&A 截断。

美股 10-K：`Item 1A` 为风险因素，`Item 7` 为 MD&A，在下一个 Item 处结束。10-Q 使用另一套编号：`Item 2` 才是 MD&A。文件名或正文出现 `10-Q` 时会自动切换。

PDF 会丢掉页眉页脚区域，并去掉跨页重复的短行和数字密集的表格行。

## 指标定义

内容词：中文为 jieba 词（已加入领域词），英文为字母词。标点和纯数字不计。

- `esg_count` / `digital_count` / `geopol_count`：词表命中次数。同一词表内长词优先，英文按词边界匹配，避免 `loss` 命中 `losses` 内部。
- `*_per_k`：命中次数 / 内容词数 × 1000
- `*_tfidf`：对词表中每个词，`tf = 次数 / 内容词数`，`idf = ln((N+1)/(df+1))+1`，再求和。`N` 和 `df` 来自本次成功解析、且非重复的章节样本
- `fog_index`：英文是 Gunning Fog，`0.4 × (词数/句数 + 100 × 三音节及以上词占比)`。中文是同结构的类比，`0.4 × (词数/句数 + 100 × 四字及以上词占比)`。`avg_sentence_len` 在中文样本里是每句汉字数
- `tone_net`：`(积极词数 - 消极词数) / 内容词数`。中文积极、消极词来自姚加权等（2021）正式用语词表，「风险」「下降」计入消极；不确定和诉讼仍是种子词，与正式词表重复的词从这两类里拿掉。匹配按整词，不按子串。否定看该词所在分句、该词之前：`没有改善` 计消极，不计积极。逗号会切开分句，顿号不会。英文仍是种子词，可用 Loughran-McDonald 覆盖
- `yoy_similarity`：同一市场、同一公司、同一章节、上一会计年度的 TF-IDF 余弦（去掉停用词）。没有上一年则为空
- `yoy_jaccard`：内容词集合的 Jaccard。停用词和单字不进集合
- `disclosure_drift`：`1 - yoy_similarity`
- `new_sentence_share`：本年句子里，对不上上年的句子所占比例。任一侧没有足够长的句子时为空

语气净值与披露漂移可以接到因子工作台的月末收益上，见 `scripts/eval_text_factors.py`。预注册方向分别是做多高语气、做多低漂移。当月少于 12 只股票，或有效月末不够 24 个月训练加 12 个月保留样本时，脚本只说明覆盖，不写收益。

因子表的本机只读接口：

```powershell
python -m filingtext.panel_api --root data/workspace/output
```

`/health`、`/panel/meta`、`/panel/factor.json` 和 `/panel/factor.parquet` 只绑定在 127.0.0.1。接口不返回章节正文。

同一披露版本的同一章节重复出现时，保留正文字数更长的一条参与 TF-IDF 和同比，另一条 `is_duplicate=1`。

## 大样本切分验收

```powershell
python scripts/run_sample_validation.py --per-cell 25 --workers 8
python scripts/score_sample_review.py data/validation/sample_v1/review_sheet.csv
```

抽样框是巨潮当前的 A 股名单（`frame.csv` 存一份快照）。按「板块 × 时期」分层：沪主板、深主板、创业板、科创板、北交所，乘以 2010–2014、2015–2019、2020–2024，板块开板以前的年份不抽。每格按固定种子打乱全部「公司 × 年度」，依次查询巨潮，没有年报的候选记为 `no_report` 并跳过，直到这一格接受 25 份。已退市公司不在名单里，结论只适用于现存上市公司。

每份年报跑一次章节切分，再用一个只看正文「第X节」标题（旧版年报看「八、董事会报告」这类一级标题）的定位做交叉核对。两者在 1 页误差内一致记为 `agree=1`。只能定位到旧版「董事会报告」时，只检查切分结果是否落在这一章里。这个一致率不是准确率：两种方法都可能错在同一处。

`review_sheet.csv` 按优先级排序：先是不一致或解析失败的行，再是无法核对的行，最后是一致的行。核对人打开 `pdf_link`，填写真实起止页 `true_mda_start` / `true_mda_end`，或者在 `mda_correct` 填 yes/no。重跑脚本不会清掉已经填写的内容。`score_sample_review.py` 只对已核对的行计分，按板块和时期给出准确率与 Wilson 95% 置信区间。

`data/validation/sample_v1/` 是 0.10.1 的一次结果（种子 20261211，300 份，原文 PDF 不入库）：管理层讨论找到 297 份，风险小节找到 262 份，可交叉核对的 294 份全部一致。修规则用的就是这 300 份，所以这里的一致率偏乐观。规则定稿后换种子 20261212 另抽 120 份（`data/validation/sample_holdout/`，每格 10 份，与前者重叠 6 份）：管理层讨论找到 117 份，风险小节 96 份，可核对的 117 份中 116 份一致。两组都尚未人工核对，不能当作准确率引用。

## 研究使用：局限与稳健性

写进论文方法部分时，建议如实报告下面几组数字（0.10.1，均未人工核验）：

| 验收集 | 规模 | 管理层讨论找到 | 风险小节找到 | 与独立标题定位一致 |
|---|---|---|---|---|
| 原验收集（白酒、银行、医药，2022–2024，人工核对页码） | 45 份 | 45/45 | — | 起止页在 1 页误差内 |
| 全 A 股分层随机抽样（修规则用的同一批） | 300 份 | 297（99.0%） | 262（87.3%） | 294/294 |
| 换种子另抽的留出样本 | 120 份 | 117（97.5%） | 96（80.0%） | 116/117（99.1%） |

- 「一致」是切分结果与另一种只看章名的定位方法给出同样的页码，两种方法可能错在同一处，所以不是准确率。大样本没有人工核对，不能写成「切分准确率 99%」。
- 抽样名单是现存上市公司，不含已退市公司。
- 风险小节漏得最多的是深主板和 2010–2014 年：风险写在「重要提示」里、正文不设标题，或者只列单项风险。扫描版年报需要 OCR，准确性没有验证。主题词表只做过单人抽检。

建议的稳健性做法：

1. 主变量用管理层讨论（`mda_*`），只保留 `mda_comparable=1` 的公司—年度。
2. 因子表里的 `risk_missing=1` 表示管理层讨论找到了、风险小节没找到。用风险变量时只用 `risk_found=1`，并另跑一遍剔除或控制 `risk_missing` 的结果。
3. 加入年份和板块固定效应（`fiscal_year`、`board`），吸收格式差异带来的系统性误差；再用年份×板块交互固定效应做一遍。

```powershell
python scripts/run_robustness.py --panel data/output/panel_factor.parquet --outcomes outcomes.csv --y roa --x mda_tone_net --controls size,lev
```

`outcomes.csv` 需要 `ticker`（或 `stkcd`）和 `fiscal_year`，再加因变量和控制变量。脚本默认每个公司—年度取首次披露版，输出四个口径：基准（年份+板块固定效应）、剔除风险小节缺失、控制风险缺失哑元、年份×板块固定效应，标准误按公司聚类。Stata 里对应的是 `reghdfe y x controls, absorb(fiscal_year board) vce(cluster ticker)`。
## 验收与人工标注

```powershell
python scripts/run_validation.py --offline --report data/validation/validation_0.10.0.csv
python scripts/sample_lexicon_audit.py --panel data/output/panel.parquet --out data/audit/sample.csv
python scripts/score_annotations.py --left a.csv --right b.csv --adjudications adj.csv --out data/audit/score.json
```

验收报告每行记录 `code_sha256`、`dictionary_sha256` 和 `source_sha256`，指纹与当前代码不一致时会重跑，`--force` 强制重跑。抽检样本按公司分成开发集和保留样本，`--out` 已存在时不覆盖。`score_annotations.py` 只对两人一致或已裁决的句子计分，并报告一致率和 Cohen's kappa。保留样本只用于评估，不用于扩词。

词表在 `src/filingtext/lexicons/`。改完重新跑批处理即可，看板侧栏的临时词只影响当次高亮。

## 测试

```powershell
pytest
```
