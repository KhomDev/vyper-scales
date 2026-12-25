from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
DOCUMENTS = [ROOT / "README.md", *sorted((ROOT / "articles").glob("*.md"))]


def test_documents_name_the_license_the_project_declares():
    declared = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'license = "LicenseRef-MITNC-1.0"' in declared
    for document in DOCUMENTS:
        text = document.read_text(encoding="utf-8")
        assert "MITNC-1.0" in text, document.name
        assert not re.search(r"\bMIT\s+licensed", text), document.name


def test_article_quotes_the_shipped_verify_function():
    def code(text: str) -> list[str]:
        start = text.index("def verify(")
        body = text[start : text.index("return recovered == signer", start)]
        return [line for line in body.splitlines() if line.strip() and "#" not in line]

    router = ROOT / "examples" / "sig-matrix" / "contracts" / "SignatureRouter.vy"
    article = ROOT / "articles" / "03-signatures-are-a-compatibility-matrix-now.md"
    assert code(article.read_text(encoding="utf-8")) == code(router.read_text(encoding="utf-8"))
