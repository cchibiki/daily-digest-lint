"""daily-digest-lint 命令行入口。"""

from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
import sys
from typing import Any, Sequence

from . import __version__
from .lint import (
    _cross_day_check_indexed, _lint_digest_internal, aggregate_stats, build_index,
    merge_config, parse_iso_date, render_json, render_markdown, sort_findings,
)


class _CliArgumentError(Exception):
    """将 argparse 参数错误转为退出码 1。"""


class _LintArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        sys.stderr.write(f"参数错误: {message}\n")
        raise _CliArgumentError(message)


def _build_parser() -> _LintArgumentParser:
    p = _LintArgumentParser(prog="daily-digest-lint", description="每日资讯摘要 JSON 离线规则校验器与归档索引生成器。")
    p.add_argument("files", metavar="FILE", nargs="*", help="待校验的摘要 JSON 文件（多个可触发跨天去重）")
    p.add_argument("--config", metavar="RULES_JSON", help="规则配置 JSON 文件路径")
    p.add_argument("--format", choices=("markdown", "json"), default="markdown", help="报告格式：markdown 或 json")
    p.add_argument("--fail-on", choices=("error", "warning"), default="error", help="触发退出码 2 的最低级别")
    p.add_argument("--today", metavar="YYYY-MM-DD", help="基准日期（用于 future-date，默认当天）")
    p.add_argument("--index-out", metavar="ARCHIVE_MD", help="可选：写出按日期倒序排列的归档索引 Markdown")
    p.add_argument("--demo", action="store_true", help="运行内置演示数据（examples/demo_digest.json + examples/rules.json）")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def _resolve_demo_paths() -> tuple[Path, Path]:
    for base in (Path.cwd() / "examples", Path(__file__).resolve().parents[2] / "examples"):
        digest, rules = base / "demo_digest.json", base / "rules.json"
        if digest.is_file() and rules.is_file():
            return digest, rules
    base = Path.cwd() / "examples"
    return base / "demo_digest.json", base / "rules.json"


def _load_json_file(path: Path, display_name: str) -> Any:
    if not path.exists():
        raise FileNotFoundError(f"文件不存在: {display_name}")
    if path.is_dir():
        raise IsADirectoryError(f"目标路径是目录而非文件: {display_name}")
    try:
        raw_text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise OSError(f"读取文件失败 ({display_name}): {exc}") from exc
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 解析失败 ({display_name}): 第 {exc.lineno} 行第 {exc.colno} 列 - {exc.msg}") from exc


def _err(msg: str) -> int:
    sys.stderr.write(f"{msg}\n")
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 主入口，返回退出码 0 / 1 / 2。"""
    try:
        args = _build_parser().parse_args(argv)
    except _CliArgumentError:
        return 1
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 1

    today_date = parse_iso_date(args.today) if args.today is not None else date.today()
    if today_date is None:
        return _err(f"参数错误: --today 必须是合法的 YYYY-MM-DD 日期，收到 '{args.today}'")

    config_spec: tuple[Path, str] | None = (Path(args.config), args.config) if args.config else None
    if args.demo:
        if args.files:
            return _err("参数错误: --demo 不能与位置参数 FILE 同时使用")
        demo_digest, demo_rules = _resolve_demo_paths()
        input_specs = [(demo_digest, "examples/demo_digest.json")]
        config_spec = config_spec or (demo_rules, "examples/rules.json")
    else:
        if not args.files:
            return _err("参数错误: 请提供至少一个输入文件 FILE，或使用 --demo 运行演示")
        input_specs = [(Path(f), f) for f in args.files]

    raw_config: dict[str, Any] | None = None
    if config_spec is not None:
        try:
            loaded_cfg = _load_json_file(*config_spec)
        except (OSError, ValueError) as exc:
            return _err(f"错误: {exc}")
        if not isinstance(loaded_cfg, dict):
            return _err(f"错误: 配置文件顶层必须是 JSON 对象 ({config_spec[1]})")
        raw_config = loaded_cfg

    config = merge_config(raw_config)
    digests, file_reports, all_lengths = [], [], []
    for file_path, display_name in input_specs:
        try:
            data = _load_json_file(file_path, display_name)
        except (OSError, ValueError) as exc:
            return _err(f"错误: {exc}")
        findings, stats, lengths = _lint_digest_internal(data, config, display_name, today_date)
        file_reports.append({"findings": findings, "stats": stats})
        all_lengths.extend(lengths)
        digests.append({"filename": display_name, "data": data})

    if len(digests) > 1:
        for digest_idx, finding in _cross_day_check_indexed(digests):
            file_reports[digest_idx]["findings"].append(finding)
        for report in file_reports:
            report["findings"] = sort_findings(report["findings"])

    all_findings = sort_findings([f for r in file_reports for f in r["findings"]])
    stats = aggregate_stats([r["stats"] for r in file_reports], all_summary_lengths=all_lengths)
    renderer = render_json if args.format == "json" else render_markdown
    sys.stdout.write(renderer(file_reports, all_findings, stats, fail_on=args.fail_on))

    if args.index_out is not None:
        index_path = Path(args.index_out)
        try:
            index_path.parent.mkdir(parents=True, exist_ok=True)
            index_path.write_text(build_index(digests), encoding="utf-8")
        except OSError as exc:
            return _err(f"错误: 写入归档索引失败 ({args.index_out}): {exc}")

    errors = sum(1 for f in all_findings if f["level"] == "error")
    warnings = sum(1 for f in all_findings if f["level"] == "warning")
    return 2 if ((errors + warnings) > 0 if args.fail_on == "warning" else errors > 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())
