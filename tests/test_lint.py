"""daily-digest-lint 全量单元测试与端到端测试。"""

from __future__ import annotations

from datetime import date
import json
from pathlib import Path
from typing import Any

import pytest

from daily_digest_lint import (
    DEFAULT_CONFIG, build_index, cross_day_check, lint_digest,
    merge_config, normalize_title, normalize_url,
)
from daily_digest_lint.cli import main

FIXED_TODAY = date(2026, 12, 20)
ALLOWED = ["AI", "科技", "互联网", "财经", "游戏", "社会"]


def _item(idx: int = 1, **over: Any) -> dict[str, Any]:
    base = {
        "title": f"虚构新闻标题编号{idx}",
        "tag": ALLOWED[(idx - 1) % len(ALLOWED)],
        "summary": f"这是第{idx}条完全虚构的示例摘要内容，用于离线测试。",
        "url": f"https://example.com/news/{idx}",
    }
    base.update(over)
    return base


def _digest(date_str: str = "2026-12-20", count: int = 6) -> dict[str, Any]:
    return {"date": date_str, "items": [_item(i) for i in range(1, count + 1)]}


def test_normalize_url_and_title_and_config() -> None:
    raw = (
        "HTTPS://Example.COM/News/Item/?utm_source=x&utm_medium=y"
        "&utm_campaign=z&utm_term=t&utm_content=c&utm_custom=1"
        "&fbclid=fb1&gclid=gc2&id=42&lang=zh#sec"
    )
    assert normalize_url(raw) == "https://example.com/News/Item?id=42&lang=zh"
    assert normalize_url("https://EXAMPLE.com/a/b///") == "https://example.com/a/b"
    assert normalize_url("  http://Example.com:8080/p/?id=1#top  ") == "http://example.com:8080/p?id=1"
    for bad in ("", "   ", "example.com/news/1", "https://", "not a url", "https://exa mple.com/a", "https://example.com:abc/a"):
        assert normalize_url(bad) is None

    assert normalize_title("  AI 新进展：2026 年大模型！ ") == "ai新进展2026年大模型"
    assert normalize_title("Hello, World! (Test) — 2026") == "helloworldtest2026"

    cfg = merge_config({"min_items": 10, "unknown_key": "ignored"})
    assert cfg["min_items"] == 10 and cfg["max_items"] == DEFAULT_CONFIG["max_items"]
    assert "unknown_key" not in cfg


def test_healthy_digest_zero_findings_and_stats() -> None:
    findings, stats = lint_digest(_digest("2026-12-20", 6), {"allowed_tags": ALLOWED}, "2026-12-20.json", FIXED_TODAY)
    assert findings == []
    assert stats["item_count"] == 6 and stats["date"] == "2026-12-20"
    assert stats["tag_distribution"] == {t: 1 for t in ALLOWED}
    assert stats["domain_counts"] == {"example.com": 6}
    assert 0 < stats["summary_length"]["min"] <= stats["summary_length"]["median"] <= stats["summary_length"]["max"]


def test_missing_and_empty_field_no_derived_errors() -> None:
    f_top, _ = lint_digest({"items": "not-a-list"}, filename="bad.json", today=FIXED_TODAY)
    assert [f["code"] for f in f_top] == ["missing-field", "missing-field"]
    assert all(f["level"] == "error" for f in f_top)

    d_miss = _digest(count=5)
    del d_miss["items"][0]["url"]
    f_miss, _ = lint_digest(d_miss, filename="m.json", today=FIXED_TODAY)
    assert [f["code"] for f in f_miss] == ["missing-field"] and "#1" in f_miss[0]["evidence"]

    d_emp = _digest(count=5)
    d_emp["items"][1]["title"], d_emp["items"][2]["tag"], d_emp["items"][3]["url"] = "   ", 123, ""
    f_emp, _ = lint_digest(d_emp, filename="e.json", today=FIXED_TODAY)
    assert [f["code"] for f in f_emp] == ["empty-field"] * 3
    assert all(f["level"] == "error" for f in f_emp)


