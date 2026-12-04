#!/usr/bin/env python3
"""
Move QCL account/community pages ahead of the statistics pipeline.

Expected files:
    qcl_hub.py
    qcl_router.py

Dry run:
    python migrate_qcl_account_routes.py

Apply:
    python migrate_qcl_account_routes.py --apply

The script parses and validates both generated files before writing.
It does not import Streamlit or execute the dashboard.
"""

import argparse
import ast
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sys


MIGRATION_MARKER = "# QCL ACCOUNT ROUTING MIGRATION v1"

PAGE_ROUTES = {
    "👤 My Profile": ("render_profile_page", "user"),
    "🎁 Open Packs": ("render_open_pack", "user"),
    "🃏 Player Cards": ("render_merged_cards_v2", "none"),
    "💬 Discord": ("render_discord_page", "none"),
}

MOVE_NAMES = (
    "_TIER_CLASS",
    "render_open_pack",
    "_base",
    "_load_json",
    "_CARD_FIELDS",
    "_merge_one",
    "get_merged_players",
    "render_merged_cards_v2",
    "QCL_GUILD_ID",
    "_hub_discord_widget",
    "render_discord_page",
)


def parse_source(source, filename):
    try:
        return ast.parse(source, filename=str(filename))
    except SyntaxError as exc:
        raise RuntimeError(
            f"{filename} cannot be parsed with this Python version: "
            f"{exc.msg}, line {exc.lineno}. "
            "Run this script with the Python version used by the app."
        ) from exc


def bound_names(node):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return {node.name}

    if isinstance(node, ast.Assign):
        return {
            target.id
            for target in node.targets
            if isinstance(target, ast.Name)
        }

    if isinstance(node, ast.AnnAssign):
        if isinstance(node.target, ast.Name):
            return {node.target.id}

    return set()


def node_span(node):
    start = node.lineno - 1
    decorators = getattr(node, "decorator_list", ())
    if decorators:
        start = min(start, *(item.lineno - 1 for item in decorators))
    return start, node.end_lineno


def node_text(lines, node):
    start, end = node_span(node)
    return "".join(lines[start:end])


def unique_binding(tree, name):
    matches = [
        node for node in tree.body
        if name in bound_names(node)
    ]
    if len(matches) != 1:
        raise RuntimeError(
            f"Expected exactly one top-level definition of {name!r}; "
            f"found {len(matches)}."
        )
    return matches[0]


def is_view_comparison(test, page):
    return (
        isinstance(test, ast.Compare)
        and isinstance(test.left, ast.Name)
        and test.left.id == "view_mode"
        and len(test.ops) == 1
        and isinstance(test.ops[0], ast.Eq)
        and len(test.comparators) == 1
        and isinstance(test.comparators[0], ast.Constant)
        and test.comparators[0].value == page
    )


def single_call_to(body, name):
    return (
        len(body) == 1
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Call)
        and isinstance(body[0].value.func, ast.Name)
        and body[0].value.func.id == name
    )


def unique_node(nodes, description):
    matches = list(nodes)
    if len(matches) != 1:
        raise RuntimeError(
            f"Expected exactly one {description}; found {len(matches)}."
        )
    return matches[0]


