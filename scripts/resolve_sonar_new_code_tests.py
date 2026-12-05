#!/usr/bin/env python3
"""Resolve lightweight pytest set for Sonar new-code coverage runs."""

from __future__ import annotations

import argparse
import ast
import json
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import NamedTuple

LIGHT_BLOCKED_MARKERS = (
    "integration",
    "requires_docker",
    "requires_docker_compose",
    "performance",
    "smoke",
    "manual_llm",
    "requires_stack",
    "live_venom",
    "live_model",
    "unsafe_direct_runtime",
)

PRIORITY_TEST_ORDER = (
    "tests/test_core_nervous_system.py",
    "tests/test_model_registry_split_modules.py",
    "tests/test_system_llm_service.py",
    "tests/test_memory_graph_service.py",
    "tests/test_academy_training_service.py",
    "tests/test_academy_file_resolution_service.py",
)

_PRIORITY_INDEX = {path: idx for idx, path in enumerate(PRIORITY_TEST_ORDER)}

SLOW_FASTLANE_MARKER = "slow_fastlane_exempt"
SLOW_FASTLANE_PATH_PATTERNS = (
    "integration",
    "benchmark",
    "test_core_nervous_system.py",
)
DEFAULT_COVERAGE_FLOOR_FILE = Path("config/coverage-file-floor.txt")
# A mere module reference can be a mock; pin the test that executes this floor target.
COVERAGE_FLOOR_TEST_OVERRIDES = {
    "venom_core/core/orchestrator/task_pipeline/context_builder.py": "tests/test_runtime_registry_contracts.py",
    "venom_core/skills/mcp/skill_adapter.py": "tests/test_runtime_registry_translation_contracts.py",
}

SLEEP_RE = re.compile(r"(?:time|asyncio)\.sleep\(\s*([0-9]+(?:\.[0-9]+)?)\s*\)")


class CandidateInfo(NamedTuple):
    path: str
    source_rank: int
    estimated_seconds: float
    domain: str
    legacy_targeted: bool
    selection_reason: tuple[str, ...]


def load_test_catalog(path: str | Path | None) -> dict[str, dict[str, object]]:
    if not path:
        return {}
    catalog_path = Path(path)
    if not catalog_path.exists():
        return {}
    try:
        payload = json.loads(catalog_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(payload, dict):
        return {}
    tests = payload.get("tests", [])
    if not isinstance(tests, list):
        return {}
    out: dict[str, dict[str, object]] = {}
    for item in tests:
        if not isinstance(item, dict):
            continue
        path_value = str(item.get("path", "")).strip()
        if not path_value:
            continue
        out[path_value] = item
    return out


def _module_path_to_domain(path: str) -> str | None:
    if not (path.startswith("venom_core/") and path.endswith(".py")):
        return None
    lowered = path.lower()
    token_map = {
        "academy": "academy",
        "agent": "agents",
        "api/routes": "api",
        "audit": "audit",
        "bootstrap": "bootstrap",
        "control_plane": "control_plane",
        "docker": "docker",
        "environment": "environment",
        "governance": "governance",
        "knowledge": "knowledge",
        "memory": "memory",
        "model": "models",
        "node": "nodes",
        "onnx": "runtime",
        "orchestrator": "orchestrator",
        "provider": "providers",
        "queue": "tasks",
        "runtime": "runtime",
        "scheduler": "tasks",
        "security": "security",
        "skill": "skills",
        "system": "system",
        "task": "tasks",
        "translation": "translation",
        "workflow": "workflow",
    }
    for token, domain in token_map.items():
        if token in lowered:
            return domain
    return None


def _changed_domains(changed_files: list[str]) -> set[str]:
    domains: set[str] = set()
    for path in changed_files:
        domain = _module_path_to_domain(path)
        if domain:
            domains.add(domain)
    return domains


def _allowed_lanes_from_catalog(entry: dict[str, object] | None) -> set[str]:
    if not entry:
        return set()
    lanes = entry.get("allowed_lanes", [])
    if not isinstance(lanes, list):
        return set()
    return {str(x).strip() for x in lanes if str(x).strip()}


def _catalog_value(
    entry: dict[str, object] | None, key: str, default: object
) -> object:
    if not entry:
        return default
    value = entry.get(key, default)
    return value if value is not None else default


def load_coverage_floor_targets(path: Path = DEFAULT_COVERAGE_FLOOR_FILE) -> list[str]:
    if not path.exists():
        return []
    targets: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "," in line:
            target = line.split(",", 1)[0].strip()
        elif ":" in line:
            target = line.split(":", 1)[0].strip()
        else:
            target = line
        if target:
            targets.append(target)
    return targets


def read_group(path: Path) -> list[str]:
    if not path.exists():
        return []
    tests: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        item = raw.strip()
        if not item or item.startswith("#"):
            continue
        tests.append(item)
    return tests


def git_changed_files(diff_base: str) -> list[str]:
    cmd = ["git", "diff", "--name-only", f"{diff_base}...HEAD"]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "git diff failed")
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def all_test_files() -> list[str]:
    return sorted(
        str(path).replace("\\", "/") for path in Path("tests").rglob("test_*.py")
    )