@pytest.mark.parametrize("bad_date", ["2026-02-30", "2026/12/20", "2026-1-5", "20261220"])
def test_invalid_date(bad_date: str) -> None:
    findings, _ = lint_digest(_digest(bad_date, 5), filename="2026-12-20.json", today=FIXED_TODAY)
    assert [(f["level"], f["code"]) for f in findings] == [("error", "invalid-date")]


def test_date_and_count_and_tag_imbalance_rules() -> None:
    # future-date（晚于 today 触发，等于 today 不触发）
    f_fut, _ = lint_digest(_digest("2026-12-21", 5), filename="d.json", today=FIXED_TODAY)
    assert [(f["level"], f["code"]) for f in f_fut] == [("warning", "future-date")]
    assert lint_digest(_digest("2026-12-20", 5), filename="d.json", today=FIXED_TODAY)[0] == []

    # date-filename-mismatch（仅检查 basename，父目录不误报）
    f_mis, _ = lint_digest(_digest("2026-12-20", 5), filename="dir/2026-12-19_digest.json", today=FIXED_TODAY)
    assert [(f["level"], f["code"]) for f in f_mis] == [("warning", "date-filename-mismatch")]
    assert lint_digest(_digest("2026-12-20", 5), filename="2026-12-19/digest.json", today=FIXED_TODAY)[0] == []

    # count-out-of-range（偏少、偏多触发，边界不触发）
    assert [f["code"] for f in lint_digest(_digest(count=3), {"min_items": 5, "max_items": 10}, today=FIXED_TODAY)[0]] == ["count-out-of-range"]
    assert [f["code"] for f in lint_digest(_digest(count=7), {"min_items": 5, "max_items": 6}, today=FIXED_TODAY)[0]] == ["count-out-of-range"]
    assert lint_digest(_digest(count=5), {"min_items": 5, "max_items": 5}, today=FIXED_TODAY)[0] == []

    # tag-imbalance（>=5 且 >60% 触发；==60% 或 <5 条不触发）
    d_imb = _digest(count=5)
    for i in range(4):
        d_imb["items"][i]["tag"] = "AI"
    f_imb, _ = lint_digest(d_imb, {"tag_max_share": 0.6}, today=FIXED_TODAY)
    assert [(f["level"], f["code"]) for f in f_imb] == [("warning", "tag-imbalance")]
    d_imb["items"][3]["tag"] = "科技"
    assert lint_digest(d_imb, {"tag_max_share": 0.6}, today=FIXED_TODAY)[0] == []
    d_small = _digest(count=4)
    for it in d_small["items"]:
        it["tag"] = "AI"
    assert lint_digest(d_small, {"min_items": 1, "tag_max_share": 0.6}, today=FIXED_TODAY)[0] == []


@pytest.mark.parametrize("mut,cfg,expected", [
    ({"tag": "人工智能"}, {"allowed_tags": ALLOWED}, ("error", "unknown-tag")),
    ({"title": "测" * 21}, {"max_title_chars": 20}, ("warning", "title-too-long")),
    ({"summary": "摘" * 151}, {"max_summary_chars": 150}, ("warning", "summary-too-long")),
    ({"title": "相同文案", "summary": "  相同文案  "}, {}, ("warning", "summary-equals-title")),
    ({"url": "example.com/no-scheme"}, {}, ("error", "invalid-url")),
    ({"url": "http://example.com/plain"}, {"require_https": True}, ("warning", "non-https-url")),
])
def test_single_item_rules(mut: dict[str, Any], cfg: dict[str, Any], expected: tuple[str, str]) -> None:
    d = _digest(count=5)
    d["items"][0].update(mut)
    findings, _ = lint_digest(d, cfg, today=FIXED_TODAY)
    assert [(f["level"], f["code"]) for f in findings] == [expected]


