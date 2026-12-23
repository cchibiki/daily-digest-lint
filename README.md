# daily-digest-lint

`daily-digest-lint` 是一个零运行时依赖的命令行离线校验器，用于对 AI 生成的每日资讯摘要 JSON 按可配置规则逐条验收（条数、标签白名单、标题与摘要长度、链接合法性、同日及跨天去重、标签分布），输出 Markdown / JSON 报告，并可选生成按日期倒序排列的归档索引文档。

## 快速开始（复制即可运行）

先在项目根目录安装可编辑包（需 Python 3.10+）：

```powershell
.venv\Scripts\python.exe -m pip install -e .
```

运行内置演示数据（读取 `examples/demo_digest.json` 与 `examples/rules.json`）：

```powershell
.venv\Scripts\daily-digest-lint.exe --demo
```

说明：

- 演示数据中预置了 2 条 `error`（`unknown-tag`、`duplicate-url`）与 3 条 `warning`（`count-out-of-range`、`non-https-url`、`summary-too-long`），因此在默认的 `--fail-on error` 下退出码为 **2**。
- 调整 `--fail-on` 阈值后的表现：
  - `--fail-on error`（默认）：仅当出现 `error` 级问题时返回 `2`；若仅有 `warning` 或无问题，返回 `0`。
  - `--fail-on warning`：只要出现 `error` 或 `warning` 任一级别问题即返回 `2`；仅当零问题时返回 `0`。
- 若同时传入 `--demo` 与 `--config <path>`，以用户显式指定的 `--config` 配置文件为准。

## 命令行用法

```text
daily-digest-lint FILE [FILE...] [--config rules.json] [--format markdown|json]
                        [--fail-on error|warning] [--today YYYY-MM-DD]
                        [--index-out archive.md] [--demo] [--version]
```

常用示例：

```powershell
# 输出 JSON 格式报告
.venv\Scripts\daily-digest-lint.exe --demo --format json

# 校验多期文件（自动触发跨天去重）并生成归档索引
.venv\Scripts\daily-digest-lint.exe 2026-12-19.json 2026-12-20.json --config examples/rules.json --index-out archive.md

# 指定基准日期用于 future-date 校验
.venv\Scripts\daily-digest-lint.exe 2026-12-20.json --today 2026-12-20
```

## 输入 JSON 格式

工具仅接受固定的单期摘要 JSON 对象结构：

```json
{
  "date": "2026-12-20",
  "items": [
    {
      "title": "星尘实验室公布轻量级端侧推理模型基准测试",
      "tag": "AI",
      "summary": "星尘实验室发布面向移动端设备的轻量推理模型，内存占用降低约三成。",
      "url": "https://example.com/news/stardust-edge-model"
    }
  ]
}
```

字段说明：

| 字段 | 类型 | 说明 |
|---|---|---|
| `date` | `string` | 摘要日期，格式必须为合法的 `YYYY-MM-DD` |
| `items` | `array` | 资讯条目数组，每个元素为对象 |
| `items[].title` | `string` | 条目标题（非空字符串） |
| `items[].tag` | `string` | 条目标签（非空字符串） |
| `items[].summary` | `string` | 条目摘要（非空字符串） |
| `items[].url` | `string` | 来源链接（非空字符串，需包含合法 scheme 与 host） |

## 校验规则表（共 16 条）

| code | level | 判定条件 | 修复建议 |
|---|---|---|---|
| `missing-field` | `error` | 顶层缺 `date`/`items` 或类型不对；或 `items` 某条缺 `title`/`tag`/`summary`/`url` 任一字段 | 补齐字段后重新生成 |
| `empty-field` | `error` | 上述字段为字符串但去首尾空白后为空，或类型不是字符串 | 填写有效内容 |
| `invalid-date` | `error` | `date` 不是合法的 `YYYY-MM-DD` 日期（格式错误或非法日期如 `2026-02-30`） | 改成合法日期 |
| `future-date` | `warning` | `date` 晚于 `--today` 指定日期（缺省为运行当天） | 检查日期是否写错 |
| `date-filename-mismatch` | `warning` | 输入文件名（basename）含 `YYYY-MM-DD` 且与内容 `date` 不一致（仅 `date` 合法时检查） | 文件名与日期保持一致 |
| `count-out-of-range` | `warning` | `items` 条数 `< min_items` 或 `> max_items` | 调整条数到区间内 |
| `unknown-tag` | `error` | `allowed_tags` 非 `null` 且 `tag` 不在白名单内 | 换成白名单内的标签 |
| `title-too-long` | `warning` | `len(title) > max_title_chars`（按字符数计算） | 精简标题 |
| `summary-too-long` | `warning` | `len(summary) > max_summary_chars`（按字符数计算） | 精简摘要 |
| `summary-equals-title` | `warning` | 去首尾空白后 `summary == title` | 摘要要另写一句 |
| `invalid-url` | `error` | `url` 无法解析出合法的 scheme 与 host | 改成完整 URL |
| `non-https-url` | `warning` | `require_https` 为真且链接 scheme 不是 `https`（大小写不敏感） | 换成 https 链接 |
| `duplicate-url` | `error` | 同一文件内两条及以上条目的规范化 URL 相同（去 fragment、`utm_*`/`fbclid`/`gclid` 与尾斜杠） | 合并或替换重复链接 |
| `duplicate-title` | `error` | 同一文件内两条及以上条目的规范化标题相同（去空白与标点、转小写） | 合并或改写标题 |
| `cross-day-duplicate` | `warning` | 多文件输入时，当前期 URL 或标题（规范化后）已在更早日期的某期出现（同日期多文件不算跨天） | 替换成当天的新内容 |
| `tag-imbalance` | `warning` | 条数 `>= 5` 且单一标签条数 / 总条数 `> tag_max_share` | 分散标签，别让一个标签垄断 |

