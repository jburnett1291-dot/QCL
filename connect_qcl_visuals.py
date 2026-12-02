"""
Connect QCL's existing visual modules to app.py.

Required files in the same directory:
    app.py
    qcl_visuals.py
    qcl_graphs.py
    qcl_router.py
    connect_visual.py

Preview without changing files:
    python connect_visual.py

Apply:
    python connect_visual.py --apply

Optional explicit app path:
    python connect_visual.py --app /path/to/app.py --apply

Run locally or in a GitHub Codespaces terminal.

Uploading this script to GitHub does not execute it.
Commit the resulting modified app.py after running it.

Validation checks Python syntax and expected source locations.
It does not execute the Streamlit app or verify browser rendering.
"""

import argparse
import ast
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sys


MARKER = "# QCL VISUAL CONNECTION V1"

REQUIRED_FILES = (
    "qcl_visuals.py",
    "qcl_graphs.py",
    "qcl_router.py",
)

REPLACEMENTS = {
    "generate_2k_player_card": '''
def generate_2k_player_card(player_name, stats, rank=""):
    return _qv.player_card_html(
        globals(),
        player_name,
        stats,
        rank,
    )
''',

    "render_modern_stat_row": '''
def render_modern_stat_row(
    rank,
    name,
    team,
    stat_val,
    percentile,
    color,
    stat_label,
    archetype="",
    secondary_stats=None,
):
    return _qv.stat_row(
        globals(),
        rank,
        name,
        team,
        stat_val,
        percentile,
        color,
        stat_label,
        archetype,
        secondary_stats,
    )
''',

    "render_rotating_card": '''
def render_rotating_card(
    player,
    key="rc",
    team=None,
    height=440,
    speed_ms=4000,
):
    return _qv.rotating_player(
        globals(),
        player,
        key,
        team,
        height,
        speed_ms,
    )
''',

    "render_merged_cards_v2": '''
def render_merged_cards_v2():
    return _qv.profiles(
        globals(),
        key="merged_v2",
    )
''',

    "render_merged_cards": '''
def render_merged_cards():
    return _qv.profiles(
        globals(),
        key="merged",
    )
''',

    "render_award_row": '''
def render_award_row(title, sorted_df, stat_col, label=None):
    return _qv.award_row(
        globals(),
        title,
        sorted_df,
        stat_col,
        label,
    )
''',
}


# These functions are defined too late in the supplied app.py for
# routes handled by before_stats. Move definitions, not page calls.
EARLY_FUNCTIONS = (
    "_base",
    "_load_json",
    "_merge_one",
    "get_merged_players",
    "render_merged_cards_v2",
    "render_open_pack",
    "_hub_discord_widget",
    "render_discord_page",
)

EARLY_CONSTANTS = (
    "_CARD_FIELDS",
    "_TIER_CLASS",
    "QCL_GUILD_ID",
)


def exactly_one(items, label):
    matches = list(items)

    if len(matches) != 1:
        raise RuntimeError(
            f"Expected exactly one {label}; found {len(matches)}. "
            "The app structure differs from the supplied version. "
            "No app changes have been written."
        )

    return matches[0]


def line_offsets(source):
    positions = [0]

    for line in source.splitlines(keepends=True):
        positions.append(positions[-1] + len(line))

    return positions


def node_span(source, node, decorators=False):
    """Return whole-line character offsets for an AST node."""
    positions = line_offsets(source)
    first_line = node.lineno

    if decorators and getattr(node, "decorator_list", None):
        first_line = min(
            [first_line]
            + [
                decorator.lineno
                for decorator in node.decorator_list
            ]
        )

    return (
        positions[first_line - 1],
        positions[node.end_lineno],
    )


