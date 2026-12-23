"""daily-digest-lint：每日资讯摘要 JSON 离线校验器。"""

from .lint import (
    DEFAULT_CONFIG, aggregate_stats, build_index, cross_day_check,
    lint_digest, merge_config, normalize_title, normalize_url,
    render_json, render_markdown, sort_findings,
)

__version__ = "0.1.0"
__all__ = [
    "DEFAULT_CONFIG", "__version__", "aggregate_stats", "build_index",
    "cross_day_check", "lint_digest", "merge_config", "normalize_title",
    "normalize_url", "render_json", "render_markdown", "sort_findings",
]