def test_single_item_rule_boundaries() -> None:
    d = _digest(count=5)
    d["items"][0].update({"tag": "任意", "title": "测" * 20, "summary": "摘" * 150, "url": "HTTPS://example.com/ok"})
    assert lint_digest(d, {"allowed_tags": None, "max_title_chars": 20, "max_summary_chars": 150, "require_https": True}, today=FIXED_TODAY)[0] == []
    d["items"][0]["url"] = "http://example.com/ok"
    assert lint_digest(d, {"require_https": False}, today=FIXED_TODAY)[0] == []


def test_duplicate_url_title_and_sorting() -> None:
    d = _digest("2026-12-25", 5)
    d["items"][0]["url"] = "https://Example.COM/same/?utm_source=a&id=1#top"
    d["items"][3]["url"] = "https://example.com/same?id=1&fbclid=xyz"
    d["items"][1]["title"] = "AI 模型新突破：推理提速！"
    d["items"][2]["title"] = "ai 模型新突破 推理提速"
    findings, _ = lint_digest(d, today=FIXED_TODAY)
    assert [(f["level"], f["code"]) for f in findings] == [
        ("error", "duplicate-title"),
        ("error", "duplicate-url"),
        ("warning", "future-date"),
    ]
    assert "#3" in findings[0]["evidence"] and "#4" in findings[1]["evidence"]


def test_cross_day_duplicate_and_same_day() -> None:
    day1 = {"filename": "2026-12-19.json", "date": "2026-12-19", "items": [
        _item(1, title="首日独家科技快讯", url="https://example.com/news/rep?utm_source=a"),
        _item(2, title="首日游戏动态！", url="https://example.com/news/d1-game"),
    ]}
    day2 = {"filename": "2026-12-20.json", "date": "2026-12-20", "items": [
        _item(3, title="次日不同标题报道", url="https://example.com/news/rep?utm_campaign=b"),
        _item(4, title="首日游戏动态", url="https://example.com/news/d2-other"),
    ]}
    findings = cross_day_check([day2, day1])
    assert len(findings) == 2
    assert all(f["level"] == "warning" and f["code"] == "cross-day-duplicate" and "2026-12-19" in f["evidence"] for f in findings)

    same_a = {"filename": "am.json", "date": "2026-12-20", "items": [_item(1, url="https://example.com/same")]}
    same_b = {"filename": "pm.json", "date": "2026-12-20", "items": [_item(1, url="https://example.com/same")]}
    assert cross_day_check([same_a, same_b]) == []


def test_build_index_descending_and_grouped() -> None:
    d1 = {"date": "2026-12-19", "items": [_item(1, title="旧期科技", tag="科技", url="https://example.com/old")]}
    d2 = {"date": "2026-12-20", "items": [
        _item(2, title="新期AI", tag="AI", url="https://example.com/new-ai"),
        _item(3, title="新期财经", tag="财经", url="https://example.com/new-fin"),
    ]}
    md = build_index([d1, d2])
    assert md.index("## 2026-12-20") < md.index("## 2026-12-19")
    assert "### AI" in md and "### 财经" in md and "### 科技" in md
    assert "- [新期AI](https://example.com/new-ai)" in md and "- [旧期科技](https://example.com/old)" in md


