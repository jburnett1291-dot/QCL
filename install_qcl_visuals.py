#!/usr/bin/env python3
"""
Install the shared QCL visual system into the supplied app.py.

Preview:
    python install_qcl_visuals.py

Apply:
    python install_qcl_visuals.py --apply

A timestamped backup is created before writing.
Validation compiles the files but does not run Streamlit.
"""

import argparse
import ast
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sys


MARKER = "# QCL VISUAL SYSTEM V2"


FUNCTIONS = {
    "generate_2k_player_card": """
def generate_2k_player_card(player_name, stats, rank=""):
    return _qv.player_card_html(globals(), player_name, stats, rank)
""",
    "render_modern_stat_row": """
def render_modern_stat_row(rank, name, team, stat_val, percentile, color,
                           stat_label, archetype="", secondary_stats=None):
    return _qv.stat_row(
        globals(), rank, name, team, stat_val, percentile,
        color, stat_label, archetype, secondary_stats,
    )
""",
    "render_rotating_card": """
def render_rotating_card(player, key="rc", team=None, height=440, speed_ms=4000):
    return _qv.rotating_player(
        globals(), player, key, team, height, speed_ms,
    )
""",
    "_qtcg_binder_card_html": """
def _qtcg_binder_card_html(card, api_base):
    return _qv.binder_html(card, api_base)
""",
    "render_merged_cards_v2": """
def render_merged_cards_v2():
    return _qv.profiles(globals(), key="merged_v2")
""",
    "render_merged_cards": """
def render_merged_cards():
    return _qv.profiles(globals(), key="merged")
""",
    "render_award_row": """
def render_award_row(title, sorted_df, stat_col, label=None):
    return _qv.award_row(
        globals(), title, sorted_df, stat_col, label,
    )
""",
}


def one(items, description):
    items = list(items)
    if len(items) != 1:
        raise RuntimeError(
            f"Expected one {description}; found {len(items)}. "
            "No app file was written."
        )
    return items[0]


def parse(source, path):
    return ast.parse(source, filename=str(path))


def offsets(source):
    result = [0]
    for line in source.splitlines(keepends=True):
        result.append(result[-1] + len(line))
    return result


def indent(line):
    return line[:len(line) - len(line.lstrip())]


def segment(source, node):
    return ast.get_source_segment(source, node) or ""


def apply_edits(source, edits):
    edits = sorted(edits, key=lambda edit: edit[0])
    for left, right in zip(edits, edits[1:]):
        if left[1] > right[0]:
            raise RuntimeError("Unexpected overlapping edits.")

    for start, end, replacement in reversed(edits):
        source = source[:start] + replacement + source[end:]
    return source


def replace_functions(source, path):
    tree = parse(source, path)
    lines = source.splitlines(keepends=True)
    starts = offsets(source)
    edits = []

    for name, replacement in FUNCTIONS.items():
        node = one(
            (
                node for node in ast.walk(tree)
                if isinstance(node, ast.FunctionDef)
                and node.name == name
            ),
            f"{name} function",
        )
        prefix = indent(lines[node.lineno - 1])
        first_line = min(
            [node.lineno]
            + [decorator.lineno for decorator in node.decorator_list]
        )
        text = "\n".join(
            prefix + line if line else ""
            for line in replacement.strip().splitlines()
        ) + "\n"

        edits.append((
            starts[first_line - 1],
            starts[node.end_lineno],
            text,
        ))

    return apply_edits(source, edits)


def line_range(source, path, start_test, end_test, replacement, label):
    tree = parse(source, path)
    lines = source.splitlines(keepends=True)
    starts = offsets(source)
    start = one(
        (node for node in ast.walk(tree) if start_test(node)),
        f"{label} start",
    )
    end = one(
        (
            node for node in ast.walk(tree)
            if end_test(node) and node.lineno >= start.lineno
        ),
        f"{label} end",
    )
    prefix = indent(lines[start.lineno - 1])
    text = "\n".join(
        prefix + line if line else ""
        for line in replacement.strip().splitlines()
    ) + "\n"
    return apply_edits(source, [(
        starts[start.lineno - 1],
        starts[end.end_lineno],
        text,
    )])


def assign(node, name):
    return (
        isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == name
            for target in node.targets
        )
    )


def component_html(node, argument):
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute)
        and isinstance(node.value.func.value, ast.Name)
        and node.value.func.value.id == "components"
        and node.value.func.attr == "html"
        and node.value.args
        and isinstance(node.value.args[0], ast.Name)
        and node.value.args[0].id == argument
    )


