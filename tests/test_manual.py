# SPDX-License-Identifier: Apache-2.0
"""The manual (``docs/bridgefex-manual.pdf``, built by ``scripts/build_manual.py``): what can go
wrong without anybody building it. The example library must keep generating, the sections of the
README that the manual includes must exist, and the PDF must be the one that the README links."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import bridgefex

ROOT = Path(__file__).resolve().parent.parent
MANUAL = ROOT / "docs" / "manual"
EXAMPLE = MANUAL / "example"
README = (ROOT / "README.md").read_text(encoding="utf-8")


@pytest.mark.usefixtures("libclang_loaded")
def test_the_example_of_the_manual_generates_for_every_language() -> None:
    options = bridgefex.Options(
        "shop",
        std="c++17",
        languages=("python", "csharp", "jvm", "jni", "rust"),
        annotations=(EXAMPLE / "annotations.toml",),
        verify=False,
    )
    files = bridgefex.generate([EXAMPLE / "catalog.h"], options).files
    for expected in (
        "c/catalog_c.h",
        "python/shop/catalog.py",
        "csharp/Shop/Catalog.cs",
        "jvm/shop/src/main/java/shop/catalog/Basket.java",
        "jni/shop/native/shop_jni.cpp",
        "rust/shop/src/catalog.rs",
    ):
        assert expected in files


def test_the_sections_of_the_readme_that_the_manual_includes_exist() -> None:
    template = (MANUAL / "manual.md.j2").read_text(encoding="utf-8")
    headings = {line[3:] for line in README.splitlines() if line.startswith("## ")}
    asked = re.findall(r'readme(?:_main|_sub)?\("([^"]+)"', template)
    assert asked
    for heading in asked:
        assert heading in headings, f"the README has no section '## {heading}'"


def test_the_readme_links_the_pdf_and_it_is_one() -> None:
    assert "(docs/bridgefex-manual.pdf)" in README
    pdf = ROOT / "docs" / "bridgefex-manual.pdf"
    assert pdf.is_file()
    assert pdf.read_bytes().startswith(b"%PDF-")
