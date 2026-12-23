"""每日资讯摘要离线校验引擎（纯函数，无文件 IO 与网络访问）。"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
import json
from pathlib import Path
import re
import statistics
import string
from typing import Any
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

DEFAULT_CONFIG: dict[str, Any] = {
    "allowed_tags": None, "min_items": 5, "max_items": 30,
    "max_title_chars": 80, "max_summary_chars": 280, "require_https": True, "tag_max_share": 0.6,
}

RULES: dict[str, tuple[str, str]] = {
    "missing-field": ("error", "补齐字段后重新生成"),
    "empty-field": ("error", "填写有效内容"),
    "invalid-date": ("error", "改成合法日期"),
    "future-date": ("warning", "检查日期是否写错"),
    "date-filename-mismatch": ("warning", "文件名与日期保持一致"),
    "count-out-of-range": ("warning", "调整条数到区间内"),
    "unknown-tag": ("error", "换成白名单内的标签"),
    "title-too-long": ("warning", "精简标题"),
    "summary-too-long": ("warning", "精简摘要"),
    "summary-equals-title": ("warning", "摘要要另写一句"),
    "invalid-url": ("error", "改成完整 URL"),
    "non-https-url": ("warning", "换成 https 链接"),
    "duplicate-url": ("error", "合并或替换重复链接"),
    "duplicate-title": ("error", "合并或改写标题"),
    "cross-day-duplicate": ("warning", "替换成当天的新内容"),
    "tag-imbalance": ("warning", "分散标签，别让一个标签垄断"),
}

REQUIRED_ITEM_FIELDS = ("title", "tag", "summary", "url")
LEVEL_ORDER = {"error": 0, "warning": 1}
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_TRACKING_PARAMS = frozenset({"fbclid", "gclid"})
_ASCII_PUNCT = frozenset(string.punctuation)


def merge_config(raw_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """合并用户配置与默认配置，忽略未知键。"""
    if not raw_config:
        return dict(DEFAULT_CONFIG)
    return {k: raw_config[k] if k in raw_config else v for k, v in DEFAULT_CONFIG.items()}


def parse_iso_date(value: str) -> date | None:
    """严格解析 YYYY-MM-DD 格式日期，非法日期返回 None。"""
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _coerce_today(today: date | str | None) -> date:
    if today is None:
        return date.today()
    if isinstance(today, date):
        return today
    parsed = parse_iso_date(today)
    if parsed is None:
        raise ValueError(f"无效的 today 日期: {today}")
    return parsed


def normalize_url(url: str) -> str | None:
    """规范化 URL：scheme/host 小写、去 fragment 与追踪参数、去尾斜杠；非法返回 None。"""
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        parsed = urlsplit(url.strip())
        scheme = parsed.scheme.lower()
        if not scheme or not parsed.netloc or any(ch.isspace() for ch in parsed.netloc):
            return None
        hostname, port = parsed.hostname, parsed.port
    except ValueError:
        return None
    if not hostname:
        return None

    host = hostname.lower()
    host_part = f"[{host}]" if ":" in host and not host.startswith("[") else host
    userinfo = "" if parsed.username is None else f"{parsed.username}{f':{parsed.password}' if parsed.password is not None else ''}@"
    netloc = f"{userinfo}{host_part}{f':{port}' if port is not None else ''}"
    query_pairs = [
        (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if not (k.lower().startswith("utm_") or k.lower() in _TRACKING_PARAMS)
    ]
    return urlunsplit((scheme, netloc, parsed.path.rstrip("/"), urlencode(query_pairs, doseq=True), ""))


def normalize_title(title: str) -> str:
    """规范化标题：去掉空白与标点符号并转小写。"""
    if not isinstance(title, str):
        return ""
    return "".join(
        ch.lower() for ch in title
        if not (ch.isspace() or ch in _ASCII_PUNCT or unicodedata.category(ch).startswith("P"))
    )


def _finding(code: str, message: str, evidence: str) -> dict[str, str]:
    level, suggestion = RULES[code]
    return {"level": level, "code": code, "message": message, "evidence": evidence, "suggestion": suggestion}


def sort_findings(findings: list[dict[str, str]]) -> list[dict[str, str]]:
    """按 level（error 在前）再按 code 排序。"""
    return sorted(findings, key=lambda f: (LEVEL_ORDER.get(f.get("level", ""), 99), f.get("code", "")))


def _summary_length_stats(lengths: list[int]) -> dict[str, int | float]:
    if not lengths:
        return {"min": 0, "median": 0, "max": 0}
    med = statistics.median(lengths)
    med = int(med) if isinstance(med, float) and med.is_integer() else med
    return {"min": min(lengths), "median": med, "max": max(lengths)}


def _make_stats(
    filename: str, date_str: str | None = None, item_count: int = 0,
    tags: Counter[str] | None = None, lengths: list[int] | None = None, domains: Counter[str] | None = None,
) -> dict[str, Any]:
    return {
        "file": filename, "date": date_str, "item_count": item_count,
        "tag_distribution": dict(tags) if tags else {},
        "summary_length": _summary_length_stats(lengths or []),
        "domain_counts": dict(domains) if domains else {},
    }


def _lint_digest_internal(
    data: Any, config: dict[str, Any] | None = None, filename: str = "<input>", today: date | str | None = None,
) -> tuple[list[dict[str, str]], dict[str, Any], list[int]]:
    cfg, today_date = merge_config(config), _coerce_today(today)
    findings: list[dict[str, str]] = []
    tag_counts, domain_counts, summary_lengths = Counter(), Counter(), []

    def add(code: str, msg: str, ev: str) -> None:
        findings.append(_finding(code, msg, ev))

    if not isinstance(data, dict):
        add("missing-field", "顶层结构不是 JSON 对象", f"{filename}: 顶层类型为 {type(data).__name__}")
        return sort_findings(findings), _make_stats(filename), summary_lengths

    date_str: str | None = None
    if "date" not in data or data["date"] is None:
        add("missing-field", "缺少顶层字段 date", f"{filename}: 缺少 date")
    elif not isinstance(data["date"], str) or not data["date"].strip():
        add("empty-field", "顶层字段 date 为空或类型不是字符串", f"{filename}: date={data['date']!r}")
    else:
        date_str = data["date"].strip()
        parsed_date = parse_iso_date(date_str)
        if parsed_date is None:
            add("invalid-date", "date 不是合法的 YYYY-MM-DD 日期", f"{filename}: date='{date_str}'")
        else:
            if parsed_date > today_date:
                add("future-date", f"date 晚于基准日期 {today_date.isoformat()}", f"{filename}: date='{date_str}' > today='{today_date.isoformat()}'")
            fn_dates = _DATE_RE.findall(Path(filename).name)
            if fn_dates and date_str not in fn_dates:
                add("date-filename-mismatch", "文件名中的日期与内容 date 不一致", f"{filename}: 文件名含 '{fn_dates[0]}'，但 date='{date_str}'")

    if "items" not in data or not isinstance(data["items"], list):
        add("missing-field", "缺少顶层字段 items 或 items 不是数组", f"{filename}: items 缺失或类型无效")
        return sort_findings(findings), _make_stats(filename, date_str), summary_lengths

    items = data["items"]
    item_count = len(items)
    min_items, max_items = cfg["min_items"], cfg["max_items"]
    if item_count < min_items or item_count > max_items:
        add("count-out-of-range", f"条目数量 {item_count} 不在允许区间 [{min_items}, {max_items}] 内", f"{filename}: items 数量为 {item_count}（要求 {min_items}-{max_items}）")

    allowed_tags = set(cfg["allowed_tags"]) if cfg["allowed_tags"] is not None else None
    max_title, max_summary, require_https, tag_max_share = (
        cfg["max_title_chars"], cfg["max_summary_chars"], bool(cfg["require_https"]), cfg["tag_max_share"],
    )
    seen_urls, seen_titles = {}, {}

    for idx, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            add("missing-field", "条目不是 JSON 对象", f"{filename} #{idx}: 条目类型为 {type(item).__name__}")
            continue
        valid: dict[str, str] = {}
        for field in REQUIRED_ITEM_FIELDS:
            if field not in item or item[field] is None:
                add("missing-field", f"条目缺少必填字段 {field}", f"{filename} #{idx}: 缺少字段 '{field}'")
            elif not isinstance(item[field], str) or not item[field].strip():
                add("empty-field", f"条目字段 {field} 为空或类型不是字符串", f"{filename} #{idx}: {field}={item[field]!r}")
            else:
                valid[field] = item[field]

        if "tag" in valid:
            tag_val = valid["tag"].strip()
            tag_counts[tag_val] += 1
            if allowed_tags is not None and tag_val not in allowed_tags:
                add("unknown-tag", f"标签 '{tag_val}' 不在允许白名单内", f"{filename} #{idx}: tag='{tag_val}'")

        if "title" in valid:
            title_val = valid["title"]
            if len(title_val) > max_title:
                add("title-too-long", f"标题长度 {len(title_val)} 超过上限 {max_title} 字符", f"{filename} #{idx}: 标题 {len(title_val)} 字（上限 {max_title}）")
            norm_t = normalize_title(title_val)
            if norm_t:
                if norm_t in seen_titles:
                    first = seen_titles[norm_t]
                    add("duplicate-title", f"标题与同文件第 {first} 条重复", f"{filename} #{idx}: 标题与 #{first} 规范化后重复（'{title_val.strip()}'）")
                else:
                    seen_titles[norm_t] = idx

        if "summary" in valid:
            summary_val = valid["summary"]
            summary_lengths.append(len(summary_val))
            if len(summary_val) > max_summary:
                add("summary-too-long", f"摘要长度 {len(summary_val)} 超过上限 {max_summary} 字符", f"{filename} #{idx}: 摘要 {len(summary_val)} 字（上限 {max_summary}）")

        if "title" in valid and "summary" in valid and valid["summary"].strip() == valid["title"].strip():
            add("summary-equals-title", "摘要内容与标题完全相同", f"{filename} #{idx}: summary 与 title 相同（'{valid['title'].strip()}'）")

        if "url" in valid:
            url_val = valid["url"]
            norm_u = normalize_url(url_val)
            if norm_u is None:
                add("invalid-url", "链接格式不合法，无法解析出 scheme 与 host", f"{filename} #{idx}: url='{url_val.strip()}'")
            else:
                parsed_u = urlsplit(norm_u)
                if parsed_u.hostname:
                    domain_counts[parsed_u.hostname] += 1
                if require_https and parsed_u.scheme != "https":
                    add("non-https-url", f"链接协议为 {parsed_u.scheme}，未采用 https", f"{filename} #{idx}: url='{url_val.strip()}'")
                if norm_u in seen_urls:
                    first = seen_urls[norm_u]
                    add("duplicate-url", f"链接与同文件第 {first} 条重复", f"{filename} #{idx}: 规范化 URL 与 #{first} 重复（{norm_u}）")
                else:
                    seen_urls[norm_u] = idx

    if item_count >= 5:
        for tag_name, count in tag_counts.items():
            share = count / item_count
            if share > tag_max_share:
                add("tag-imbalance", f"标签 '{tag_name}' 占比 {share:.1%} 超过上限 {tag_max_share:.0%}", f"{filename}: 标签 '{tag_name}' 出现 {count}/{item_count} 次（{share:.1%}）")

    stats = _make_stats(filename, date_str, item_count, tag_counts, summary_lengths, domain_counts)
    return sort_findings(findings), stats, summary_lengths


def lint_digest(
    data: Any, config: dict[str, Any] | None = None, filename: str = "<input>", today: date | str | None = None,
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """校验单期 digest 数据，返回 (findings, stats)。"""
    findings, stats, _ = _lint_digest_internal(data, config, filename, today)
    return findings, stats


def _extract_digest(entry: dict[str, Any], default_name: str) -> tuple[str, str | None, list[Any]]:
    filename = str(entry.get("filename") or entry.get("file") or default_name)
    src = entry.get("data") if isinstance(entry.get("data"), dict) else entry
    raw_date = src.get("date") if isinstance(src, dict) else None
    items = src.get("items") if isinstance(src, dict) else None
    return filename, raw_date.strip() if isinstance(raw_date, str) else None, items if isinstance(items, list) else []


def _item_keys(items: list[Any]) -> list[tuple[int, str | None, str, str]]:
    out: list[tuple[int, str | None, str, str]] = []
    for idx, item in enumerate(items, start=1):
        if isinstance(item, dict):
            norm_u = normalize_url(item.get("url")) if isinstance(item.get("url"), str) else None
            raw_t = item.get("title") if isinstance(item.get("title"), str) else ""
            out.append((idx, norm_u, normalize_title(raw_t), raw_t.strip()))
    return out


def _cross_day_check_indexed(digests: list[dict[str, Any]]) -> list[tuple[int, dict[str, str]]]:
    """按日期升序做跨天去重，返回 (digest_index, finding) 列表。"""
    grouped: dict[date, list[tuple[int, str, str, list[tuple[int, str | None, str, str]]]]] = defaultdict(list)
    for digest_idx, entry in enumerate(digests):
        if not isinstance(entry, dict):
            continue
        filename, date_str, items = _extract_digest(entry, f"<digest-{digest_idx + 1}>")
        parsed_date = parse_iso_date(date_str) if date_str else None
        if parsed_date is not None and date_str:
            grouped[parsed_date].append((digest_idx, filename, date_str, _item_keys(items)))

    seen_urls, seen_titles, results = {}, {}, []
    for current_date in sorted(grouped):
        day_entries = grouped[current_date]
        for digest_idx, filename, _, keyed in day_entries:
            for idx, norm_u, norm_t, raw_t in keyed:
                if norm_u and norm_u in seen_urls:
                    d0, f0, i0 = seen_urls[norm_u]
                    results.append((digest_idx, _finding("cross-day-duplicate", f"链接已在更早日期 {d0} 出现过", f"{filename} #{idx}: 首现日期 {d0}（{f0} #{i0}），重复 URL: {norm_u}")))
                elif norm_t and norm_t in seen_titles:
                    d0, f0, i0 = seen_titles[norm_t]
                    results.append((digest_idx, _finding("cross-day-duplicate", f"标题已在更早日期 {d0} 出现过", f"{filename} #{idx}: 首现日期 {d0}（{f0} #{i0}），重复标题: {raw_t}")))
        for _, filename, date_str, keyed in day_entries:
            for idx, norm_u, norm_t, _ in keyed:
                if norm_u:
                    seen_urls.setdefault(norm_u, (date_str, filename, idx))
                if norm_t:
                    seen_titles.setdefault(norm_t, (date_str, filename, idx))
    return results


def cross_day_check(digests: list[dict[str, Any]]) -> list[dict[str, str]]:
    """对多期摘要做跨天去重，返回排序后的 finding 列表。"""
    return sort_findings([f for _, f in _cross_day_check_indexed(digests)])


def aggregate_stats(per_file_stats: list[dict[str, Any]], all_summary_lengths: list[int] | None = None) -> dict[str, Any]:
    """汇总单文件与合计统计数据。"""
    total_tags, total_domains, total_items = Counter(), Counter(), 0
    for st in per_file_stats:
        total_items += int(st.get("item_count", 0))
        total_tags.update(st.get("tag_distribution", {}))
        total_domains.update(st.get("domain_counts", {}))
    if all_summary_lengths is not None:
        summary_len = _summary_length_stats(all_summary_lengths)
    else:
        valid = [st["summary_length"] for st in per_file_stats if st.get("item_count", 0) > 0 and st.get("summary_length")]
        med = statistics.median(s["median"] for s in valid) if valid else 0
        med = int(med) if isinstance(med, float) and med.is_integer() else med
        summary_len = {"min": min(s["min"] for s in valid), "median": med, "max": max(s["max"] for s in valid)} if valid else {"min": 0, "median": 0, "max": 0}
    return {
        "per_file": per_file_stats,
        "total": {
            "file_count": len(per_file_stats), "item_count": total_items,
            "tag_distribution": dict(total_tags), "summary_length": summary_len, "domain_counts": dict(total_domains),
        },
    }


def build_index(digests: list[dict[str, Any]]) -> str:
    """按日期倒序生成归档索引 Markdown，每期按标签分组列出可点击标题链接。"""
    entries: list[tuple[tuple[int, str], str, list[Any]]] = []
    for idx, entry in enumerate(digests):
        if isinstance(entry, dict):
            _, date_str, items = _extract_digest(entry, f"<digest-{idx + 1}>")
            parsed = parse_iso_date(date_str) if date_str else None
            key = (1, parsed.isoformat()) if parsed else (0, date_str or "")
            entries.append((key, parsed.isoformat() if parsed else (date_str or "未知日期"), items))

    entries.sort(key=lambda x: x[0], reverse=True)
    lines = ["# 每日资讯归档索引", ""]
    if not entries:
        return "\n".join(lines + ["暂无可归档的摘要数据。"]) + "\n"

    for _, heading_date, items in entries:
        lines.extend([f"## {heading_date}", ""])
        grouped: dict[str, list[tuple[str, str | None]]] = {}
        for item in items:
            if isinstance(item, dict):
                tag = item["tag"].strip() if isinstance(item.get("tag"), str) and item["tag"].strip() else "未分类"
                title = item["title"].strip() if isinstance(item.get("title"), str) and item["title"].strip() else "（无标题）"
                url = item["url"].strip() if isinstance(item.get("url"), str) and item["url"].strip() else None
                grouped.setdefault(tag, []).append((title, url))
        if not grouped:
            lines.extend(["暂无条目。", ""])
            continue
        for tag, tag_items in grouped.items():
            lines.extend([f"### {tag}", ""])
            lines.extend(f"- [{t}]({u})" if u else f"- {t}" for t, u in tag_items)
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _esc(text: str) -> str:
    return text.replace("|", "\\|").replace("\r\n", " ").replace("\n", " ")


def _build_summary(file_reports: list[dict[str, Any]], all_findings: list[dict[str, str]], fail_on: str) -> dict[str, Any]:
    errors = sum(1 for f in all_findings if f["level"] == "error")
    warnings = sum(1 for f in all_findings if f["level"] == "warning")
    triggered = (errors + warnings) > 0 if fail_on == "warning" else errors > 0
    return {
        "files": len(file_reports), "total_items": sum(int(r["stats"].get("item_count", 0)) for r in file_reports),
        "errors": errors, "warnings": warnings, "total_findings": len(all_findings),
        "fail_on": fail_on, "passed": not triggered,
    }


def render_markdown(
    file_reports: list[dict[str, Any]], all_findings: list[dict[str, str]], stats: dict[str, Any], fail_on: str = "error",
) -> str:
    """将校验结果渲染为 Markdown 报告。"""
    s = _build_summary(file_reports, all_findings, fail_on)
    status = "通过" if s["passed"] else "未通过"
    lines = ["# daily-digest-lint 校验报告", "", f"- 检查文件数：{s['files']} | 总条目数：{s['total_items']} | Error：{s['errors']} | Warning：{s['warnings']} | 结论：{status}（fail-on={fail_on}）", ""]
    for report in file_reports:
        st, findings = report["stats"], sort_findings(report["findings"])
        fe, fw = sum(1 for f in findings if f["level"] == "error"), sum(1 for f in findings if f["level"] == "warning")
        lines.extend([f"## 文件：{st['file']}", "", f"- 日期：{st.get('date') or '未知'} | 条数：{st['item_count']} | Error：{fe} | Warning：{fw}", ""])
        if not findings:
            lines.extend(["未发现问题。", ""])
        else:
            lines.extend(["| level | code | message | evidence | suggestion |", "|---|---|---|---|---|"])
            lines.extend("| " + " | ".join(_esc(str(f[k])) for k in ("level", "code", "message", "evidence", "suggestion")) + " |" for f in findings)
            lines.append("")

    total, sl = stats["total"], stats["total"]["summary_length"]
    tags_s = ", ".join(f"{k}: {v}" for k, v in total["tag_distribution"].items()) or "无"
    doms_s = ", ".join(f"{k}: {v}" for k, v in total["domain_counts"].items()) or "无"
    lines.extend(["## 统计摘要", "", f"- 合计条目数：{total['item_count']} | 摘要字数（min / median / max）：{sl['min']} / {sl['median']} / {sl['max']}", f"- 标签分布：{tags_s}", f"- 来源域名计数：{doms_s}"])
    if len(stats["per_file"]) > 1:
        lines.extend(["", "### 分文件统计", "", "| 文件 | 日期 | 条数 | 摘要字数 (min/median/max) | 标签分布 | 来源域名 |", "|---|---|---|---|---|---|"])
        for p in stats["per_file"]:
            psl = p["summary_length"]
            pt = ", ".join(f"{k}:{v}" for k, v in p["tag_distribution"].items()) or "无"
            pd = ", ".join(f"{k}:{v}" for k, v in p["domain_counts"].items()) or "无"
            lines.append(f"| {_esc(str(p['file']))} | {_esc(str(p.get('date') or '未知'))} | {p['item_count']} | {psl['min']}/{psl['median']}/{psl['max']} | {_esc(pt)} | {_esc(pd)} |")
    return "\n".join(lines) + "\n"


def render_json(
    file_reports: list[dict[str, Any]], all_findings: list[dict[str, str]], stats: dict[str, Any], fail_on: str = "error",
) -> str:
    """将校验结果渲染为 JSON 字符串。"""
    payload = {"summary": _build_summary(file_reports, all_findings, fail_on), "findings": sort_findings(all_findings), "stats": stats}
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