def migrate_hub(source, filename):
    tree = parse_source(source, filename)
    lines = source.splitlines(keepends=True)

    moved_nodes = [
        unique_binding(tree, name)
        for name in MOVE_NAMES
    ]

    dispatch_node = unique_node(
        (
            node for node in tree.body
            if isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and node.value.func.id == "dispatch_qcl_page"
            and any(
                keyword.arg == "phase"
                and isinstance(keyword.value, ast.Constant)
                and keyword.value.value == "before_stats"
                for keyword in node.value.keywords
            )
        ),
        "before_stats dispatch",
    )

    profile_node = unique_node(
        (
            node for node in tree.body
            if isinstance(node, ast.If)
            and is_view_comparison(node.test, "👤 My Profile")
        ),
        "inline Profile handler",
    )

    if profile_node.orelse:
        raise RuntimeError(
            "The Profile handler has an unexpected else branch; "
            "no files were changed."
        )

    pack_handler = unique_node(
        (
            node for node in tree.body
            if isinstance(node, ast.If)
            and is_view_comparison(node.test, "🎁 Open Packs")
            and single_call_to(node.body, "render_open_pack")
            and not node.orelse
        ),
        "inline Open Packs handler",
    )

    card_handler = unique_node(
        (
            node for node in tree.body
            if isinstance(node, ast.If)
            and single_call_to(node.body, "render_merged_cards_v2")
            and len(node.orelse) == 1
            and isinstance(node.orelse[0], ast.If)
            and is_view_comparison(
                node.orelse[0].test, "💬 Discord"
            )
            and single_call_to(
                node.orelse[0].body, "render_discord_page"
            )
            and not node.orelse[0].orelse
        ),
        "combined Player Cards / Discord handler",
    )

    for node in moved_nodes:
        if node.lineno <= dispatch_node.lineno:
            raise RuntimeError(
                "A renderer/helper is already above early dispatch. "
                "This file does not match the expected migration layout."
            )

    # Preserve the existing Profile implementation, but make it callable.
    profile_lines = lines[
        profile_node.body[0].lineno - 1:
        profile_node.body[-1].end_lineno
    ]
    profile_body = "".join(profile_lines)

    identity_line = "    _u = current_user()\n"
    if profile_body.count(identity_line) != 1:
        raise RuntimeError(
            "Could not identify the Profile identity lookup safely."
        )
    profile_body = profile_body.replace(
        identity_line,
        "    _u = user\n",
        1,
    )

    # Saving a profile must invalidate the cached social_links.json read.
    replace_line = "            _o.replace(_tmp, _p)\n"
    if profile_body.count(replace_line) != 1:
        raise RuntimeError(
            "Could not identify the Profile save operation safely."
        )
    profile_body = profile_body.replace(
        replace_line,
        replace_line + "            _load_json.clear()\n",
        1,
    )

    profile_function = (
        "def render_profile_page(user):\n"
        '    """Account profile page; independent of league statistics."""\n'
        + profile_body
    )

    early_block = (
        "\n"
        + MIGRATION_MARKER
        + "\n"
        "# Root path is required before the analytics asset section runs.\n"
        "_ASSET_BASE = os.path.dirname(os.path.abspath(__file__))\n\n"
        + "\n\n".join(
            node_text(lines, node).rstrip()
            for node in moved_nodes
        )
        + "\n\n"
        + profile_function.rstrip()
        + "\n\n"
    )

    remove_nodes = moved_nodes + [
        profile_node,
        pack_handler,
        card_handler,
    ]

    removed_lines = set()
    for node in remove_nodes:
        start, end = node_span(node)
        span = set(range(start, end))
        if removed_lines.intersection(span):
            raise RuntimeError("Overlapping source edits detected.")
        removed_lines.update(span)

    insertion_line = dispatch_node.lineno - 1
    output = []

    for index, line in enumerate(lines):
        if index == insertion_line:
            output.append(early_block)
        if index not in removed_lines:
            output.append(line)

    result = "".join(output)
    result_tree = parse_source(result, filename)

    early_dispatch = next(
        node for node in result_tree.body
        if isinstance(node, ast.Expr)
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

    for renderer, _argument in PAGE_ROUTES.values():
        definition = unique_binding(result_tree, renderer)
        if definition.lineno >= early_dispatch.lineno:
            raise RuntimeError(
                f"{renderer} is not defined before early dispatch."
            )

    return result


def migrate_router(source, filename):
    tree = parse_source(source, filename)
    routes_node = unique_binding(tree, "ROUTES")

    if not isinstance(routes_node, ast.Assign):
        raise RuntimeError("ROUTES must be a normal dictionary assignment.")

    routes_dict = routes_node.value
    if not isinstance(routes_dict, ast.Dict):
        raise RuntimeError("ROUTES must be a dictionary literal.")

    existing_pages = {
        key.value
        for key in routes_dict.keys
        if isinstance(key, ast.Constant)
        and isinstance(key.value, str)
    }

    conflicts = existing_pages.intersection(PAGE_ROUTES)
    if conflicts:
        raise RuntimeError(
            "Some account routes already exist: "
            + ", ".join(sorted(conflicts))
            + ". No files were changed."
        )

    lines = source.splitlines(keepends=True)
    closing_index = routes_dict.end_lineno - 1

    if lines[closing_index].strip() != "}":
        raise RuntimeError(
            "Expected ROUTES to end with a standalone closing brace."
        )

    previous_index = closing_index - 1
    while previous_index >= 0 and not lines[previous_index].strip():
        previous_index -= 1

    if not lines[previous_index].rstrip().endswith(","):
        raise RuntimeError(
            "Expected a trailing comma on the final existing route."
        )

    entries = []
    for page, (renderer, argument) in PAGE_ROUTES.items():
        entries.append(
            f"    {page!r}: Route(\n"
            '        phase="before_stats",\n'
            f"        renderer={renderer!r},\n"
            f"        argument={argument!r},\n"
            "    ),\n"
        )

    lines.insert(closing_index, "".join(entries))
    result = "".join(lines)
    parse_source(result, filename)
    return result


def main():
    parser = argparse.ArgumentParser(
        description="Separate QCL account routes from statistics loading."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("."),
        help="Directory containing qcl_hub.py and qcl_router.py.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write validated changes and create timestamped backups.",
    )
    args = parser.parse_args()

    root = args.root.resolve()
    hub_path = root / "qcl_hub.py"
    router_path = root / "qcl_router.py"

    for path in (hub_path, router_path):
        if not path.is_file():
            raise RuntimeError(f"Required file not found: {path}")

    hub_source = hub_path.read_text(encoding="utf-8")
    router_source = router_path.read_text(encoding="utf-8")

    if MIGRATION_MARKER in hub_source:
        raise RuntimeError(
            "This migration marker is already present. "
            "Do not apply the migration twice."
        )

    updated_hub = migrate_hub(hub_source, hub_path)
    updated_router = migrate_router(router_source, router_path)

    # Compile without importing or executing either application module.
    compile(updated_hub, str(hub_path), "exec")
    compile(updated_router, str(router_path), "exec")

    print("Validated:")
    print("  Profile renderer extracted.")
    print("  Account/community dependencies moved before early dispatch.")
    print("  Four before_stats routes registered.")
    print("  Old account/community page handlers removed.")
    print("  Profile JSON cache cleared after saves.")
    print("  Both generated files compile.")

    if not args.apply:
        print("\nDry run only. No files changed.")
        print("Apply with: python migrate_qcl_account_routes.py --apply")
        return

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")

    for path in (hub_path, router_path):
        backup = path.with_name(f"{path.name}.{timestamp}.bak")
        shutil.copy2(path, backup)
        print(f"Backup: {backup.name}")

    # Pause the running app while applying: these are two separate file writes.
    hub_path.write_text(updated_hub, encoding="utf-8")
    router_path.write_text(updated_router, encoding="utf-8")

    print("\nMigration applied. Restart Streamlit and run the smoke tests.")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, SyntaxError) as exc:
        print(f"Migration failed: {exc}", file=sys.stderr)
        sys.exit(1)
