from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .utils import normalize_text


@dataclass(slots=True)
class Classification:
    category: str
    focus_label: str
    confidence: float
    reason_short: str
    source: str


@dataclass(slots=True)
class Rule:
    match: str
    pattern: str
    category: str
    focus_label: str
    confidence: float
    reason: str


def _to_rule(raw: dict[str, Any]) -> Rule:
    return Rule(
        match=raw.get("match", "equals"),
        pattern=normalize_text(raw.get("pattern", "")),
        category=raw.get("category", "unknown"),
        focus_label=raw.get("focus_label", "unknown"),
        confidence=float(raw.get("confidence", 0.5)),
        reason=raw.get("reason", "rule-match"),
    )


def _is_match(value: str, rule: Rule) -> bool:
    candidate = normalize_text(value)
    pattern = rule.pattern

    if not pattern:
        return False
    if rule.match == "equals":
        return candidate == pattern
    if rule.match == "contains":
        return pattern in candidate
    if rule.match == "startswith":
        return candidate.startswith(pattern)
    if rule.match == "endswith":
        return candidate.endswith(pattern)
    if rule.match == "regex":
        return re.search(pattern, candidate) is not None
    return False


class RulesEngine:
    def __init__(self, rules_path: Path):
        raw = json.loads(rules_path.read_text(encoding="utf-8"))

        self.categories: list[str] = raw["categories"]
        self.focus_labels: list[str] = raw["focus_labels"]
        self.domain_rules = [_to_rule(r) for r in raw.get("domain_rules", [])]
        self.url_rules = [_to_rule(r) for r in raw.get("url_rules", [])]
        self.title_rules = [_to_rule(r) for r in raw.get("title_rules", [])]
        self.app_rules = [_to_rule(r) for r in raw.get("app_rules", [])]
        self.browser_apps = set(normalize_text(a) for a in raw.get("browser_apps", []))
        self.focus_session = raw.get("focus_session", {})

    def is_browser_app(self, app: str | None) -> bool:
        if not app:
            return False
        normalized = normalize_text(app)
        if normalized in self.browser_apps:
            return True
        return any(
            token in normalized for token in ("brave", "chrome", "firefox", "chromium")
        )

    def classify_tab(
        self, domain: str, url: str, title: str, path_pattern: str
    ) -> Classification | None:
        for rule in self.domain_rules:
            if _is_match(domain, rule):
                return Classification(
                    rule.category,
                    rule.focus_label,
                    rule.confidence,
                    rule.reason,
                    "rule",
                )

        for rule in self.url_rules:
            if _is_match(url, rule):
                return Classification(
                    rule.category,
                    rule.focus_label,
                    rule.confidence,
                    rule.reason,
                    "rule",
                )

        for rule in self.title_rules:
            if _is_match(title, rule):
                return Classification(
                    rule.category,
                    rule.focus_label,
                    rule.confidence,
                    rule.reason,
                    "rule",
                )

        for rule in self.url_rules:
            if _is_match(path_pattern, rule):
                return Classification(
                    rule.category,
                    rule.focus_label,
                    rule.confidence,
                    rule.reason,
                    "rule",
                )

        return None

    def classify_app(self, app: str, title: str) -> Classification:
        for rule in self.app_rules:
            if _is_match(app, rule):
                return Classification(
                    rule.category,
                    rule.focus_label,
                    rule.confidence,
                    rule.reason,
                    "rule",
                )
        for rule in self.title_rules:
            if _is_match(title, rule):
                return Classification(
                    rule.category,
                    rule.focus_label,
                    rule.confidence,
                    rule.reason,
                    "rule",
                )
        return Classification("unknown", "unknown", 0.0, "unclassified-app", "unknown")
