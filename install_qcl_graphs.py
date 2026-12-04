#!/usr/bin/env python3
"""
Install QCL graph repairs.

Default: dry run.
Apply:
    python install_qcl_graphs.py --apply

Creates a timestamped backup before modifying qcl_hub.py.
Does not execute the dashboard during validation.
"""

import argparse
import ast
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sys


MARKER = "# QCL GRAPH REPAIR v1"
IMPORT = (
    "\n"
    "# QCL GRAPH REPAIR v1\n"
    "from qcl_graphs import chart as _qcl_chart\n"
    "\n"
)


def require_one(items, label):
    items = list(items)
    if len(items) != 1:
        raise RuntimeError(
            f"Expected one {label}; found {len(items)}. "
            "Nothing was written."
        )
    return items[0]


def line_offsets(source):
    starts = [0]
    for line in source.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    return starts


def ast_position(lines, starts, lineno, byte_column):
    prefix = (
        lines[lineno - 1]
        .encode("utf-8")[:byte_column]
        .decode("utf-8")
    )
    return starts[lineno - 1] + len(prefix)


def assignment_name(node, name):
    return (
        isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name)
            and target.id == name
            for target in node.targets
        )
    )


def indent_of(line):
    return line[:len(line) - len(line.lstrip())]


def is_run_simulation(node):
    if not isinstance(node, ast.If):
        return False

    test = node.test
    if not isinstance(test, ast.Call):
        return False

    func = test.func
    if not (
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
        and func.value.id == "st"
        and func.attr == "button"
    ):
        return False

    return any(
        isinstance(argument, ast.Constant)
        and isinstance(argument.value, str)
        and "RUN SIMULATION" in argument.value
        for argument in test.args
    )