def collect_changed_tests(changed_files: list[str]) -> set[str]:
    return {
        path
        for path in changed_files
        if path.startswith("tests/")
        and path.endswith(".py")
        and Path(path).name.startswith("test_")
    }


def related_tests_for_modules(
    changed_files: list[str], test_files: list[str]
) -> set[str]:
    related: set[str] = set()
    test_set = set(test_files)
    has_rg = shutil.which("rg") is not None

    for path in changed_files:
        if not (path.startswith("venom_core/") and path.endswith(".py")):
            continue

        module_path = path[:-3].replace("/", ".")
        module_stem = Path(path).stem
        direct_candidate = f"tests/test_{module_stem}.py"
        if direct_candidate in test_set:
            related.add(direct_candidate)

        if has_rg:
            rg_full = subprocess.run(
                [
                    "rg",
                    "-l",
                    "--fixed-strings",
                    module_path,
                    "tests",
                    "-g",
                    "**/test_*.py",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            for line in rg_full.stdout.splitlines():
                if line:
                    related.add(line.strip().replace("\\", "/"))

            rg_stem = subprocess.run(
                [
                    "rg",
                    "-l",
                    "--fixed-strings",
                    module_stem,
                    "tests",
                    "-g",
                    "**/test_*.py",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            for line in rg_stem.stdout.splitlines():
                if line:
                    related.add(line.strip().replace("\\", "/"))
        else:
            for test_path in test_files:
                path_obj = Path(test_path)
                if not path_obj.exists():
                    continue
                try:
                    text = path_obj.read_text(encoding="utf-8")
                except Exception:
                    continue
                if module_path in text or module_stem in text:
                    related.add(test_path)

    return related


def _imported_modules(path: str) -> set[str]:
    """Read exact import targets without importing or executing test code."""
    try:
        tree = ast.parse(Path(path).read_text(encoding="utf-8"), filename=path)
    except (OSError, UnicodeError, SyntaxError):
        return set()
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            modules.add(node.module)
            modules.update(f"{node.module}.{alias.name}" for alias in node.names)
    return modules


def direct_tests_for_modules(
    changed_files: list[str], test_files: list[str]
) -> set[str]:
    """Retain tests directly tied to changed modules before applying the time budget."""
    modules = {
        path[:-3].replace("/", ".")
        for path in changed_files
        if path.startswith("venom_core/") and path.endswith(".py")
    }
    direct_names = {f"tests/test_{name.rsplit('.', 1)[-1]}.py" for name in modules}
    dependency_inputs = {
        "config/dependency-profiles.json",
        "scripts/bootstrap_dependency_profile.py",
        "scripts/dev/dependency_profiles.py",
    }
    if any(
        path in dependency_inputs
        or path.startswith(
            ("requirements/locks/", "tests/fixtures/dependency_profiles/")
        )
        or (path.startswith("requirements") and path.endswith(".txt"))
        for path in changed_files
    ):
        direct_names.add("tests/test_dependency_profiles.py")
    # Nested modules often have package-prefixed test names. Their actual imports
    # establish a direct dependency regardless of timing history or filename.
    return {
        path
        for path in test_files
        if path in direct_names
        or (modules and modules.intersection(_imported_modules(path)))
    }


def is_light_test(path: str) -> bool:
    file_path = Path(path)
    try:
        tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=path)
    except (OSError, UnicodeError, SyntaxError):
        # An unreadable or malformed test cannot be safely classified.
        return False

    pytest_names = {"pytest"}
    mark_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "pytest":
                    pytest_names.add(alias.asname or "pytest")
        elif isinstance(node, ast.ImportFrom) and node.module == "pytest":
            for alias in node.names:
                if alias.name == "mark":
                    mark_names.add(alias.asname or "mark")

    def is_mark_namespace(node: ast.AST) -> bool:
        return (
            isinstance(node, ast.Name)
            and node.id in mark_names
            or isinstance(node, ast.Attribute)
            and node.attr == "mark"
            and isinstance(node.value, ast.Name)
            and node.value.id in pytest_names
        )

    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and node.attr in LIGHT_BLOCKED_MARKERS
            and is_mark_namespace(node.value)
        ):
            return False
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "getattr"
            and len(node.args) >= 2
            and is_mark_namespace(node.args[0])
            and isinstance(node.args[1], ast.Constant)
            and node.args[1].value in LIGHT_BLOCKED_MARKERS
        ):
            return False
    return True


def _has_marker(path: str, marker_name: str) -> bool:
    p = Path(path)
    if not p.exists():
        return False
    content = p.read_text(encoding="utf-8")
    return f"pytest.mark.{marker_name}" in content


def _sleep_total_seconds(path: str) -> float:
    p = Path(path)
    if not p.exists():
        return 0.0
    total = 0.0
    for match in SLEEP_RE.findall(p.read_text(encoding="utf-8")):
        try:
            total += float(match)
        except ValueError:
            continue
    return total


def is_fast_safe_test(path: str) -> bool:
    if not is_light_test(path):
        return False
    if _has_marker(path, SLOW_FASTLANE_MARKER):
        return False

    lowered = path.lower()
    if any(pattern in lowered for pattern in SLOW_FASTLANE_PATH_PATTERNS):
        return False

    # Ogranicz testy ze znaczącymi sleepami do pełnej ścieżki testowej.
    if _sleep_total_seconds(path) > 2.0:
        return False

    return True


def _junit_classname_to_test_path(classname: str) -> str | None:
    parts = classname.split(".")
    if not parts or parts[0] != "tests":
        return None
    if parts[-1].startswith("test_"):
        return "/".join(parts) + ".py"
    if len(parts) >= 2:
        return "/".join(parts[:-1]) + ".py"
    return None


def load_junit_timings(xml_path: str | None) -> dict[str, float]:
    if not xml_path:
        return {}
    path = Path(xml_path)
    if not path.exists():
        return {}

    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return {}

    totals: dict[str, float] = {}
    for tc in root.iter("testcase"):
        classname = tc.attrib.get("classname", "")
        test_path = _junit_classname_to_test_path(classname)
        if not test_path:
            continue
        try:
            sec = float(tc.attrib.get("time", "0") or "0")
        except ValueError:
            sec = 0.0
        totals[test_path] = totals.get(test_path, 0.0) + max(sec, 0.0)
    return totals


def estimate_test_cost(path: str, timings: dict[str, float]) -> float:
    if path in timings:
        return max(timings[path], 0.2)

    lowered = path.lower()
    cost = 0.8
    if "integration" in lowered:
        cost += 12.0
    if "benchmark" in lowered:
        cost += 18.0
    if "test_core_nervous_system.py" in lowered:
        cost += 50.0

    sleep_total = _sleep_total_seconds(path)
    if sleep_total > 0:
        cost += min(sleep_total * 2.5, 60.0)

    if _has_marker(path, SLOW_FASTLANE_MARKER):
        cost += 120.0

    return cost


def coverage_floor_anchor_tests(
    tests: list[str],
    timings: dict[str, float],
    *,
    floor_targets: list[str] | None = None,
    exclude_slow_fastlane: bool = False,
) -> set[str]:
    targets = (
        floor_targets if floor_targets is not None else load_coverage_floor_targets()
    )
    if not targets:
        return set()

    # The slow-fastlane filter applies to optional candidates, not floor anchors.
    # Preserve this argument for existing callers; live/integration exclusions
    # remain enforced by is_light_test and the CI lane policy.
    test_set = set(tests)
    anchors: set[str] = set()
    for module_path in targets:
        if not module_path.startswith("venom_core/") or not module_path.endswith(".py"):
            continue
        stem = Path(module_path).stem
        direct = f"tests/test_{stem}.py"
        preferred_candidates = (
            COVERAGE_FLOOR_TEST_OVERRIDES.get(module_path, ""),
            direct,
            f"tests/test_{stem}_agent.py",
            f"tests/test_{stem}_coverage.py",
            f"tests/test_{stem}_light_coverage.py",
        )
        selected_preferred = False
        for preferred in preferred_candidates:
            if preferred not in test_set:
                continue
            if not is_light_test(preferred):
                continue

            anchors.add(preferred)
            selected_preferred = True
            break
        if selected_preferred:
            continue

        candidates = related_tests_for_modules([module_path], tests)
        if direct in test_set:
            candidates.add(direct)

        filtered: list[str] = []
        for candidate in candidates:
            if not is_light_test(candidate):
                continue

            filtered.append(candidate)
        if not filtered:
            continue
        best = min(filtered, key=lambda item: (estimate_test_cost(item, {}), item))
        anchors.add(best)
    return anchors


def _build_candidate_infos(
    baseline_items: list[str],
    new_code_items: list[str],
    changed_tests: set[str],
    direct_module_tests: set[str],
    related_tests: set[str],
    floor_anchors: set[str],
    timings: dict[str, float],
    exclude_slow_fastlane: bool,
    changed_domains: set[str],
    catalog: dict[str, dict[str, object]] | None,
    include_baseline: bool,
) -> list[CandidateInfo]:
    selected = (
        set(baseline_items)
        | set(new_code_items)
        | changed_tests
        | direct_module_tests
        | related_tests
        | floor_anchors
    )

    source_rank: dict[str, int] = {path: 4 for path in selected}
    for path in PRIORITY_TEST_ORDER:
        if path in source_rank:
            source_rank[path] = min(source_rank.get(path, 4), -1)
    for path in floor_anchors:
        source_rank[path] = min(source_rank.get(path, 4), -1)
    for path in baseline_items:
        source_rank[path] = min(source_rank.get(path, 4), 2)
    for path in new_code_items:
        source_rank[path] = min(source_rank.get(path, 4), 2)
    for path in related_tests:
        source_rank[path] = min(source_rank.get(path, 4), 1)
    for path in changed_tests:
        source_rank[path] = min(source_rank.get(path, 4), 0)
    for path in direct_module_tests:
        source_rank[path] = min(source_rank.get(path, 4), 0)

    infos: list[CandidateInfo] = []
    for path in selected:
        if not is_light_test(path):
            continue
        # Mandatory tests cannot be lost to filename or duration heuristics.
        required = (
            path in baseline_items
            or path in changed_tests
            or path in direct_module_tests
            or path in floor_anchors
        )
        if exclude_slow_fastlane and not required and not is_fast_safe_test(path):
            continue
        entry = catalog.get(path) if catalog else None

        allowed_lanes = _allowed_lanes_from_catalog(entry)
        required_lanes = {"new-code"}
        if include_baseline:
            required_lanes.add("ci-lite")
        if allowed_lanes and not (allowed_lanes & required_lanes):
            continue

        reasons: list[str] = []
        if path in floor_anchors:
            reasons.append("coverage_floor_anchor")
        if path in baseline_items:
            reasons.append("baseline_group")
        if path in new_code_items:
            reasons.append("new_code_group")
        if path in changed_tests:
            reasons.append("changed_test")
        if path in direct_module_tests:
            reasons.append("direct_module_test")
        if path in related_tests:
            reasons.append("related_module")
        if not reasons:
            reasons.append("fallback")

        domain = str(_catalog_value(entry, "domain", "misc"))
        legacy_targeted = bool(_catalog_value(entry, "legacy_targeted", False))
        dynamic_only = "coverage_floor_anchor" not in reasons and (
            "changed_test" in reasons
            or "direct_module_test" in reasons
            or "related_module" in reasons
        )
        if dynamic_only and changed_domains and not required:
            if domain not in changed_domains and domain not in {
                "testing_tooling",
                "core",
                "misc",
            }:
                continue

        infos.append(
            CandidateInfo(
                path=path,
                source_rank=source_rank.get(path, 4),
                estimated_seconds=estimate_test_cost(path, timings),
                domain=domain,
                legacy_targeted=legacy_targeted,
                selection_reason=tuple(sorted(set(reasons))),
            )
        )

    infos.sort(
        key=lambda row: (
            row.source_rank,
            _PRIORITY_INDEX.get(row.path, len(PRIORITY_TEST_ORDER)),
            row.estimated_seconds,
            row.path,
        )
    )
    return infos


def _apply_budget(
    infos: list[CandidateInfo], time_budget_sec: float, max_tests: int
) -> list[CandidateInfo]:
    # The budget can trim only optional tests.  A previous JUnit duration must
    # never suppress the curated baseline, a floor anchor or a changed test.
    mandatory_reasons = {
        "baseline_group",
        "changed_test",
        "direct_module_test",
        "coverage_floor_anchor",
    }
    mandatory = {
        info.path
        for info in infos
        if mandatory_reasons.intersection(info.selection_reason)
    }
    total = sum(info.estimated_seconds for info in infos if info.path in mandatory)
    selected_paths = set(mandatory)
    for info in infos:
        if info.path in mandatory:
            continue
        if max_tests > 0 and len(selected_paths) >= max_tests:
            continue
        next_total = total + info.estimated_seconds
        if time_budget_sec > 0 and selected_paths and next_total > time_budget_sec:
            continue
        selected_paths.add(info.path)
        total = next_total

    if not selected_paths and infos:
        selected_paths.add(infos[0].path)
    return [info for info in infos if info.path in selected_paths]


def resolve_tests(
    baseline_group: Path,
    new_code_group: Path,
    include_baseline: bool,
    diff_base: str,
    *,
    time_budget_sec: float = 0.0,
    timings_junit_xml: str | None = None,
    exclude_slow_fastlane: bool = False,
    max_tests: int = 0,
    catalog_path: str | Path | None = None,
) -> list[str]:
    baseline_items = read_group(baseline_group) if include_baseline else []
    new_code_items = read_group(new_code_group)

    changed_files = git_changed_files(diff_base)
    changed_domains = _changed_domains(changed_files)
    tests = all_test_files()
    changed_tests = collect_changed_tests(changed_files)
    direct_module_tests = direct_tests_for_modules(changed_files, tests)
    related_tests = related_tests_for_modules(changed_files, tests)
    timings = load_junit_timings(timings_junit_xml)
    catalog = load_test_catalog(catalog_path)
    floor_anchors = coverage_floor_anchor_tests(
        tests,
        timings,
        exclude_slow_fastlane=exclude_slow_fastlane,
    )

    infos = _build_candidate_infos(
        baseline_items,
        new_code_items,
        changed_tests,
        direct_module_tests,
        related_tests,
        floor_anchors,
        timings,
        exclude_slow_fastlane,
        changed_domains,
        catalog,
        include_baseline,
    )
    infos = _apply_budget(infos, time_budget_sec, max_tests)
    return [row.path for row in infos]


def resolve_tests_with_metadata(
    baseline_group: Path,
    new_code_group: Path,
    include_baseline: bool,
    diff_base: str,
    *,
    time_budget_sec: float = 0.0,
    timings_junit_xml: str | None = None,
    exclude_slow_fastlane: bool = False,
    max_tests: int = 0,
    catalog_path: str | Path | None = None,
) -> tuple[list[str], list[dict[str, object]]]:
    baseline_items = read_group(baseline_group) if include_baseline else []
    new_code_items = read_group(new_code_group)

    changed_files = git_changed_files(diff_base)
    changed_domains = _changed_domains(changed_files)
    tests = all_test_files()
    changed_tests = collect_changed_tests(changed_files)
    direct_module_tests = direct_tests_for_modules(changed_files, tests)
    related_tests = related_tests_for_modules(changed_files, tests)
    timings = load_junit_timings(timings_junit_xml)
    catalog = load_test_catalog(catalog_path)
    floor_anchors = coverage_floor_anchor_tests(
        tests,
        timings,
        exclude_slow_fastlane=exclude_slow_fastlane,
    )

    infos = _build_candidate_infos(
        baseline_items,
        new_code_items,
        changed_tests,
        direct_module_tests,
        related_tests,
        floor_anchors,
        timings,
        exclude_slow_fastlane,
        changed_domains,
        catalog,
        include_baseline,
    )
    selected = _apply_budget(infos, time_budget_sec, max_tests)
    selected_set = {row.path for row in selected}

    metadata = [
        {
            "path": row.path,
            "source_rank": row.source_rank,
            "estimated_seconds": round(row.estimated_seconds, 3),
            "domain": row.domain,
            "legacy_targeted": row.legacy_targeted,
            "selection_reason": list(row.selection_reason),
            "selected": row.path in selected_set,
        }
        for row in infos
    ]

    return [row.path for row in selected], metadata


def resolve_candidates_from_changed_files(
    changed_files: list[str],
    *,
    exclude_slow_fastlane: bool = False,
    catalog_path: str | Path | None = None,
    required_lane: str | None = None,
) -> list[str]:
    tests = all_test_files()
    changed_domains = _changed_domains(changed_files)
    catalog = load_test_catalog(catalog_path)
    selected = collect_changed_tests(changed_files) | related_tests_for_modules(
        changed_files, tests
    )

    out: list[str] = []
    for path in sorted(selected):
        if not is_light_test(path):
            continue
        if exclude_slow_fastlane and not is_fast_safe_test(path):
            continue
        entry = catalog.get(path) if catalog else None
        if required_lane:
            allowed = _allowed_lanes_from_catalog(entry)
            if allowed and required_lane not in allowed:
                continue
        if entry and changed_domains:
            domain = str(_catalog_value(entry, "domain", "misc"))
            if domain not in changed_domains and domain not in {
                "testing_tooling",
                "core",
                "misc",
            }:
                continue
        out.append(path)
    return out


# Backward-compatible aliases for legacy imports/tests.
_read_group = read_group
_git_changed_files = git_changed_files
_all_test_files = all_test_files
_collect_changed_tests = collect_changed_tests
_related_tests_for_modules = related_tests_for_modules
_is_light_test = is_light_test


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Resolve lightweight tests for Sonar new-code coverage."
    )
    parser.add_argument(
        "--baseline-group",
        default="config/pytest-groups/ci-lite.txt",
        help="Path to baseline test group file.",
    )
    parser.add_argument(
        "--new-code-group",
        default="config/pytest-groups/sonar-new-code.txt",
        help="Path to Sonar new-code group file.",
    )
    parser.add_argument(
        "--include-baseline",
        type=int,
        choices=(0, 1),
        default=1,
        help="Include baseline group in resolved list (1/0).",
    )
    parser.add_argument(
        "--diff-base",
        default="origin/main",
        help="Git diff base for changed files.",
    )
    parser.add_argument(
        "--time-budget-sec",
        type=float,
        default=0.0,
        help="Soft budget for optional test cost estimates in seconds; 0 disables budgeting.",
    )
    parser.add_argument(
        "--timings-junit-xml",
        default="test-results/sonar/python-junit.xml",
        help="Optional junit xml path used for time estimation.",
    )
    parser.add_argument(
        "--exclude-slow-fastlane",
        type=int,
        choices=(0, 1),
        default=0,
        help="Exclude tests considered too heavy for fast lane (1/0).",
    )
    parser.add_argument(
        "--max-tests",
        type=int,
        default=0,
        help="Soft cap for optional selected test files; mandatory tests are retained (0 = unlimited).",
    )
    parser.add_argument(
        "--catalog",
        default="",
        help="Optional test catalog path for domain/lane-aware selection.",
    )
    parser.add_argument(
        "--debug-json",
        default="",
        help="Optional path to write metadata JSON.",
    )
    args = parser.parse_args()

    tests, metadata = resolve_tests_with_metadata(
        baseline_group=Path(args.baseline_group),
        new_code_group=Path(args.new_code_group),
        include_baseline=bool(args.include_baseline),
        diff_base=args.diff_base,
        time_budget_sec=args.time_budget_sec,
        timings_junit_xml=args.timings_junit_xml,
        exclude_slow_fastlane=bool(args.exclude_slow_fastlane),
        max_tests=args.max_tests,
        catalog_path=args.catalog,
    )
    if not tests:
        print("Brak lekkich testów po resolve.", file=sys.stderr)
        return 1

    if args.debug_json:
        debug_path = Path(args.debug_json)
        debug_path.parent.mkdir(parents=True, exist_ok=True)
        debug_path.write_text(
            json.dumps(
                {
                    "selected": tests,
                    "count": len(tests),
                    "time_budget_sec": args.time_budget_sec,
                    "exclude_slow_fastlane": bool(args.exclude_slow_fastlane),
                    "metadata": metadata,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    print(
        f"Resolved {len(tests)} lightweight tests "
        f"(include_baseline={int(bool(args.include_baseline))}, diff_base={args.diff_base}, "
        f"budget={args.time_budget_sec:.1f}s, exclude_slow={int(bool(args.exclude_slow_fastlane))}).",
        file=sys.stderr,
    )
    for item in tests:
        print(item)
    return 0


if __name__ == "__main__":
    sys.exit(main())