## 规则配置（`rules.json`）

通过 `--config rules.json` 传入规则配置 JSON 对象；只需写出要覆盖的键，未提供的键自动使用默认值，未知键会被忽略。

| 配置键 | 默认值 | 说明 |
|---|---|---|
| `allowed_tags` | `null` | 允许的标签白名单数组；`null` 表示不限制 |
| `min_items` | `5` | 每期最少条目数 |
| `max_items` | `30` | 每期最多条目数 |
| `max_title_chars` | `80` | 标题最大字符数 |
| `max_summary_chars` | `280` | 摘要最大字符数 |
| `require_https` | `true` | 是否要求链接使用 `https` 协议 |
| `tag_max_share` | `0.6` | 单一标签最大占比（条数 `>= 5` 时生效） |

每日热点式示例（即 `examples/rules.json`）：

```json
{
  "allowed_tags": ["AI", "科技", "互联网", "财经", "游戏", "社会"],
  "min_items": 15,
  "max_items": 20,
  "max_summary_chars": 150
}
```

## 退出码

| 退出码 | 含义 | 触发条件 |
|---|---|---|
| `0` | 校验通过 | 运行完成且未触发 `--fail-on` 阈值（例如无问题，或仅存在 `warning` 且 `--fail-on error`） |
| `1` | 运行或参数错误 | 输入/配置文件不存在、JSON 解析失败、配置文件结构非法或 CLI 参数非法（报错信息包含文件名） |
| `2` | 校验未通过 | 触发 `--fail-on` 阈值（默认 `error`：存在 error 级问题；`warning`：存在 error 或 warning 级问题） |

## 边界说明

- **只验收，不生成**：不抓取新闻、不调用大模型、不补全缺失字段或改写摘要内容。
- **完全离线，不联网**：只使用 Python 标准库做本地规则校验，不访问网络、不探活外部 URL。
- **不修改输入文件**：本工具只读输入文件与配置文件，不会修改任何配置或输入文件；仅在用户显式指定 `--index-out <path>` 时才会写出该归档索引文件，不指定 `--index-out` 时不创建或修改任何文件。

## 示例输出片段

执行 `.venv\Scripts\daily-digest-lint.exe --demo` 后的 Markdown 报告片段：

```markdown
# daily-digest-lint 校验报告

- 检查文件数：1 | 总条目数：8 | Error：2 | Warning：3 | 结论：未通过（fail-on=error）

## 文件：examples/demo_digest.json

- 日期：2026-12-20 | 条数：8 | Error：2 | Warning：3

| level | code | message | evidence | suggestion |
|---|---|---|---|---|
| error | duplicate-url | 链接与同文件第 4 条重复 | examples/demo_digest.json #5: 规范化 URL 与 #4 重复（https://example.com/news/yunfan-sync-launch） | 合并或替换重复链接 |
| error | unknown-tag | 标签 '人工智能' 不在允许白名单内 | examples/demo_digest.json #1: tag='人工智能' | 换成白名单内的标签 |
| warning | count-out-of-range | 条目数量 8 不在允许区间 [15, 20] 内 | examples/demo_digest.json: items 数量为 8（要求 15-20） | 调整条数到区间内 |
| warning | non-https-url | 链接协议为 http，未采用 https | examples/demo_digest.json #6: url='http://example.com/news/winter-indie-showcase' | 换成 https 链接 |
| warning | summary-too-long | 摘要长度 161 超过上限 150 字符 | examples/demo_digest.json #3: 摘要 161 字（上限 150） | 精简摘要 |

## 统计摘要

- 合计条目数：8 | 摘要字数（min / median / max）：41 / 44 / 161
- 标签分布：人工智能: 1, AI: 1, 科技: 2, 互联网: 1, 财经: 1, 游戏: 1, 社会: 1
- 来源域名计数：example.com: 8
```
