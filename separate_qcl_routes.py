#!/usr/bin/env python3
"""
Separate QCL account/community routes from the analytics pipeline.

Dry run:
    python separate_qcl_routes.py

Apply:
    python separate_qcl_routes.py --apply

Alternate project directory:
    python separate_qcl_routes.py --root /path/to/project --apply

Uses only Python's standard library.
Does not import or execute the Streamlit application.
"""

import argparse
import ast
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sys


MARKER = "# QCL ACCOUNT ROUTES SEPARATED v1"

ACCOUNT_ROUTES = {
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


def require_one(items, description):
    items = list(items)
    if len(items) != 1:
        raise RuntimeError(
            f"Expected one {description}; found {len(items)}. "
            "No migration was applied."
        )
    return items[0]


def parse(source, path):
    try:
        return ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        raise RuntimeError(
            f"Cannot parse {path.name}: {exc.msg} "
            f"(line {exc.lineno}). Run this script using the same "
            "Python version as your app. The supplied dashboard may "
            "require Python 3.12+ because of its f-string syntax."
        ) from exc


def binding_names(node):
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


def binding(tree, name):
    return require_one(
        (
            node for node in tree.body
            if name in binding_names(node)
        ),
        f"top-level binding for {name}",
    )


def span(node):
    first = node.lineno - 1
    for decorator in getattr(node, "decorator_list", ()):
        first = min(first, decorator.lineno - 1)
    return first, node.end_lineno


def extract(lines, node):
    start, end = span(node)
    return "".join(lines[start:end])


def call_name(node):
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        return node.func.id
    return None


def early_dispatch(tree):
    return require_one(
        (
            node for node in tree.body
            if isinstance(node, ast.Expr)
            and call_name(node.value) == "dispatch_qcl_page"
            and any(
                keyword.arg == "phase"
                and isinstance(keyword.value, ast.Constant)
                and keyword.value.value == "before_stats"
                for keyword in node.value.keywords
            )
        ),
        "before_stats dispatch",
    )


def compares_page(test, page):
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


def only_renderer_call(body, renderer):
    return (
        len(body) == 1
        and isinstance(body[0], ast.Expr)
        and call_name(body[0].value) == renderer
    )


def migrate_hub(source, path):
    if MARKER in source:
        raise RuntimeError(
            "The Hub already contains this migration marker. "
            "Do not apply it twice."
        )

    tree = parse(source, path)
    lines = source.splitlines(keepends=True)
    dispatch = early_dispatch(tree)
    moved = [binding(tree, name) for name in MOVE_NAMES]

    if any(node.lineno < dispatch.lineno for node in moved):
        raise RuntimeError(
            "Some account helpers are already above dispatch. "
            "This Hub has a partially changed layout; review it first."
        )

    profile = require_one(
        (
            node for node in tree.body
            if isinstance(node, ast.If)
            and compares_page(node.test, "👤 My Profile")
            and not node.orelse
        ),
        "inline Profile handler",
    )

    packs = require_one(
        (
            node for node in tree.body
            if isinstance(node, ast.If)
            and compares_page(node.test, "🎁 Open Packs")
            and only_renderer_call(node.body, "render_open_pack")
            and not node.orelse
        ),
        "inline Open Packs handler",
    )

    cards_discord = require_one(
        (
            node for node in tree.body
            if isinstance(node, ast.If)
            and only_renderer_call(
                node.body, "render_merged_cards_v2"
            )
            and len(node.orelse) == 1
            and isinstance(node.orelse[0], ast.If)
            and compares_page(
                node.orelse[0].test, "💬 Discord"
            )
            and only_renderer_call(
                node.orelse[0].body, "render_discord_page"
            )
            and not node.orelse[0].orelse
        ),
        "combined Player Cards / Discord handler",
    )

    # Keep the existing Profile UI and save behavior.
    # Its former if-body already has function-body indentation.
    profile_body = "".join(
        lines[
            profile.body[0].lineno - 1:
            profile.body[-1].end_lineno
        ]
    )

    identity = "    _u = current_user()\n"
    save = "            _o.replace(_tmp, _p)\n"

    if profile_body.count(identity) != 1:
        raise RuntimeError("Profile identity lookup did not match.")

    if profile_body.count(save) != 1:
        raise RuntimeError("Profile save operation did not match.")

    profile_body = profile_body.replace(
        identity, "    _u = user\n", 1
    )
    profile_body = profile_body.replace(
        save,
        save + "            _load_json.clear()\n",
        1,
    )

    profile_function = (
        "def render_profile_page(user):\n"
        '    """Render the account profile without league statistics."""\n'
        + profile_body
    )

    # _base() and Profile need this path before the later asset section.
    block = (
        "\n"
        + MARKER
        + "\n"
        "# These pages must be defined before before_stats dispatch.\n"
        "try:\n"
        "    _ASSET_BASE = os.path.dirname(os.path.abspath(__file__))\n"
        "except NameError:\n"
        "    _ASSET_BASE = os.getcwd()\n\n"
        + "\n\n".join(
            extract(lines, node).rstrip()
            for node in moved
        )
        + "\n\n"
        + profile_function.rstrip()
        + "\n\n"
    )

    removed = set()
    for node in moved + [profile, packs, cards_discord]:
        start, end = span(node)
        indexes = set(range(start, end))
        if removed.intersection(indexes):
            raise RuntimeError("Overlapping Hub edits detected.")
        removed.update(indexes)

    insertion = dispatch.lineno - 1
    output = []

    for index, line in enumerate(lines):
        if index == insertion:
            output.append(block)
        if index not in removed:
            output.append(line)

    result = "".join(output)
    updated = parse(result, path)
    updated_dispatch = early_dispatch(updated)

    # Verify that all moved dependencies exist before dispatch.
    for name in MOVE_NAMES + ("render_profile_page",):
        if binding(updated, name).lineno >= updated_dispatch.lineno:
            raise RuntimeError(
                f"{name} is not defined before early dispatch."
            )

    # Verify the normal statistics load still follows early dispatch.
    normal_load = require_one(
        (
            node for node in updated.body
            if isinstance(node, ast.Assign)
            and "_loaded" in binding_names(node)
            and call_name(node.value) == "load_data"
        ),
        "normal statistics load",
    )

    if normal_load.lineno <= updated_dispatch.lineno:
        raise RuntimeError(
            "The normal statistics load is not after early dispatch."
        )

    compile(result, str(path), "exec")
    return result


def route_fields(value):
    if not isinstance(value, ast.Call):
        return None

    if not isinstance(value.func, ast.Name) or value.func.id != "Route":
        return None

    return {
        keyword.arg: keyword.value.value
        for keyword in value.keywords
        if keyword.arg
        and isinstance(keyword.value, ast.Constant)
    }


def migrate_router(source, path):
    tree = parse(source, path)
    routes = binding(tree, "ROUTES")

    if not isinstance(routes, ast.Assign):
        raise RuntimeError("ROUTES must be a dictionary assignment.")

    dictionary = routes.value
    if not isinstance(dictionary, ast.Dict):
        raise RuntimeError("ROUTES must be a dictionary literal.")

    existing = {}

    for key, value in zip(dictionary.keys, dictionary.values):
        if isinstance(key, ast.Constant):
            page = key.value
            if page in ACCOUNT_ROUTES and page in existing:
                raise RuntimeError(f"Duplicate router entry: {page}")
            existing[page] = value

    missing = []

    for page, (renderer, argument) in ACCOUNT_ROUTES.items():
        if page not in existing:
            missing.append((page, renderer, argument))
            continue

        fields = route_fields(existing[page])

        if (
            fields is None
            or fields.get("phase") != "before_stats"
            or fields.get("renderer") != renderer
            or fields.get("argument", "none") != argument
            or fields.get("access", "public") != "public"
            or fields.get("module") is not None
        ):
            raise RuntimeError(
                f"Existing route does not match the expected "
                f"account renderer: {page}"
            )

    if not missing:
        compile(source, str(path), "exec")
        return source

    lines = source.splitlines(keepends=True)
    closing = dictionary.end_lineno - 1

    if lines[closing].strip() != "}":
        raise RuntimeError(
            "Expected a standalone closing brace for ROUTES."
        )

    entries = "".join(
        f"    {page!r}: Route(\n"
        '        phase="before_stats",\n'
        f"        renderer={renderer!r},\n"
        f"        argument={argument!r},\n"
        "    ),\n"
        for page, renderer, argument in missing
    )

    # The supplied ROUTES dictionary already has a trailing comma.
    previous = closing - 1
    while previous >= 0 and not lines[previous].strip():
        previous -= 1

    if not lines[previous].rstrip().endswith(","):
        raise RuntimeError(
            "Expected a trailing comma on the last existing route."
        )

    lines.insert(closing, entries)
    result = "".join(lines)
    parse(result, path)
    compile(result, str(path), "exec")
    return result


def main():
    parser = argparse.ArgumentParser(
        description="Separate QCL account pages from statistics loading."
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
        help="Write the changes after validation and backups.",
    )
    args = parser.parse_args()

    root = args.root.resolve()
    hub = root / "qcl_hub.py"
    router = root / "qcl_router.py"

    for path in (hub, router):
        if not path.is_file():
            raise RuntimeError(f"Required file not found: {path}")

    original_hub = hub.read_text(encoding="utf-8")
    original_router = router.read_text(encoding="utf-8")

    updated_hub = migrate_hub(original_hub, hub)
    updated_router = migrate_router(original_router, router)

    print("Source validation passed:")
    print("  Profile extracted into render_profile_page(user).")
    print("  Pack, card, and Discord renderers moved before dispatch.")
    print("  Required account helpers moved with their renderers.")
    print("  Root asset path available before account rendering.")
    print("  Old account page handlers removed.")
    print("  Profile cache invalidated after successful saves.")
    print("  All four routes registered as before_stats.")
    print("  Both resulting Python files compile.")
    print("  Draft Room and analytics code remain in place.")

    if not args.apply:
        print("\nDry run only: no files changed.")
        print("Apply with:")
        print("  python separate_qcl_routes.py --apply")
        return

    # Detect edits made while the migration was validating.
    if (
        hub.read_text(encoding="utf-8") != original_hub
        or router.read_text(encoding="utf-8") != original_router
    ):
        raise RuntimeError(
            "A source file changed during validation. Run again."
        )

    stamp = datetime.now(timezone.utc).strftime(
        "%Y%m%dT%H%M%S%fZ"
    )

    changes = [(hub, updated_hub)]
    if updated_router != original_router:
        changes.append((router, updated_router))

    backups = {}
    for path, _ in changes:
        backup = path.with_name(f"{path.name}.{stamp}.bak")
        shutil.copy2(path, backup)
        backups[path] = backup
        print(f"Backup created: {backup.name}")

    try:
        for path, content in changes:
            path.write_text(content, encoding="utf-8")
    except OSError:
        for path, backup in backups.items():
            shutil.copy2(backup, path)
        raise

    print("\nSeparation applied. Restart Streamlit.")
    print("Runtime smoke tests are still required.")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, SyntaxError) as exc:
        print(f"Migration failed: {exc}", file=sys.stderr)
        sys.exit(1)