def apply_edits(source, changes):
    changes = sorted(
        changes,
        key=lambda change: (change[0], change[1]),
    )

    for start, end, _ in changes:
        if start < 0 or end < start or end > len(source):
            raise RuntimeError("Invalid source edit detected.")

    for previous, current in zip(changes, changes[1:]):
        if previous[1] > current[0]:
            raise RuntimeError(
                "Overlapping source edits detected. "
                "No app changes have been written."
            )

    for start, end, replacement in reversed(changes):
        source = source[:start] + replacement + source[end:]

    return source


def indentation_for(source, node):
    line = source.splitlines()[node.lineno - 1]
    return line[:len(line) - len(line.lstrip())]


def replace_functions(source):
    tree = ast.parse(source)
    changes = []

    for name, replacement in REPLACEMENTS.items():
        node = exactly_one(
            (
                node
                for node in ast.walk(tree)
                if isinstance(node, ast.FunctionDef)
                and node.name == name
            ),
            f"'{name}' function",
        )

        prefix = indentation_for(source, node)

        replacement = "\n".join(
            prefix + line if line else ""
            for line in replacement.strip().splitlines()
        ) + "\n"

        start, end = node_span(
            source,
            node,
            decorators=True,
        )

        changes.append((start, end, replacement))

    return apply_edits(source, changes)


def is_before_stats_dispatch(node):
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Name)
        and node.value.func.id == "dispatch_qcl_page"
        and any(
            keyword.arg == "phase"
            and isinstance(keyword.value, ast.Constant)
            and keyword.value.value == "before_stats"
            for keyword in node.value.keywords
        )
    )


def move_early_dependencies(source):
    tree = ast.parse(source)

    dispatcher = exactly_one(
        (
            node
            for node in tree.body
            if is_before_stats_dispatch(node)
        ),
        "'before_stats' dispatcher",
    )

    changes = []
    blocks = []
    moved_names = []

    for name in EARLY_CONSTANTS:
        node = exactly_one(
            (
                node
                for node in tree.body
                if isinstance(node, ast.Assign)
                and any(
                    isinstance(target, ast.Name)
                    and target.id == name
                    for target in node.targets
                )
            ),
            f"'{name}' assignment",
        )

        if node.lineno > dispatcher.lineno:
            start, end = node_span(source, node)
            blocks.append(source[start:end])
            changes.append((start, end, ""))
            moved_names.append(name)

    for name in EARLY_FUNCTIONS:
        node = exactly_one(
            (
                node
                for node in tree.body
                if isinstance(node, ast.FunctionDef)
                and node.name == name
            ),
            f"top-level '{name}' function",
        )

        if node.lineno > dispatcher.lineno:
            start, end = node_span(
                source,
                node,
                decorators=True,
            )

            blocks.append(source[start:end])
            changes.append((start, end, ""))
            moved_names.append(name)

    insertion, _ = node_span(source, dispatcher)

    setup = """
# Card/profile and Discord routes may run before the stats pipeline.
# Keep their dependencies available before the router can call st.stop().
_ASSET_BASE = os.path.dirname(os.path.abspath(__file__))

"""
    setup += "\n\n".join(blocks)

    setup += """

# Install the shared click-to-flip card styling before early dispatch.
_qv.install_styles()
st.sidebar.caption("QCL Visuals V1 · connected")

"""

    changes.append((insertion, insertion, setup))

    return apply_edits(source, changes), moved_names


def connect_graph_calls(source):
    """Replace native st.plotly_chart calls with the shared wrapper."""
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    positions = line_offsets(source)
    changes = []

    def character_position(line_number, byte_column):
        # Python AST columns are UTF-8 byte offsets.
        # Convert them before slicing strings containing emoji.
        prefix = (
            lines[line_number - 1]
            .encode("utf-8")[:byte_column]
            .decode("utf-8")
        )

        return positions[line_number - 1] + len(prefix)

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue

        function = node.func

        if not (
            isinstance(function, ast.Attribute)
            and isinstance(function.value, ast.Name)
            and function.value.id == "st"
            and function.attr == "plotly_chart"
        ):
            continue

        start = character_position(
            function.lineno,
            function.col_offset,
        )

        end = character_position(
            function.end_lineno,
            function.end_col_offset,
        )

        changes.append((start, end, "_qcl_chart"))

    if not changes:
        raise RuntimeError(
            "No native st.plotly_chart calls were found. "
            "No app changes have been written."
        )

    return apply_edits(source, changes), len(changes)


