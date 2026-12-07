"""Automated WCAG 2.1 AA contrast, HTML semantics, and Python code-quality tests."""

from __future__ import annotations

import re
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = ROOT / "src"
TESTS_ROOT = ROOT / "tests"
WEB_ROOT = SRC_ROOT / "medchain" / "web"


def _srgb_luminance(hex_color: str) -> float:
    clean = hex_color.lstrip("#")
    rgb = [int(clean[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1 = _srgb_luminance(fg_hex)
    l2 = _srgb_luminance(bg_hex)
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


class _AccessibilityHtmlInspector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.lang = ""
        self.landmarks: set[str] = set()
        self.h1_count = 0
        self.labels_for: set[str] = set()
        self.form_control_ids: list[str] = []
        self.tabs: list[tuple[str, str]] = []
        self.panel_ids: set[str] = set()
        self.tables = 0
        self.captions = 0
        self.has_skip_link = False
        self.has_live_region = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k: (v or "") for k, v in attrs}
        if tag == "html":
            self.lang = attr_map.get("lang", "")
        if tag in {"header", "nav", "main", "footer"}:
            self.landmarks.add(tag)
        if tag == "h1":
            self.h1_count += 1
        if tag == "a" and "skip-link" in attr_map.get("class", ""):
            self.has_skip_link = True
        if attr_map.get("aria-live") == "polite":
            self.has_live_region = True
        if tag == "label" and attr_map.get("for"):
            self.labels_for.add(attr_map["for"])
        if tag in {"select", "input", "textarea"} and attr_map.get("id"):
            self.form_control_ids.append(attr_map["id"])
        if attr_map.get("role") == "tab":
            self.tabs.append((attr_map.get("id", ""), attr_map.get("aria-controls", "")))
        if attr_map.get("role") == "tabpanel" and attr_map.get("id"):
            self.panel_ids.add(attr_map["id"])
        if tag == "table":
            self.tables += 1
        if tag == "caption":
            self.captions += 1


class AccessibilityAndQualityTests(unittest.TestCase):
    def test_html_wcag_semantics_and_form_labels(self) -> None:
        html_text = (WEB_ROOT / "index.html").read_text(encoding="utf-8")
        inspector = _AccessibilityHtmlInspector()
        inspector.feed(html_text)

        self.assertEqual(inspector.lang, "en")
        self.assertEqual(inspector.h1_count, 1)
        self.assertEqual(inspector.landmarks, {"header", "nav", "main", "footer"})
        self.assertTrue(inspector.has_skip_link)
        self.assertTrue(inspector.has_live_region)
        self.assertEqual(inspector.tables, inspector.captions)
        for control_id in inspector.form_control_ids:
            self.assertIn(control_id, inspector.labels_for)
        self.assertGreaterEqual(len(inspector.tabs), 5)
        for _, target_panel in inspector.tabs:
            self.assertIn(target_panel, inspector.panel_ids)

    def test_wcag_aa_contrast_ratios_in_standard_and_high_contrast_themes(self) -> None:
        css_text = (WEB_ROOT / "styles.css").read_text(encoding="utf-8")
        self.assertIn("prefers-reduced-motion: reduce", css_text)
        self.assertIn(":focus-visible", css_text)

        vars_by_theme: dict[str, str] = {}
        root_match = re.search(r":root\s*\{([^}]+)\}", css_text)
        hc_match = re.search(r"\[data-theme=\"high-contrast\"\]\s*\{([^}]+)\}", css_text)
        self.assertIsNotNone(root_match)
        self.assertIsNotNone(hc_match)
        vars_by_theme["standard"] = root_match.group(1) if root_match else ""
        vars_by_theme["high_contrast"] = hc_match.group(1) if hc_match else ""

        pairs = [
            ("--text", "--surface"),
            ("--text-muted", "--surface"),
            ("--primary-text", "--primary"),
            ("--critical-fg", "--critical-bg"),
            ("--high-fg", "--high-bg"),
            ("--moderate-fg", "--moderate-bg"),
            ("--healthy-fg", "--healthy-bg"),
        ]
        for theme_name, block in vars_by_theme.items():
            tokens = dict(re.findall(r"(--[a-z-]+):\s*(#[0-9a-fA-F]{6})", block))
            for fg_var, bg_var in pairs:
                ratio = _contrast_ratio(tokens[fg_var], tokens[bg_var])
                self.assertGreaterEqual(
                    ratio,
                    4.5,
                    f"{theme_name} {fg_var} on {bg_var} contrast {ratio:.2f} < 4.5:1",
                )

    def test_frontend_modules_are_modular_and_xss_safe(self) -> None:
        for asset in ("api.js", "render.js", "app.js"):
            js_path = WEB_ROOT / asset
            self.assertTrue(js_path.is_file(), f"Missing modular JS file: {asset}")
            content = js_path.read_text(encoding="utf-8")
            self.assertNotRegex(content, r"\.innerHTML\s*=")
            self.assertNotRegex(content, r"insertAdjacentHTML")
            self.assertNotIn("eval(", content)

    def test_all_python_files_comply_with_100_char_line_limit(self) -> None:
        violations: list[str] = []
        for py_file in list(SRC_ROOT.rglob("*.py")) + list(TESTS_ROOT.rglob("*.py")):
            for lineno, line in enumerate(py_file.read_text(encoding="utf-8").splitlines(), 1):
                if len(line) > 100:
                    violations.append(f"{py_file.name}:{lineno} ({len(line)} chars)")
        self.assertEqual(violations, [], f"Line length > 100 violations: {violations}")


if __name__ == "__main__":
    unittest.main()
