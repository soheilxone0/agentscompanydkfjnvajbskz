"""Regenerate the bundled Persian guide from its checked-in Markdown source.

Requires the pinned Markdown development dependency; no runtime dependency is
needed to serve the generated HTML. Use --check to detect a stale guide in CI.
Only the trusted repository source is rendered; this is not a user input API.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "docs" / "setup-windows-linux-gb10.fa.md"
DESTINATION = ROOT / "ai_company" / "ui" / "guide.html"

# These references point to source-distribution documentation, which is not
# served as a static file by an installed wheel. Keep them useful as plain text.
DOCUMENT_REFERENCES = {
    "[فهرست مجوزها](licenses.md)": "`docs/licenses.md`",
    "[اتصال زیرساخت](openagents-integration.md)": "راهنمای زیرساخت در پوشهٔ `docs`",
    "[مدل‌ها](models.md)": "`docs/models.md`",
    "[عملیات و بازیابی](operations.md)": "`docs/operations.md`",
}

HEADER = '''<!doctype html>
<!-- Generated from docs/setup-windows-linux-gb10.fa.md by scripts/build_guide.py. -->
<html lang="fa" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>راهنمای راه‌اندازی | راوینکا</title><link rel="stylesheet" href="/static/styles.css"><style>
body{font-size:14px;background:#f6f5fb}.guide-header{background:#fff;border-bottom:1px solid #e9e7f4;padding:16px 24px}.guide-header-inner{max-width:940px;margin:auto;display:flex;align-items:center;justify-content:space-between;gap:12px}.guide-brand{font-weight:700;letter-spacing:1.5px;direction:ltr;color:#4e3eac}.guide-header a{font-size:12px;text-decoration:none}.guide-layout{max-width:940px;margin:28px auto;padding:0 18px 60px}.guide-layout article{background:#fff;border:1px solid #eceaf4;border-radius:18px;padding:34px 42px;box-shadow:0 10px 30px #29244208;line-height:2.15}.guide-layout h1{font-size:25px;color:#33275e;line-height:1.6;margin:0 0 20px}.guide-layout h2{font-size:18px;margin:32px 0 12px;padding-top:18px;border-top:1px solid #efedf7}.guide-layout p,.guide-layout ul,.guide-layout ol{margin:12px 0;color:#555a70}.guide-layout li{margin:6px 0}.guide-layout blockquote{margin:22px 0;padding:15px 20px;background:#f4f1ff;border-right:4px solid #7766d2;border-radius:10px}.guide-layout pre{direction:ltr;text-align:left;white-space:pre;overflow:auto;background:#27243b;color:#f0eefa;padding:19px;border-radius:12px;line-height:1.7;font:13px/1.65 monospace}.guide-layout code{direction:ltr;unicode-bidi:embed;background:#f2f0fa;padding:2px 5px;border-radius:4px}.guide-layout pre code{background:transparent;padding:0;color:inherit}.guide-layout a{overflow-wrap:anywhere}.guide-layout img{max-width:100%}@media(max-width:600px){.guide-layout{margin:14px auto}.guide-layout article{padding:22px 19px}.guide-layout h1{font-size:20px}.guide-layout h2{font-size:16px}.guide-layout pre{font-size:12px}}
</style></head><body><header class="guide-header"><div class="guide-header-inner"><span class="guide-brand">RAVINQA</span><a href="/">← بازگشت به راوینکا</a></div></header><main class="guide-layout"><article>'''
FOOTER = "</article></main></body></html>\n"


def rendered_guide() -> str:
    source = SOURCE.read_text(encoding="utf-8")
    for original, replacement in DOCUMENT_REFERENCES.items():
        if original not in source:
            raise ValueError(f"Expected reference not found in guide source: {original}")
        source = source.replace(original, replacement)
    body = markdown.markdown(source, extensions=["fenced_code", "tables", "toc"])
    return HEADER + body + FOOTER


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if the committed HTML is stale")
    args = parser.parse_args()
    result = rendered_guide()
    if args.check:
        if not DESTINATION.exists() or DESTINATION.read_text(encoding="utf-8") != result:
            raise SystemExit("Bundled guide is stale; run python scripts/build_guide.py")
        print("Bundled guide is up to date")
    else:
        DESTINATION.write_text(result, encoding="utf-8")
        print(f"Wrote {DESTINATION.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