def replace_markup_calls(source, path):
    tree = parse(source, path)
    lines = source.splitlines(keepends=True)
    starts = offsets(source)
    edits = []
    counts = {"trophy": 0, "fantasy": 0, "mip": 0, "upload": 0}

    # Trophy wall uses st.markdown(html), so identify it within
    # its enclosing loop rather than matching arbitrary "html" variables.
    trophy_loop = one(
        (
            node for node in ast.walk(tree)
            if isinstance(node, ast.For)
            and "flip-card-front" in segment(source, node)
            and "c['img']" in segment(source, node)
        ),
        "trophy wall loop",
    )
    trophy_calls = [
        node for node in ast.walk(trophy_loop)
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute)
        and isinstance(node.value.func.value, ast.Name)
        and node.value.func.value.id == "st"
        and node.value.func.attr == "markdown"
    ]
    trophy_call = one(trophy_calls, "trophy wall render")
    prefix = indent(lines[trophy_call.lineno - 1])
    edits.append((
        starts[trophy_call.lineno - 1],
        starts[trophy_call.end_lineno],
        prefix + "_qv.award(globals(), c)\n",
    ))
    counts["trophy"] += 1

    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Attribute)
            and isinstance(node.value.func.value, ast.Name)
            and node.value.func.value.id == "st"
        ):
            continue

        call = node.value
        text = segment(source, node)
        replacement = None
        kind = None

        if (
            call.func.attr == "markdown"
            and "role.upper()" in text
            and "{fp:.1f}" in text
        ):
            replacement = (
                "_qv.render_player(globals(), nm, r, "
                "tier=role + ' · ' + tier, "
                "headline=f'{fp:.1f}', unit='FP', "
                "note=f'{arche} · {cost} tier points')"
            )
            kind = "fantasy"

        elif (
            call.func.attr == "markdown"
            and "award-card" in text
            and "PIE_Prev" in text
        ):
            replacement = (
                "_qv.render_player(globals(), r['Player/Team'], r, "
                "rank=i + 1, tier='Most Improved', "
                "headline=f\"{r['Jump']:+.1f}\", unit='PIE change', "
                "note=f\"Previous PIE {r['PIE_Prev']:.1f}; "
                "current PIE {r['PIE']:.1f}\")"
            )
            kind = "mip"

        elif (
            call.func.attr == "image"
            and call.args
            and isinstance(call.args[0], ast.Name)
            and call.args[0].id == "uf"
        ):
            replacement = "_qv.uploaded_card(uf)"
            kind = "upload"

        if replacement:
            prefix = indent(lines[node.lineno - 1])
            edits.append((
                starts[node.lineno - 1],
                starts[node.end_lineno],
                prefix + replacement + "\n",
            ))
            counts[kind] += 1

    for kind, count in counts.items():
        if count != 1:
            raise RuntimeError(
                f"Expected one {kind} renderer; found {count}."
            )

    return apply_edits(source, edits)


def replace_chart_calls(source, path):
    tree = parse(source, path)
    lines = source.splitlines(keepends=True)
    starts = offsets(source)
    edits = []

    def position(node, end=False):
        lineno = node.end_lineno if end else node.lineno
        column = node.end_col_offset if end else node.col_offset
        prefix = lines[lineno - 1].encode("utf-8")[:column].decode("utf-8")
        return starts[lineno - 1] + len(prefix)

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        native = (
            isinstance(function, ast.Attribute)
            and isinstance(function.value, ast.Name)
            and function.value.id == "st"
            and function.attr == "plotly_chart"
        )
        previous = (
            isinstance(function, ast.Name)
            and function.id in {"_qcl_chart", "qcl_plotly_chart"}
        )
        if native or previous:
            edits.append((
                position(function),
                position(function, end=True),
                "_qv_chart",
            ))

    if not edits:
        raise RuntimeError("No Plotly render calls were found.")

    return apply_edits(source, edits), len(edits)