def transform(source, filename):
    if MARKER in source:
        raise RuntimeError("Graph repairs are already installed.")

    tree = ast.parse(source, filename=str(filename))
    lines = source.splitlines(keepends=True)
    starts = line_offsets(source)
    edits = []
    protected_ranges = []
    report = []

    # --------------------------------------------------------------
    # 1. Replace embedded Galaxy HTML with the native chart renderer.
    # --------------------------------------------------------------
    galaxy_assignment = require_one(
        (
            node for node in ast.walk(tree)
            if assignment_name(node, "galaxy_scene")
        ),
        "Galaxy HTML scene assignment",
    )

    galaxy_render = require_one(
        (
            node for node in ast.walk(tree)
            if isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Attribute)
            and isinstance(node.value.func.value, ast.Name)
            and node.value.func.value.id == "components"
            and node.value.func.attr == "html"
            and node.value.args
            and isinstance(node.value.args[0], ast.Name)
            and node.value.args[0].id == "galaxy_scene"
        ),
        "Galaxy HTML render call",
    )

    start = starts[galaxy_assignment.lineno - 1]
    end = starts[galaxy_render.end_lineno]
    indent = indent_of(lines[galaxy_assignment.lineno - 1])

    edits.append((
        start,
        end,
        indent
        + '_qcl_chart(chart, key="qcl_native_player_galaxy")\n',
    ))
    protected_ranges.append((start, end))
    report.append("Galaxy moved to the shared native Plotly renderer.")

    # --------------------------------------------------------------
    # 2. Keep Oracle results available after Streamlit widget reruns.
    # --------------------------------------------------------------
    oracle = require_one(
        (
            node for node in ast.walk(tree)
            if is_run_simulation(node)
        ),
        "Oracle Run Simulation block",
    )

    if oracle.orelse:
        raise RuntimeError(
            "Oracle Run Simulation has an unexpected else branch."
        )

    if not oracle.body or not isinstance(oracle.body[0], ast.With):
        raise RuntimeError(
            "Oracle calculation block differs from the supplied code."
        )

    calculation = oracle.body[0]

    if not any(
        assignment_name(node, "res")
        for node in ast.walk(calculation)
    ):
        raise RuntimeError(
            "Could not identify Oracle simulation result assignment."
        )

    base_indent = indent_of(lines[oracle.lineno - 1])
    body_indent = base_indent + "    "
    start = starts[oracle.lineno - 1]
    end = starts[oracle.end_lineno]

    # Preserve the existing button and simulation calculation exactly.
    calculation_source = "".join(
        lines[
            oracle.lineno - 1:
            calculation.end_lineno
        ]
    )

    # Existing result-rendering body remains intact, including charts.
    results_source = "".join(
        lines[
            calculation.end_lineno:
            oracle.end_lineno
        ]
    )

    signature = (
        "_qcl_oracle_signature = (\n"
        "    str(t1_sel), str(t2_sel), int(n_sims),\n"
        "    float(hca), float(star_conc), float(variance),\n"
        "    rot1.to_json(orient='split'),\n"
        "    rot2.to_json(orient='split'),\n"
        ")\n"
    )

    replacement = "".join(
        base_indent + line + "\n"
        for line in signature.rstrip().splitlines()
    )

    replacement += calculation_source
    replacement += (
        body_indent
        + 'st.session_state["_qcl_oracle_graph_result"] = {\n'
        + body_indent
        + '    "signature": _qcl_oracle_signature,\n'
        + body_indent
        + '    "result": res,\n'
        + body_indent
        + "}\n"
        + base_indent
        + '_qcl_saved_oracle = st.session_state.get(\n'
        + base_indent
        + '    "_qcl_oracle_graph_result", {}\n'
        + base_indent
        + ")\n"
        + base_indent
        + "if (\n"
        + base_indent
        + '    _qcl_saved_oracle.get("signature")\n'
        + base_indent
        + "    == _qcl_oracle_signature\n"
        + base_indent
        + "):\n"
        + body_indent
        + 'res = _qcl_saved_oracle["result"]\n'
        + results_source
    )

    edits.append((start, end, replacement))
    protected_ranges.append((start, end))
    report.append(
        "Oracle results persist across reruns until simulation inputs change."
    )

    # --------------------------------------------------------------
    # 3. Correct the Advanced Lab bubble-size mismatch.
    # --------------------------------------------------------------
    impact_map = require_one(
        (
            node for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "px"
            and node.func.attr == "scatter"
            and any(
                keyword.arg == "title"
                and isinstance(keyword.value, ast.Constant)
                and keyword.value.value
                == "Players who create offense and change possessions"
                for keyword in node.keywords
            )
        ),
        "Advanced Lab impact map",
    )

    size_argument = require_one(
        (
            keyword.value for keyword in impact_map.keywords
            if keyword.arg == "size"
        ),
        "impact-map size argument",
    )

    start = ast_position(
        lines, starts,
        size_argument.lineno, size_argument.col_offset,
    )
    end = ast_position(
        lines, starts,
        size_argument.end_lineno, size_argument.end_col_offset,
    )
    edits.append((start, end, '"Disruption"'))
    report.append(
        "Impact-map bubble size now matches its Disruption description."
    )

    # --------------------------------------------------------------
    # Apply structural edits first.
    # --------------------------------------------------------------
    ordered = sorted(edits, key=lambda item: item[0])
    for previous, current in zip(ordered, ordered[1:]):
        if previous[1] > current[0]:
            raise RuntimeError("Unexpected overlapping structural edits.")

    updated = source
    for start, end, text in reversed(ordered):
        updated = updated[:start] + text + updated[end:]

    # --------------------------------------------------------------
    # 4. Route chart calls through shared styling.
    # Reparse so Oracle's retained rendering code is included too.
    # --------------------------------------------------------------
    graph_tree = ast.parse(updated, filename=str(filename))
    graph_lines = updated.splitlines(keepends=True)
    graph_starts = line_offsets(updated)
    replacements = []

    for node in ast.walk(graph_tree):
        if not isinstance(node, ast.Call):
            continue

        func = node.func
        native_call = (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id == "st"
            and func.attr == "plotly_chart"
        )
        earlier_wrapper = (
            isinstance(func, ast.Name)
            and func.id == "qcl_plotly_chart"
        )

        if not (native_call or earlier_wrapper):
            continue

        start = ast_position(
            graph_lines, graph_starts,
            func.lineno, func.col_offset,
        )
        end = ast_position(
            graph_lines, graph_starts,
            func.end_lineno, func.end_col_offset,
        )
        replacements.append((start, end, "_qcl_chart"))

    for start, end, text in sorted(replacements, reverse=True):
        updated = updated[:start] + text + updated[end:]

    report.append(
        f"{len(replacements)} existing chart calls use shared styling."
    )

    # Update the now-inaccurate Galaxy gesture caption.
    updated = updated.replace(
        "Scroll to zoom · drag to pan · hover a star for the player profile. ",
        "Use the toolbar to zoom · drag to pan · hover for player details. ",
    )

    # --------------------------------------------------------------
    # 5. Insert import after future imports, if present.
    # --------------------------------------------------------------
    import_tree = ast.parse(updated, filename=str(filename))
    import_starts = line_offsets(updated)

    future_imports = [
        node for node in import_tree.body
        if isinstance(node, ast.ImportFrom)
        and node.module == "__future__"
    ]

    if future_imports:
        insertion = import_starts[
            max(node.end_lineno for node in future_imports)
        ]
    else:
        first_import = require_one(
            sorted(
                (
                    node for node in import_tree.body
                    if isinstance(node, (ast.Import, ast.ImportFrom))
                ),
                key=lambda node: node.lineno,
            )[:1],
            "first import",
        )
        insertion = import_starts[first_import.lineno - 1]

    updated = updated[:insertion] + IMPORT + updated[insertion:]

    # Syntax validation only; no app execution.
    compile(updated, str(filename), "exec")
    return updated, report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    root = args.root.resolve()
    hub = root / "qcl_hub.py"
    graphs = root / "qcl_graphs.py"

    if not hub.is_file():
        raise RuntimeError(f"Missing file: {hub}")

    if not graphs.is_file():
        raise RuntimeError(f"Missing file: {graphs}")

    compile(
        graphs.read_text(encoding="utf-8"),
        str(graphs),
        "exec",
    )

    original = hub.read_text(encoding="utf-8")
    updated, report = transform(original, hub)

    print("\nQCL GRAPH REPAIR — VALIDATION PASSED\n")
    for item in report:
        print(f"  • {item}")

    print("\nBoth Python files compile.")
    print("The dashboard was not executed.")

    if not args.apply:
        print("\nDry run: no files changed.")
        print("Apply with:")
        print("  python install_qcl_graphs.py --apply")
        return

    if hub.read_text(encoding="utf-8") != original:
        raise RuntimeError(
            "qcl_hub.py changed during validation. Run again."
        )

    timestamp = datetime.now(timezone.utc).strftime(
        "%Y%m%dT%H%M%S%fZ"
    )
    backup = hub.with_name(
        f"{hub.name}.graphs-{timestamp}.bak"
    )
    shutil.copy2(hub, backup)

    temporary = hub.with_name(hub.name + ".graphs.tmp")
    try:
        temporary.write_text(updated, encoding="utf-8")
        temporary.replace(hub)
    finally:
        if temporary.exists():
            temporary.unlink()

    print(f"\nInstalled. Backup: {backup.name}")
    print("Restart Streamlit to load the graph repairs.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, SyntaxError) as exc:
        print(f"\nGraph repair failed: {exc}", file=sys.stderr)
        sys.exit(1)
