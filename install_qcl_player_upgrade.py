#!/usr/bin/env python3
"""Install the QCL player upgrade into the existing Hub."""

import argparse
import ast
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sys


MARKER = "# QCL PLAYER UPGRADE v1"

IMPORT = """
# QCL PLAYER UPGRADE v1
from qcl_player_upgrade import (
    compute_stats as _qcl_compute_stats,
    plotly_chart as qcl_plotly_chart,
    render_player_section as _qcl_render_player_section,
    render_player_database as _qcl_render_player_database,
)
"""

ENGINE = """def compute_stats(scope_df, full_df, min_gp_filter=0):
    return _qcl_compute_stats(scope_df, full_df, min_gp_filter)
"""

PAGES = {
    "🔦 Player Spotlight": """
_qcl_render_player_section(
    p_stats=p_stats,
    p_df=p_df,
    scope_label=banner_text,
    min_gp=min_gp_filter,
    headshot=find_player_headshot_uri,
    art=player_card_uri,
)
""",
    "🗃️ Full Player Database": """
_qcl_render_player_database(
    p_view=p_view,
    scope_label=banner_text,
    min_gp=min_gp_filter,
    headshot=find_player_headshot_uri,
    art=player_card_uri,
)
""",
}


def one(values, label):
    values = list(values)
    if len(values) != 1:
        raise RuntimeError(
            f"Expected one {label}; found {len(values)}. "
            "No changes applied."
        )
    return values[0]


def matches_page(node, label):
    if not isinstance(node, ast.If):
        return False
    test = node.test
    return (
        isinstance(test, ast.Compare)
        and isinstance(test.left, ast.Name)
        and test.left.id == "view_mode"
        and len(test.ops) == 1
        and isinstance(test.ops[0], ast.Eq)
        and len(test.comparators) == 1
        and isinstance(test.comparators[0], ast.Constant)
        and test.comparators[0].value == label
    )


def offsets(source):
    result = [0]
    for line in source.splitlines(keepends=True):
        result.append(result[-1] + len(line))
    return result


def position(source_lines, starts, lineno, byte_column):
    # AST column offsets are UTF-8 bytes, not Unicode character counts.
    line = source_lines[lineno - 1]
    prefix = line.encode("utf-8")[:byte_column].decode("utf-8")
    return starts[lineno - 1] + len(prefix)


def migrate(source, filename):
    if MARKER in source:
        raise RuntimeError("This upgrade is already installed.")

    tree = ast.parse(source, filename=str(filename))
    lines = source.splitlines(keepends=True)
    starts = offsets(source)
    edits = []
    replaced_ranges = []

    engine = one(
        (
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "compute_stats"
        ),
        "top-level compute_stats function",
    )

    if engine.decorator_list:
        raise RuntimeError(
            "compute_stats has decorators; review before installation."
        )

    start = starts[engine.lineno - 1]
    end = starts[engine.end_lineno]
    edits.append((start, end, ENGINE))
    replaced_ranges.append((start, end))

    for label, replacement in PAGES.items():
        page = one(
            (
                node for node in ast.walk(tree)
                if matches_page(node, label)
            ),
            f"{label} handler",
        )

        first = page.body[0]
        last = page.body[-1]
        start = starts[first.lineno - 1]
        end = starts[last.end_lineno]

        indent = lines[first.lineno - 1][
            :len(lines[first.lineno - 1])
            - len(lines[first.lineno - 1].lstrip())
        ]

        body = "".join(
            indent + line + "\n"
            for line in replacement.strip().splitlines()
        )

        edits.append((start, end, body))
        replaced_ranges.append((start, end))

    chart_count = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue

        func = node.func
        if not (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id == "st"
            and func.attr == "plotly_chart"
        ):
            continue

        start = position(
            lines, starts, func.lineno, func.col_offset
        )
        end = position(
            lines, starts, func.end_lineno, func.end_col_offset
        )

        if any(a <= start < b for a, b in replaced_ranges):
            continue

        edits.append((start, end, "qcl_plotly_chart"))
        chart_count += 1

    # Insert before the first ordinary import in the supplied Hub.
    first_import = one(
        sorted(
            (
                node for node in tree.body
                if isinstance(node, (ast.Import, ast.ImportFrom))
            ),
            key=lambda node: node.lineno,
        )[:1],
        "first import",
    )

    # Respect future imports if present in a later file version.
    future_imports = [
        node for node in tree.body
        if isinstance(node, ast.ImportFrom)
        and node.module == "__future__"
    ]
    insertion = (
        starts[max(node.end_lineno for node in future_imports)]
        if future_imports
        else starts[first_import.lineno - 1]
    )
    edits.append((insertion, insertion, IMPORT + "\n"))

    ordered = sorted(edits, key=lambda edit: (edit[0], edit[1]))
    for previous, current in zip(ordered, ordered[1:]):
        if previous[1] > current[0]:
            raise RuntimeError("Overlapping edits detected.")

    updated = source
    for start, end, text in reversed(ordered):
        updated = updated[:start] + text + updated[end:]

    ast.parse(updated, filename=str(filename))
    compile(updated, str(filename), "exec")
    return updated, chart_count


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    root = args.root.resolve()
    hub = root / "qcl_hub.py"
    module = root / "qcl_player_upgrade.py"

    if not hub.is_file() or not module.is_file():
        raise RuntimeError(
            "Both qcl_hub.py and qcl_player_upgrade.py "
            "must exist in the project directory."
        )

    module_source = module.read_text(encoding="utf-8")
    compile(module_source, str(module), "exec")

    original = hub.read_text(encoding="utf-8")
    updated, chart_count = migrate(original, hub)

    print("Validation passed.")
    print("  Engine replacement prepared.")
    print("  Player Spotlight replacement prepared.")
    print("  Full Player Database replacement prepared.")
    print(f"  {chart_count} existing chart calls upgraded.")
    print("  New module and resulting Hub compile.")
    print("  No application code was executed.")

    if not args.apply:
        print("\nDry run only. No files changed.")
        print("Apply: python install_qcl_player_upgrade.py --apply")
        return

    if hub.read_text(encoding="utf-8") != original:
        raise RuntimeError(
            "The Hub changed during validation. Run again."
        )

    stamp = datetime.now(timezone.utc).strftime(
        "%Y%m%dT%H%M%S%fZ"
    )
    backup = hub.with_name(f"{hub.name}.{stamp}.bak")
    shutil.copy2(hub, backup)

    try:
        hub.write_text(updated, encoding="utf-8")
    except OSError:
        shutil.copy2(backup, hub)
        raise

    print(f"\nApplied. Backup: {backup.name}")
    print("Restart Streamlit and run the smoke tests.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, SyntaxError) as exc:
        print(f"Installation failed: {exc}", file=sys.stderr)
        sys.exit(1)