def connect_galaxy(source):
    """
    Route the existing Galaxy figure through the native chart wrapper.

    The existing Galaxy figure and its data remain unchanged.
    Its old custom iframe/starfield is no longer rendered.
    """
    tree = ast.parse(source)

    render_call = exactly_one(
        (
            node
            for node in ast.walk(tree)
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
        "Galaxy iframe render",
    )

    start, end = node_span(source, render_call)
    prefix = indentation_for(source, render_call)

    replacement = (
        prefix
        + '_qcl_chart(chart, key="qcl_galaxy_visual_v1")\n'
    )

    source = apply_edits(
        source,
        [(start, end, replacement)],
    )

    source = source.replace(
        "Scroll to zoom · drag to pan · hover a star for the player profile.",
        "Use the toolbar to zoom · drag to pan · hover a star for stats.",
    )

    return source


def add_imports(source):
    tree = ast.parse(source)

    config = exactly_one(
        (
            node
            for node in tree.body
            if isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Attribute)
            and isinstance(node.value.func.value, ast.Name)
            and node.value.func.value.id == "st"
            and node.value.func.attr == "set_page_config"
        ),
        "'st.set_page_config' call",
    )

    insertion, _ = node_span(source, config)

    imports = (
        MARKER + "\n"
        "import qcl_visuals as _qv\n"
        "from qcl_graphs import chart as _qcl_chart\n\n"
    )

    return apply_edits(
        source,
        [(insertion, insertion, imports)],
    )


def validate_module(path, expected_functions):
    source = path.read_text(encoding="utf-8-sig")
    compile(source, str(path), "exec")
    tree = ast.parse(source)

    defined = {
        node.name
        for node in tree.body
        if isinstance(
            node,
            (ast.FunctionDef, ast.AsyncFunctionDef),
        )
    }

    missing = set(expected_functions) - defined

    if missing:
        raise RuntimeError(
            f"{path.name} is missing required functions: "
            + ", ".join(sorted(missing))
        )


def validate_support_files(directory):
    for filename in REQUIRED_FILES:
        path = directory / filename

        if not path.is_file():
            raise RuntimeError(
                f"Missing {filename}. Put it beside app.py "
                "using that exact filename."
            )

    validate_module(
        directory / "qcl_visuals.py",
        (
            "install_styles",
            "player_card_html",
            "stat_row",
            "rotating_player",
            "profiles",
            "award_row",
        ),
    )

    validate_module(
        directory / "qcl_graphs.py",
        ("chart",),
    )

    validate_module(
        directory / "qcl_router.py",
        ("dispatch",),
    )


def validate_result(source):
    compile(source, "app.py", "exec")
    tree = ast.parse(source)

    remaining_native_calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "st"
        and node.func.attr == "plotly_chart"
    ]

    if remaining_native_calls:
        raise RuntimeError(
            "Validation found unconnected native Plotly calls."
        )

    if MARKER not in source:
        raise RuntimeError("Visual connection marker is missing.")

    dispatcher = exactly_one(
        (
            node
            for node in tree.body
            if is_before_stats_dispatch(node)
        ),
        "final before_stats dispatcher",
    )

    for name in EARLY_FUNCTIONS:
        node = exactly_one(
            (
                node
                for node in tree.body
                if isinstance(node, ast.FunctionDef)
                and node.name == name
            ),
            f"final '{name}' function",
        )

        if node.lineno > dispatcher.lineno:
            raise RuntimeError(
                f"{name} is still defined after early dispatch."
            )