def transform(source, path):
    if MARKER in source:
        raise RuntimeError("This visual upgrade is already installed.")

    source = replace_functions(source, path)

    # Binder: remove the separate iframe and use shared responsive cards.
    source = line_range(
        source, path,
        lambda node: assign(node, "card_html")
        and "_qtcg_binder_card_html" in segment(source, node),
        lambda node: component_html(node, "binder_html"),
        "_qv.collection(visible, api_base)",
        "binder display",
    )

    # Packs: replace only the reveal UI, not the transaction or API calls.
    source = line_range(
        source, path,
        lambda node: assign(node, "cards_data")
        and isinstance(node.value, ast.List)
        and not node.value.elts,
        lambda node: component_html(node, "pack_html"),
        "_qv.pulled_cards(globals(), pulled)",
        "pack reveal",
    )

    # Awards: explicit selection replaces the automatic slideshow.
    source = line_range(
        source, path,
        lambda node: assign(node, "speed")
        and "ar_speed" in segment(source, node),
        lambda node: (
            component_html(node, "html")
            and "height=560" in segment(source, node)
        ),
        "_qv.award_feature(globals(), cards_data)",
        "award feature",
    )

    # Galaxy: use the same native chart system as the rest of the site.
    source = line_range(
        source, path,
        lambda node: assign(node, "galaxy_scene"),
        lambda node: component_html(node, "galaxy_scene"),
        '_qv_chart(chart, key="qv_player_galaxy")',
        "Galaxy chart",
    )

    source = replace_markup_calls(source, path)

    # Repair the disruption bubble-size description/data mismatch.
    old = 'x="Creation Load", y="Disruption", size="PTS"'
    new = 'x="Creation Load", y="Disruption", size="Disruption"'
    if source.count(old) != 1:
        raise RuntimeError("Impact map differs from the supplied app.")
    source = source.replace(old, new, 1)

    source = source.replace(
        "Hover / tap a card to flip it over for the details.",
        "Click or tap a card to rotate it. Click again to return.",
    )
    source = source.replace(
        "Scroll to zoom · drag to pan · hover a star for the player profile. ",
        "Use the chart toolbar to zoom · drag to pan · hover for stats. ",
    )

    source, chart_count = replace_chart_calls(source, path)

    # Insert imports immediately before set_page_config, and styles after it.
    tree = parse(source, path)
    config = one(
        (
            node for node in tree.body
            if isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Attribute)
            and isinstance(node.value.func.value, ast.Name)
            and node.value.func.value.id == "st"
            and node.value.func.attr == "set_page_config"
        ),
        "set_page_config call",
    )
    starts = offsets(source)
    source = apply_edits(source, [
        (
            starts[config.lineno - 1],
            starts[config.lineno - 1],
            MARKER + "\n"
            "import qcl_visuals as _qv\n"
            "from qcl_graphs import chart as _qv_chart\n\n",
        ),
        (
            starts[config.end_lineno],
            starts[config.end_lineno],
            "\n_qv.install_styles()\n",
        ),
    ])

    compile(source, str(path), "exec")
    return source, chart_count


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", type=Path, default=Path("app.py"))
    parser.add_argument("--apply", action="store_true")
    arguments = parser.parse_args()

    app = arguments.app.resolve()
    if not app.is_file():
        raise RuntimeError(f"App not found: {app}")

    for name in ["qcl_visuals.py", "qcl_graphs.py"]:
        dependency = app.parent / name
        if not dependency.is_file():
            raise RuntimeError(f"Missing file: {dependency}")
        compile(
            dependency.read_text(encoding="utf-8"),
            str(dependency),
            "exec",
        )

    original = app.read_text(encoding="utf-8")
    updated, charts = transform(original, app)

    print("\nQCL VISUAL UPGRADE — SYNTAX VALIDATION PASSED")
    print("• Shared click-to-rotate player cards")
    print("• Player profiles, Galaxy rows, and roster cards")
    print("• Spotlight, awards, trophy wall, and fantasy picks")
    print("• Binder, uploaded previews, and pack results")
    print(f"• {charts} chart calls routed through modern styling")
    print("• Impact-map bubble sizing corrected")
    print("\nThe app was not executed.")

    if not arguments.apply:
        print("\nPreview only. No app file changed.")
        print("Apply with: python install_qcl_visuals.py --apply")
        return

    if app.read_text(encoding="utf-8") != original:
        raise RuntimeError("The app changed during validation. Run again.")

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup = app.with_name(f"{app.name}.visuals-{timestamp}.bak")
    shutil.copy2(app, backup)

    temporary = app.with_name(app.name + ".visuals.tmp")
    try:
        temporary.write_text(updated, encoding="utf-8")
        temporary.replace(app)
    finally:
        if temporary.exists():
            temporary.unlink()

    print(f"\nInstalled. Backup: {backup.name}")
    print(f"Start with: streamlit run {app.name}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, SyntaxError) as error:
        print(f"\nUpgrade stopped: {error}", file=sys.stderr)
        sys.exit(1)
