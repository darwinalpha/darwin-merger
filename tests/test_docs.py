"""Contract tests for bilingual documentation and PyPI-safe links."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HAN = re.compile(r"[\u4e00-\u9fff]")


def test_english_docs_have_no_chinese_except_language_switch() -> None:
    targets = [
        ROOT / "README.md",
        ROOT / "docs" / "design.md",
        ROOT / "docs" / "select-stage-code-walkthrough.md",
        ROOT / "examples" / "README.md",
    ]
    for path in targets:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "简体中文" in line:
                continue
            assert not HAN.search(line), f"Chinese text in {path.name}:{number}"


def test_chinese_docs_exist() -> None:
    for path in (
        ROOT / "README.cn.md",
        ROOT / "docs" / "design.cn.md",
        ROOT / "docs" / "select-stage-code-walkthrough.cn.md",
        ROOT / "examples" / "README.cn.md",
    ):
        assert path.exists(), path
        assert HAN.search(path.read_text(encoding="utf-8"))


def test_root_readme_uses_absolute_language_links() -> None:
    english = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "](README.cn.md)" not in english
    assert "https://github.com/darwinalpha/darwin-merger/blob/main/README.cn.md" in english

    chinese = (ROOT / "README.cn.md").read_text(encoding="utf-8")
    assert "](README.md)" not in chinese
    assert "https://github.com/darwinalpha/darwin-merger/blob/main/README.md" in chinese