def test_cli_demo_and_config_override(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    expected = {"unknown-tag", "summary-too-long", "duplicate-url", "non-https-url", "count-out-of-range"}
    assert main(["--demo", "--today", "2026-12-20"]) == 2
    out_md = capsys.readouterr().out
    assert all(c in out_md for c in expected)

    assert main(["--demo", "--format", "json", "--today", "2026-12-20"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"]["errors"] == 2 and payload["summary"]["warnings"] == 3 and payload["summary"]["files"] == 1
    assert {f["code"] for f in payload["findings"]} == expected
    assert payload["stats"]["total"]["item_count"] == 8
    assert {"tag_distribution", "summary_length", "domain_counts"} <= set(payload["stats"]["total"])

    custom_cfg = tmp_path / "relaxed.json"
    custom_cfg.write_text(json.dumps({"allowed_tags": None, "min_items": 1, "max_items": 20, "max_summary_chars": 500}), encoding="utf-8")
    assert main(["--demo", "--config", str(custom_cfg), "--format", "json", "--today", "2026-12-20"]) == 2
    assert {f["code"] for f in json.loads(capsys.readouterr().out)["findings"]} == {"duplicate-url", "non-https-url"}


def test_cli_exit_codes_0_1_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ok_file = tmp_path / "2026-12-20.json"
    ok_file.write_text(json.dumps(_digest("2026-12-20", 6), ensure_ascii=False), encoding="utf-8")
    assert main([str(ok_file), "--today", "2026-12-20"]) == 0
    assert "未发现问题" in capsys.readouterr().out

    warn_file = tmp_path / "warn.json"
    warn_file.write_text(json.dumps(_digest("2026-12-20", 3), ensure_ascii=False), encoding="utf-8")
    assert main([str(warn_file), "--today", "2026-12-20", "--fail-on", "error"]) == 0
    capsys.readouterr()
    assert main([str(warn_file), "--today", "2026-12-20", "--fail-on", "warning"]) == 2
    capsys.readouterr()

    # 退出码 1：文件不存在、损坏 JSON、配置非对象、参数错误
    assert main([str(tmp_path / "missing.json")]) == 1
    assert "missing.json" in capsys.readouterr().err

    broken = tmp_path / "broken.json"
    broken.write_text("{bad json", encoding="utf-8")
    assert main([str(broken)]) == 1
    assert "broken.json" in capsys.readouterr().err

    bad_cfg = tmp_path / "bad_rules.json"
    bad_cfg.write_text("[]", encoding="utf-8")
    assert main([str(ok_file), "--config", str(bad_cfg)]) == 1
    assert "bad_rules.json" in capsys.readouterr().err

    for bad_argv in (["--format", "xml", "--demo"], [], ["--demo", "--today", "2026-99-99"]):
        assert main(bad_argv) == 1
        capsys.readouterr()


def test_cli_index_out_and_no_side_effects(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    f1, f2 = tmp_path / "2026-12-19.json", tmp_path / "2026-12-20.json"
    d1, d2 = _digest("2026-12-19", 5), _digest("2026-12-20", 5)
    d2["items"][0].update({"url": "https://example.com/news/1?utm_source=repost", "title": "次日跟进的新标题"})
    for i in range(1, 5):
        d2["items"][i].update({"url": f"https://example.com/news/d2-{i}", "title": f"次日独立标题{i}"})
    raw1, raw2 = json.dumps(d1, ensure_ascii=False), json.dumps(d2, ensure_ascii=False)
    f1.write_text(raw1, encoding="utf-8")
    f2.write_text(raw2, encoding="utf-8")

    before = set(tmp_path.iterdir())
    assert main([str(f1), str(f2), "--today", "2026-12-20", "--format", "json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert any(f["code"] == "cross-day-duplicate" and "2026-12-19" in f["evidence"] for f in payload["findings"])
    assert set(tmp_path.iterdir()) == before and f1.read_text("utf-8") == raw1 and f2.read_text("utf-8") == raw2

    archive = tmp_path / "archive.md"
    assert main([str(f1), str(f2), "--today", "2026-12-20", "--index-out", str(archive)]) == 0
    capsys.readouterr()
    assert set(tmp_path.iterdir()) == before | {archive}
    text = archive.read_text(encoding="utf-8")
    assert text.index("## 2026-12-20") < text.index("## 2026-12-19")
    assert "### AI" in text and "[次日跟进的新标题](https://example.com/news/1?utm_source=repost)" in text