def transform(source):
    if MARKER in source:
        raise RuntimeError(
            "This visual connection is already installed. "
            "No changes were made."
        )

    source = replace_functions(source)
    source, moved_names = move_early_dependencies(source)
    source, chart_count = connect_graph_calls(source)
    source = connect_galaxy(source)
    source = add_imports(source)

    # Remove the exact Pandas deprecation shown in the supplied logs.
    source = source.replace(
        "p_stats.rename(columns={'PIE_Raw': 'PIE'}, inplace=True)",
        "p_stats = p_stats.rename(columns={'PIE_Raw': 'PIE'})",
    )

    validate_result(source)

    return source, chart_count, moved_names


def write_with_backup(app, original_bytes, updated):
    if app.read_bytes() != original_bytes:
        raise RuntimeError(
            "app.py changed during validation. Run the installer again."
        )

    stamp = datetime.now(timezone.utc).strftime(
        "%Y%m%dT%H%M%S%fZ"
    )

    backup = app.with_name(f"{app.name}.{stamp}.bak")
    temporary = app.with_name(
        f".{app.name}.{stamp}.visual-connection.tmp"
    )

    shutil.copy2(app, backup)

    try:
        # Preserve the original app's file permissions.
        shutil.copy2(app, temporary)

        with temporary.open(
            "w",
            encoding="utf-8",
            newline="",
        ) as handle:
            handle.write(updated)

        temporary.replace(app)

    finally:
        if temporary.exists():
            temporary.unlink()

    return backup


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Connect qcl_visuals.py and qcl_graphs.py "
            "to the supplied QCL app.py."
        )
    )

    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write the modified app.py after creating a backup.",
    )

    parser.add_argument(
        "--app",
        type=Path,
        default=Path("app.py"),
        help="Path to app.py. Default: ./app.py",
    )

    args = parser.parse_args()
    app = args.app.resolve()

    if not app.is_file():
        raise RuntimeError(f"App file not found: {app}")

    validate_support_files(app.parent)

    original_bytes = app.read_bytes()
    original = original_bytes.decode("utf-8-sig")

    updated, chart_count, moved_names = transform(original)

    print("\nQCL VISUAL CONNECTION")
    print("=====================")
    print(f"App: {app}")
    print("Modules: qcl_visuals.py + qcl_graphs.py")
    print(f"Connected native Plotly calls: {chart_count}")
    print("Connected Galaxy figure: yes")
    print("Connected player cards: yes")
    print("Connected Spotlight card: yes")
    print("Connected Galaxy stat cards: yes")
    print("Connected award-race cards: yes")
    print("Connected Player Cards profile renderer: yes")
    print(f"Moved early route dependencies: {len(moved_names)}")
    print("Python syntax validation: passed")
    print("Streamlit runtime/browser testing: not performed")

    print(
        "\nExisting trophy-wall markup, QTCG binder, "
        "fantasy-pick boxes, and pack animations are unchanged."
    )
    print(
        "The Galaxy uses native Plotly after this connection; "
        "its old iframe starfield is no longer displayed."
    )
    print(
        "Cards flip on click/tap. They do not continuously spin."
    )

    if not args.apply:
        print("\nPREVIEW ONLY — no files changed.")
        print(
            "Apply with: "
            "python connect_visual.py --apply"
        )
        return

    backup = write_with_backup(
        app,
        original_bytes,
        updated,
    )

    print(f"\nUpdated: {app.name}")
    print(f"Backup: {backup.name}")
    print(
        "\nCommit the modified app.py, qcl_visuals.py, "
        "and qcl_graphs.py to spam_hub/main."
    )
    print(
        'After deployment, check for '
        '"QCL Visuals V1 · connected" in the sidebar.'
    )


if __name__ == "__main__":
    try:
        main()

    except (
        OSError,
        RuntimeError,
        SyntaxError,
        UnicodeError,
    ) as exc:
        print(f"\nSTOPPED: {exc}", file=sys.stderr)
        raise SystemExit(1)
