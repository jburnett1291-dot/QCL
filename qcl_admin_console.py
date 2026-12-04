"""Owner/PIN-protected GitHub file manager for the QCL Streamlit Hub."""

from __future__ import annotations

import ast
import base64
import difflib
import hashlib
import hmac
import io
import json
import re
import time
import uuid
from pathlib import PurePosixPath
from urllib.parse import quote


GITHUB_API = "https://api.github.com"
MAX_FILES = 30
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_BATCH_BYTES = 30 * 1024 * 1024
MAX_EDITOR_BYTES = 1024 * 1024

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
TEXT_EXTENSIONS = {
    ".py", ".json", ".csv", ".md", ".txt", ".toml",
    ".yaml", ".yml", ".html", ".css", ".js", ".jsx",
    ".ts", ".tsx", ".xml", ".sql", ".ini", ".cfg",
}
ALLOWED_EXTENSIONS = IMAGE_EXTENSIONS | TEXT_EXTENSIONS | {
    ".pdf", ".docx", ".xlsx",
}
CODE_EXTENSIONS = {
    ".py", ".html", ".css", ".js", ".jsx", ".ts", ".tsx",
    ".toml", ".yaml", ".yml", ".sql",
}

_BLOCKED_NAMES = {
    ".env", "credentials.json", "secrets.json", "secrets.toml",
    "id_rsa", "id_ed25519",
}
_SECRET_PATTERNS = (
    re.compile(rb"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(rb"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(
        rb"(?:discord\.com|discordapp\.com)/api/webhooks/"
        rb"\d{16,}/[A-Za-z0-9_-]{20,}"
    ),
    re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(
        rb"""(?im)^\s*["']?(?:DISCORD_CLIENT_SECRET|QCL_SIGNING_SECRET|"""
        rb"""SESSION_SECRET|QCL_REGISTRATION_WEBHOOK_URL|GITHUB_TOKEN|"""
        rb"""QCL_ADMIN_GITHUB_TOKEN|QCL_ADMIN_BOT_GITHUB_TOKEN|"""
        rb"""BOT_TOKEN|DISCORD_TOKEN|QCL_ADMIN_PIN|ADMIN_PIN)["']?"""
        rb"""\s*[:=]\s*["']?(?!your\b|<|os\.|str\(|config\(|_cfg\()"""
        rb"""[A-Za-z0-9_./:+-]{6,}"""
    ),
)


class AdminConsoleError(ValueError):
    """A safe-to-display validation or GitHub failure."""


def time_now():
    return time.time()


def configured_owner_ids(value):
    if isinstance(value, str):
        candidates = re.split(r"[\s,;]+", value.strip())
    elif isinstance(value, (list, tuple, set)):
        candidates = [str(item).strip() for item in value]
    else:
        candidates = []
    return {item for item in candidates if item.isdigit()}


def is_owner_id(user_id, allowlist):
    uid = str(user_id or "")
    return uid.isdigit() and uid in configured_owner_ids(allowlist)


def pin_matches(provided, configured):
    expected = str(configured or "")
    supplied = str(provided or "")
    return bool(
        re.fullmatch(r"\d{6,12}", expected)
        and re.fullmatch(r"\d{6,12}", supplied)
        and hmac.compare_digest(supplied, expected)
    )


def record_pin_attempt(state, user_id, provided, configured):
    now = time_now()
    locked_until = float(state.get("qcl_admin_locked_until", 0) or 0)
    if locked_until > now:
        return False, "Too many incorrect PIN attempts. Try again later."
    if locked_until:
        state["qcl_admin_pin_attempts"] = 0
        state.pop("qcl_admin_locked_until", None)

    if pin_matches(provided, configured):
        state["qcl_admin_user_id"] = str(user_id)
        state["qcl_admin_expires_at"] = now + 30 * 60
        state["qcl_admin_pin_attempts"] = 0
        state.pop("qcl_admin_pin_message", None)
        return True, ""

    attempts = int(state.get("qcl_admin_pin_attempts", 0) or 0) + 1
    state["qcl_admin_pin_attempts"] = attempts
    if attempts >= 5:
        state["qcl_admin_locked_until"] = now + 15 * 60
        return False, "Too many incorrect PIN attempts. Try again in 15 minutes."
    return False, "That PIN was not accepted."


def _rerun(st):
    if hasattr(st, "rerun"):
        st.rerun()
    else:
        st.experimental_rerun()


def _validate_repo_name(repo):
    value = str(repo or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", value):
        raise AdminConsoleError("Configure a GitHub repository as owner/name.")
    return value


def _validate_branch(branch):
    value = str(branch or "").strip()
    parts = value.split("/")
    if (
        not value
        or not re.fullmatch(r"[A-Za-z0-9._/-]+", value)
        or ".." in value
        or "//" in value
        or value.endswith(".")
        or any(
            not part
            or part.startswith(".")
            or part.endswith(".lock")
            for part in parts
        )
    ):
        raise AdminConsoleError("Configure a valid GitHub branch name.")
    return value


def _validate_path(path):
    value = str(path or "").strip()
    parts = value.split("/")
    if (
        not value
        or value.startswith("/")
        or "\\" in value
        or any(
            not part
            or part in {".", ".."}
            or part.startswith(".")
            or any(ord(char) < 32 for char in part)
            for part in parts
        )
    ):
        raise AdminConsoleError(
            "Use a repository-relative path without hidden or parent folders."
        )
    for part in parts:
        lower = part.casefold()
        if (
            lower in _BLOCKED_NAMES
            or "credential" in lower
            or "secret" in lower
            or lower.endswith((".env", ".pem", ".p12", ".pfx", ".key"))
        ):
            raise AdminConsoleError(
                "Credential, secret, and private-key paths are blocked."
            )
    return value


def _validate_folder(folder):
    value = str(folder or "").strip().rstrip("/")
    return _validate_path(value) if value else ""


def _extension(path):
    return PurePosixPath(path).suffix.casefold()


def _contains_secret(content):
    return any(pattern.search(content) for pattern in _SECRET_PATTERNS)


def _validate_content(path, content):
    _validate_path(path)
    extension = _extension(path)
    if extension not in ALLOWED_EXTENSIONS:
        raise AdminConsoleError(f"Unsupported file type: {path}")
    if not isinstance(content, (bytes, bytearray)):
        raise AdminConsoleError(f"Could not read {path}.")
    content = bytes(content)
    if len(content) > MAX_FILE_BYTES:
        raise AdminConsoleError(f"{path} exceeds the 10 MB limit.")
    if _contains_secret(content):
        raise AdminConsoleError(
            f"{path} appears to contain a credential. Publishing is blocked."
        )
    if extension in TEXT_EXTENSIONS:
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            raise AdminConsoleError(f"{path} must use UTF-8 text.") from None
        try:
            if extension == ".json":
                json.loads(text)
            elif extension == ".py":
                ast.parse(text, filename=path)
        except (ValueError, SyntaxError) as exc:
            line = getattr(exc, "lineno", None)
            suffix = f" near line {line}" if line else ""
            raise AdminConsoleError(
                f"{path} has invalid syntax{suffix}."
            ) from None
    return content


def build_upload_manifest(upload_items, folder="", destination="qcl"):
    if destination not in {"qcl", "bot"}:
        raise AdminConsoleError("Choose a supported destination.")
    items = list(upload_items or [])
    if not items or len(items) > MAX_FILES:
        raise AdminConsoleError(f"Choose between 1 and {MAX_FILES} files.")
    folder = _validate_folder(folder)
    manifest, seen = [], set()
    for filename, content in items:
        name = str(filename or "").strip()
        if "/" in name or "\\" in name:
            raise AdminConsoleError("Uploaded filenames cannot contain folders.")
        path = f"{folder}/{name}" if folder else name
        content = _validate_content(path, content)
        if path.casefold() in seen:
            raise AdminConsoleError("Two files target the same path.")
        seen.add(path.casefold())
        manifest.append({
            "path": path,
            "name": name,
            "content": content,
            "size": len(content),
            "action": "write",
        })
    if sum(item["size"] for item in manifest) > MAX_BATCH_BYTES:
        raise AdminConsoleError("The batch exceeds 30 MB.")
    return manifest


def manifest_digest(manifest, repo, branch):
    digest = hashlib.sha256()
    digest.update(f"{repo}:{branch}\0".encode())
    for item in sorted(manifest, key=lambda entry: entry["path"]):
        digest.update(item["path"].encode())
        digest.update(b"\0")
        digest.update(item.get("action", "write").encode())
        digest.update(b"\0")
        digest.update(item.get("content", b""))
        digest.update(b"\0")
    return digest.hexdigest()


def _api_request(http, token, method, endpoint, payload=None):
    try:
        response = http.request(
            method,
            f"{GITHUB_API}{endpoint}",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "QCL-Streamlit-Admin",
            },
            json=payload,
            timeout=25,
        )
    except Exception:
        raise AdminConsoleError(
            "GitHub could not be reached. If publishing was in progress, "
            "check GitHub history before retrying; the outcome may be unknown."
        ) from None
    if response.status_code not in {200, 201}:
        raise AdminConsoleError(
            f"GitHub rejected the request (HTTP {response.status_code}). "
            "Check repository permissions, branch rules, and the target branch."
        )
    try:
        return response.json()
    except (ValueError, TypeError):
        raise AdminConsoleError("GitHub returned an unreadable response.") from None


def check_repository(http, token, repo, require_private=False):
    if not str(token or "").strip():
        raise AdminConsoleError(
            "Configure the GitHub token in Streamlit secrets."
        )
    repo = _validate_repo_name(repo)
    data = _api_request(http, token, "GET", f"/repos/{repo}")
    if str(data.get("full_name", "")).casefold() != repo.casefold():
        raise AdminConsoleError("GitHub resolved a different repository.")
    if require_private and data.get("private") is not True:
        raise AdminConsoleError("Bot files require a verified private repository.")
    permissions = data.get("permissions") or {}
    if not any(
        permissions.get(key) is True for key in ("push", "maintain", "admin")
    ):
        raise AdminConsoleError("The GitHub account lacks repository write access.")
    return data


def _head(http, token, repo, branch):
    ref = _api_request(
        http, token, "GET",
        f"/repos/{repo}/git/ref/heads/{quote(branch, safe='/')}",
    )
    sha = str((ref.get("object") or {}).get("sha") or "")
    if not re.fullmatch(r"[0-9a-f]{40,64}", sha):
        raise AdminConsoleError("The branch has no readable commit.")
    return sha


def _snapshot(http, token, repo, branch, require_private):
    check_repository(http, token, repo, require_private)
    head = _head(http, token, repo, branch)
    commit = _api_request(
        http, token, "GET", f"/repos/{repo}/git/commits/{head}"
    )
    tree_sha = str((commit.get("tree") or {}).get("sha") or "")
    if not tree_sha:
        raise AdminConsoleError("The branch has no readable tree.")
    tree = _api_request(
        http, token, "GET",
        f"/repos/{repo}/git/trees/{tree_sha}?recursive=1",
    )
    if tree.get("truncated"):
        raise AdminConsoleError(
            "GitHub truncated this repository tree. File management is "
            "disabled rather than using an incomplete listing."
        )
    files = {
        item["path"]: item
        for item in tree.get("tree", [])
        if isinstance(item, dict)
        and item.get("type") == "blob"
        and isinstance(item.get("path"), str)
    }
    return {"head": head, "tree": tree_sha, "files": files, "bytes": {}}


def _read_file(http, token, repo, snapshot, path):
    path = _validate_path(path)
    item = snapshot["files"].get(path)
    if not item:
        raise AdminConsoleError("That file does not exist in the loaded snapshot.")
    if item.get("mode") not in {"100644", "100755"}:
        raise AdminConsoleError("Symlinks and special files are not supported.")
    if int(item.get("size", 0) or 0) > MAX_FILE_BYTES:
        raise AdminConsoleError("This file exceeds the 10 MB console limit.")
    if path not in snapshot["bytes"]:
        blob = _api_request(
            http, token, "GET", f"/repos/{repo}/git/blobs/{item['sha']}"
        )
        if blob.get("encoding") != "base64":
            raise AdminConsoleError("GitHub returned an unsupported file encoding.")
        try:
            content = base64.b64decode(blob["content"])
        except (ValueError, KeyError, TypeError):
            raise AdminConsoleError("GitHub returned an unreadable file.") from None
        if len(content) > MAX_FILE_BYTES:
            raise AdminConsoleError("This file exceeds the console size limit.")
        if _contains_secret(content):
            raise AdminConsoleError(
                "This file appears to contain a credential. Preview and download "
                "are blocked; inspect it securely outside this console."
            )
        snapshot["bytes"][path] = content
    return snapshot["bytes"][path]


def _stage(work, changes):
    candidate = dict(work["staged"])
    files = work["snapshot"]["files"]
    for change in changes:
        path = _validate_path(change["path"])
        existing = files.get(path)
        if existing and existing.get("mode") not in {"100644", "100755"}:
            raise AdminConsoleError("Cannot modify a symlink or special file.")
        if change["action"] == "delete":
            if not existing:
                raise AdminConsoleError(f"Cannot delete a missing file: {path}")
            candidate[path] = {"path": path, "action": "delete"}
        else:
            content = _validate_content(path, change["content"])
            candidate[path] = {
                "path": path, "action": "write",
                "content": content, "size": len(content),
            }

    if len(candidate) > MAX_FILES:
        raise AdminConsoleError(f"Stage no more than {MAX_FILES} files.")
    if sum(len(item.get("content", b"")) for item in candidate.values()) > MAX_BATCH_BYTES:
        raise AdminConsoleError("Staged content exceeds 30 MB.")

    paths = sorted(candidate)
    folded = [path.casefold() for path in paths]
    if len(folded) != len(set(folded)):
        raise AdminConsoleError("Case-only duplicate paths are blocked.")

    available_paths = set(files) | set(paths)
    for path in paths:
        for parent in PurePosixPath(path).parents:
            parent_name = str(parent)
            if parent_name != "." and parent_name in available_paths:
                raise AdminConsoleError(
                    "A file conflicts with a folder path. Rename the target."
                )

    work["staged"] = candidate


def publish_files(
    http, token, repo, branch, manifest, message,
    require_private=False, expected_head=None, use_pr=False,
):
    """Publish one atomic tree/commit; never force-update a branch."""
    repo = _validate_repo_name(repo)
    branch = _validate_branch(branch)
    message = str(message or "").strip()
    if not message or len(message) > 100:
        raise AdminConsoleError("Enter a commit message of 1–100 characters.")
    if not expected_head:
        raise AdminConsoleError("Load and review a branch snapshot first.")

    snapshot = _snapshot(http, token, repo, branch, require_private)
    if snapshot["head"] != expected_head:
        raise AdminConsoleError(
            "The branch changed after you loaded it. No changes were published. "
            "Download any edits you need, reload the repository, and review again."
        )
    work = {"snapshot": snapshot, "staged": {}}
    _stage(work, manifest)
    if not work["staged"]:
        raise AdminConsoleError("There are no staged changes.")

    entries = []
    for path, item in work["staged"].items():
        old = snapshot["files"].get(path) or {}
        entry = {
            "path": path,
            "mode": old.get("mode", "100644"),
            "type": "blob",
            "sha": None,
        }
        if item["action"] != "delete":
            blob = _api_request(
                http, token, "POST", f"/repos/{repo}/git/blobs",
                {
                    "content": base64.b64encode(item["content"]).decode("ascii"),
                    "encoding": "base64",
                },
            )
            if not blob.get("sha"):
                raise AdminConsoleError("GitHub did not create the file object.")
            entry["sha"] = blob["sha"]
        entries.append(entry)

    tree = _api_request(
        http, token, "POST", f"/repos/{repo}/git/trees",
        {"base_tree": snapshot["tree"], "tree": entries},
    )
    if not tree.get("sha"):
        raise AdminConsoleError("GitHub did not create the staged tree.")
    if tree["sha"] == snapshot["tree"]:
        raise AdminConsoleError("These changes would not alter the repository.")

    commit = _api_request(
        http, token, "POST", f"/repos/{repo}/git/commits",
        {
            "message": message,
            "tree": tree["sha"],
            "parents": [expected_head],
        },
    )
    sha = str(commit.get("sha") or "")
    if not sha:
        raise AdminConsoleError("GitHub did not create the commit.")

    # Refuse a stale branch even if it changed while blobs were uploaded.
    if _head(http, token, repo, branch) != expected_head:
        raise AdminConsoleError(
            "The branch changed during preparation. No branch was updated. "
            "Reload and review the latest files."
        )

    result = {
        "repo": repo,
        "branch": branch,
        "sha": sha,
        "url": f"https://github.com/{repo}/commit/{sha}",
        "pr_url": "",
        "warning": "",
    }
    if use_pr:
        review_branch = f"qcl-admin/{uuid.uuid4().hex}"
        _api_request(
            http, token, "POST", f"/repos/{repo}/git/refs",
            {"ref": f"refs/heads/{review_branch}", "sha": sha},
        )
        result["branch"] = review_branch
        try:
            pr = _api_request(
                http, token, "POST", f"/repos/{repo}/pulls",
                {
                    "title": message,
                    "head": review_branch,
                    "base": branch,
                    "body": (
                        "Prepared through the QCL Streamlit Admin Console.\n\n"
                        f"Reviewed base commit: `{expected_head}`\n\n"
                        "Review the file changes before merging."
                    ),
                },
            )
            result["pr_url"] = str(pr.get("html_url") or "")
        except AdminConsoleError:
            result["warning"] = (
                "The review branch was saved, but PR creation was not confirmed. "
                "Check GitHub's Pull requests page before creating one manually."
            )
            result["url"] = (
                f"https://github.com/{repo}/tree/"
                f"{quote(review_branch, safe='/')}"
            )
    else:
        _api_request(
            http, token, "PATCH",
            f"/repos/{repo}/git/refs/heads/{quote(branch, safe='/')}",
            {"sha": sha, "force": False},
        )
    return result


def _assert_authorized(st, user, config):
    uid = str((user or {}).get("id") or "")
    if (
        not is_owner_id(uid, config("QCL_ADMIN_OWNER_DISCORD_IDS"))
        or st.session_state.get("qcl_admin_user_id") != uid
        or float(st.session_state.get("qcl_admin_expires_at", 0) or 0) <= time_now()
        or (
            st.session_state.get("auth_expires_at") is not None
            and float(st.session_state["auth_expires_at"]) <= time_now()
        )
    ):
        raise AdminConsoleError("Admin access expired. Unlock the console again.")


def _clear_admin_work(state):
    for key in list(state.keys()):
        if key.startswith(("qcl_admin_work_", "qcl_admin_ui_")):
            state.pop(key, None)


def _metadata(http, token, repo, work):
    path = "cards/meta.json"
    pending = work["staged"].get(path)
    if pending:
        if pending["action"] == "delete":
            raise AdminConsoleError(
                "cards/meta.json is staged for deletion. Remove that change first."
            )
        raw = pending["content"]
    elif path in work["snapshot"]["files"]:
        raw = _read_file(http, token, repo, work["snapshot"], path)
    else:
        raw = b"{}"
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise AdminConsoleError("cards/meta.json is not valid UTF-8 JSON.") from None
    if not isinstance(data, dict):
        raise AdminConsoleError("cards/meta.json must contain a JSON object.")
    return data


def _json_bytes(data):
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _validate_card_image(content):
    try:
        from PIL import Image
    except ImportError:
        raise AdminConsoleError(
            "Player-card image validation requires Pillow."
        ) from None
    try:
        with Image.open(io.BytesIO(content)) as image:
            if image.format not in {"PNG", "JPEG", "WEBP", "GIF"}:
                raise ValueError("Unsupported format")
            image.verify()
    except Exception:
        raise AdminConsoleError("The uploaded card is not a valid supported image.") from None


def _render_cards(st, http, token, repo, work, key):
    st.subheader("Player Card Manager")
    st.caption(
        "Artwork and metadata are staged together. Nothing reaches GitHub "
        "until you publish in Review & publish."
    )
    meta = _metadata(http, token, repo, work)
    files = work["snapshot"]["files"]
    cards = sorted(
        path for path in files
        if path.startswith("cards/")
        and len(PurePosixPath(path).parts) == 2
        and _extension(path) in IMAGE_EXTENSIONS
    )
    choice = st.selectbox(
        "Card", ["Create a new card"] + cards, key=f"{key}_card_choice"
    )
    old_path = "" if choice == "Create a new card" else choice
    stem = PurePosixPath(old_path).stem if old_path else ""
    saved = meta.get(stem, {})
    if not isinstance(saved, dict):
        saved = {}

    if old_path:
        st.image(
            _read_file(http, token, repo, work["snapshot"], old_path),
            width=240,
        )

    form_key = hashlib.sha256(choice.encode()).hexdigest()[:12]
    with st.form(f"{key}_card_form_{form_key}"):
        filename = st.text_input(
            "Image filename",
            value=PurePosixPath(old_path).name if old_path else "player_award_s1.png",
            help="Use a unique filename. Existing cards keep their filename.",
            disabled=bool(old_path),
        )
        art = st.file_uploader(
            "Artwork — required for a new card",
            type=["png", "jpg", "jpeg", "webp", "gif"],
        )
        player = st.text_input("Player / gamertag", value=str(saved.get("player", "")))
        team = st.text_input("Team", value=str(saved.get("team", "")))
        award = st.text_input("Award", value=str(saved.get("award", "")))
        stats = st.text_input("Stat summary", value=str(saved.get("stats", "")))
        blurb = st.text_area("Description", value=str(saved.get("blurb", "")))
        existing_highlights = saved.get("highlights", [])
        highlights = st.text_area(
            "Highlights — one per line",
            value="\n".join(
                str(item) for item in existing_highlights
            ) if isinstance(existing_highlights, list) else "",
        )
        save = st.form_submit_button("Stage card and metadata")

    if save:
        name = filename.strip()
        if "/" in name or "\\" in name:
            raise AdminConsoleError("Enter a filename, not a folder path.")
        path = old_path or f"cards/{name}"
        _validate_path(path)
        if _extension(path) not in IMAGE_EXTENSIONS:
            raise AdminConsoleError("Choose a supported card image extension.")
        if not player.strip():
            raise AdminConsoleError("Enter the player's gamertag.")
        if not old_path and (path in files or path in work["staged"]):
            raise AdminConsoleError("That path already exists. Select the existing card.")
        new_stem = PurePosixPath(path).stem
        if not old_path and (
            new_stem in meta
            or any(PurePosixPath(item).stem == new_stem for item in cards)
        ):
            raise AdminConsoleError(
                "That card stem already has art or metadata. Use a unique filename."
            )
        if not old_path and art is None:
            raise AdminConsoleError("Choose artwork for the new card.")
        changes = []
        if art is not None:
            content = art.getvalue()
            _validate_content(path, content)
            _validate_card_image(content)
            changes.append({"path": path, "action": "write", "content": content})

        updated = dict(saved)
        updated.update({
            "player": player.strip(),
            "team": team.strip(),
            "award": award.strip(),
            "stats": stats.strip(),
            "blurb": blurb.strip(),
            "highlights": [
                line.strip() for line in highlights.splitlines() if line.strip()
            ],
        })
        meta[new_stem] = updated
        changes.append({
            "path": "cards/meta.json",
            "action": "write",
            "content": _json_bytes(meta),
        })
        _stage(work, changes)
        _rerun(st)

    if old_path:
        with st.expander("Delete this card"):
            st.warning(
                "This removes the image and its metadata entry. "
                "It does not remove cards from QTCG accounts or market records."
            )
            confirmed = st.text_input(
                "Type DELETE to stage removal", key=f"{key}_card_delete_text"
            )
            if st.button(
                "Stage card deletion",
                disabled=confirmed != "DELETE",
                key=f"{key}_card_delete",
            ):
                if any(
                    item != old_path and PurePosixPath(item).stem == stem
                    for item in cards
                ):
                    raise AdminConsoleError(
                        "Multiple images share this metadata stem. Resolve the "
                        "duplicate filenames before deleting through this manager."
                    )
                meta.pop(stem, None)
                _stage(work, [
                    {"path": old_path, "action": "delete"},
                    {
                        "path": "cards/meta.json",
                        "action": "write",
                        "content": _json_bytes(meta),
                    },
                ])
                _rerun(st)


def _render_browser(st, http, token, repo, work, key):
    snapshot = work["snapshot"]
    safe_files = []
    for path, item in snapshot["files"].items():
        try:
            _validate_path(path)
        except AdminConsoleError:
            continue
        if item.get("mode") in {"100644", "100755"}:
            safe_files.append(path)

    folders = {""}
    for path in safe_files:
        for parent in PurePosixPath(path).parents:
            if str(parent) != ".":
                folders.add(str(parent))
    folder = st.selectbox(
        "Folder", sorted(folders), format_func=lambda item: item or "/",
        key=f"{key}_folder",
    )
    search = st.text_input("Search filenames", key=f"{key}_search")
    paths = sorted(
        path for path in safe_files
        if str(PurePosixPath(path).parent).replace(".", "", 1) == folder
        and search.casefold() in path.casefold()
    )
    # Match parents explicitly, including root.
    paths = sorted(
        path for path in safe_files
        if ("" if str(PurePosixPath(path).parent) == "."
            else str(PurePosixPath(path).parent)) == folder
        and search.casefold() in path.casefold()
    )
    if not paths:
        st.info("No matching files in this folder.")
        return
    path = st.selectbox("File", paths, key=f"{key}_file")
    item = snapshot["files"][path]
    st.caption(f"{path} · {int(item.get('size', 0) or 0):,} bytes")
    content = _read_file(http, token, repo, snapshot, path)
    st.download_button(
        "Download file", content,
        file_name=PurePosixPath(path).name,
        key=f"{key}_download",
    )
    extension = _extension(path)
    if extension in IMAGE_EXTENSIONS:
        st.image(content, width=320)
    elif extension in TEXT_EXTENSIONS:
        if len(content) > MAX_EDITOR_BYTES:
            st.info("Download this file to edit it; the editor limit is 1 MB.")
        else:
            try:
                original = content.decode("utf-8")
            except UnicodeDecodeError:
                raise AdminConsoleError("This text file is not UTF-8.") from None
            pending = work["staged"].get(path) or {}
            start_text = (
                pending["content"].decode("utf-8")
                if pending.get("action") == "write" else original
            )
            editor_key = f"{key}_editor_{item['sha']}"
            edited = st.text_area(
                "Edit UTF-8 text", value=start_text,
                height=360, key=editor_key,
            )
            if extension not in {".json", ".py"}:
                st.caption(
                    "JSON and Python receive syntax checks. Other formats "
                    "are checked for UTF-8 and credential patterns only."
                )
            if st.button("Stage text changes", key=f"{key}_save_text"):
                _stage(work, [{
                    "path": path, "action": "write",
                    "content": edited.encode("utf-8"),
                }])
                _rerun(st)
    else:
        st.caption("No inline preview for this file type.")

    with st.expander("Delete file"):
        st.warning(
            "Deletion is staged first. For card artwork, use Player Cards "
            "so metadata is updated too."
        )
        confirmation = st.text_input(
            "Type the full repository path to confirm",
            key=f"{key}_delete_confirmation_{item['sha']}",
        )
        if st.button(
            "Stage deletion",
            disabled=confirmation != path,
            key=f"{key}_delete",
        ):
            _stage(work, [{"path": path, "action": "delete"}])
            _rerun(st)


def _render_upload(st, work, destination, key):
    folder = st.text_input(
        "Target folder — blank for repository root",
        key=f"{key}_upload_folder",
        placeholder="cards, logos, headshots, or another folder",
    )
    uploads = st.file_uploader(
        "Upload or replace files",
        accept_multiple_files=True,
        key=f"{key}_uploads",
        help="10 MB per file, 30 files and 30 MB per staged batch.",
    )
    st.caption(
        "Matching paths replace existing files. Use Player Cards when "
        "artwork needs a player/award metadata entry."
    )
    if uploads and st.button("Stage uploaded files", key=f"{key}_stage_upload"):
        manifest = build_upload_manifest(
            [(upload.name, upload.getvalue()) for upload in uploads],
            folder=folder,
            destination=destination,
        )
        _stage(work, manifest)
        _rerun(st)


def _render_review(st, user, config, http, token, repo, branch,
                   require_private, work, key):
    changes = list(work["staged"].values())
    if not changes:
        st.info("No staged changes.")
        return

    st.dataframe(
        [{
            "Action": (
                "DELETE" if item["action"] == "delete"
                else "REPLACE" if item["path"] in work["snapshot"]["files"]
                else "CREATE"
            ),
            "Path": item["path"],
            "Bytes": len(item.get("content", b"")),
        } for item in changes],
        hide_index=True,
        use_container_width=True,
    )

    with st.expander("Inspect staged changes"):
        for item in changes:
            path = item["path"]
            st.markdown(f"**{path}**")
            if _extension(path) in TEXT_EXTENSIONS:
                try:
                    old = (
                        _read_file(http, token, repo, work["snapshot"], path)
                        if path in work["snapshot"]["files"] else b""
                    )
                    new = item.get("content", b"")
                    if max(len(old), len(new)) <= MAX_EDITOR_BYTES:
                        diff = "\n".join(difflib.unified_diff(
                            old.decode("utf-8").splitlines(),
                            new.decode("utf-8").splitlines(),
                            fromfile=f"a/{path}",
                            tofile=f"b/{path}",
                            lineterm="",
                        ))
                        st.code(diff or "No text differences.", language="diff")
                    else:
                        st.caption("Too large for inline diff.")
                except (UnicodeDecodeError, AdminConsoleError):
                    st.caption("Text diff unavailable; inspect the file securely.")
            elif item["action"] == "write" and _extension(path) in IMAGE_EXTENSIONS:
                st.image(item["content"], width=220)

    remove_path = st.selectbox(
        "Remove one staged change",
        ["Choose a path…"] + sorted(work["staged"]),
        key=f"{key}_remove_path",
    )
    if st.button(
        "Remove selected change",
        disabled=remove_path not in work["staged"],
        key=f"{key}_remove_change",
    ):
        work["staged"].pop(remove_path)
        _rerun(st)

    st.caption(
        "Card art and metadata are related changes. If removing either from "
        "the staged batch, review the remaining change for consistency."
    )
    digest = manifest_digest(changes, repo, branch)
    code_change = any(_extension(item["path"]) in CODE_EXTENSIONS for item in changes)
    mode = st.radio(
        "Publish method",
        ["Review PR", "Direct commit"],
        index=0 if code_change else 1,
        key=f"{key}_mode_{digest[:12]}",
    )
    message = st.text_input(
        "Commit / PR title", value="Update QCL files",
        max_chars=100, key=f"{key}_message",
    )
    st.warning(
        f"Target: {repo} · base branch: {branch}. "
        + (
            "A review branch and PR will be created; merging is a separate action."
            if mode == "Review PR"
            else "A direct commit can immediately change the live Hub."
        )
    )
    confirmation = st.checkbox(
        "I reviewed the repository, paths, changes, and publish method.",
        key=f"{key}_confirm_{digest}_{mode}",
    )
    deletes = sum(item["action"] == "delete" for item in changes)
    delete_text = ""
    if deletes:
        delete_text = st.text_input(
            f"{deletes} deletion(s): type DELETE to publish",
            key=f"{key}_confirm_delete_{digest}",
        )

    if st.button(
        "Create review PR" if mode == "Review PR" else "Commit reviewed changes",
        disabled=not confirmation or bool(deletes and delete_text != "DELETE"),
        type="primary",
        key=f"{key}_publish",
    ):
        _assert_authorized(st, user, config)
        # Credentials/destination come from server configuration, not form inputs.
        result = publish_files(
            http=http, token=token, repo=repo, branch=branch,
            manifest=changes, message=message,
            require_private=require_private,
            expected_head=work["snapshot"]["head"],
            use_pr=mode == "Review PR",
        )
        st.session_state["qcl_admin_work_notice"] = result
        work["staged"] = {}
        work["snapshot"] = None
        _rerun(st)


def render_admin_console(st, user, config, http):
    st.title("🔐 QCL Admin Console")
    uid = str((user or {}).get("id") or "")
    if not is_owner_id(uid, config("QCL_ADMIN_OWNER_DISCORD_IDS")):
        st.error("Access denied. Your Discord account is not on the owner allowlist.")
        return

    pin = str(config("QCL_ADMIN_PIN") or "")
    if not re.fullmatch(r"\d{6,12}", pin):
        st.error("Configure a 6–12 digit QCL_ADMIN_PIN in Streamlit secrets.")
        return

    state = st.session_state
    authenticated = (
        state.get("qcl_admin_user_id") == uid
        and float(state.get("qcl_admin_expires_at", 0) or 0) > time_now()
    )
    if not authenticated:
        _clear_admin_work(state)
        st.caption("Owner Discord login + PIN. Unlock lasts 30 minutes.")
        if float(state.get("qcl_admin_locked_until", 0) or 0) > time_now():
            st.error("PIN temporarily locked. Try again after the lockout expires.")
            return
        with st.form("qcl_admin_pin_form", clear_on_submit=True):
            provided = st.text_input("Admin PIN", type="password", max_chars=12)
            submitted = st.form_submit_button("Unlock admin console")
        if submitted:
            success, message = record_pin_attempt(state, uid, provided, pin)
            if success:
                _rerun(st)
            state["qcl_admin_pin_message"] = message
        if state.get("qcl_admin_pin_message"):
            st.error(state["qcl_admin_pin_message"])
        return

    if st.button("Lock admin console", key="qcl_admin_lock"):
        _clear_admin_work(state)
        state.pop("qcl_admin_user_id", None)
        state.pop("qcl_admin_expires_at", None)
        _rerun(st)

    try:
        _assert_authorized(st, user, config)
        label = st.radio(
            "Repository",
            ["QCL Hub and data", "Bot files — private only"],
            horizontal=True,
            key="qcl_admin_destination_v2",
        )
        destination = "qcl" if label == "QCL Hub and data" else "bot"
        private = destination == "bot"
        if private:
            repo = str(config("QCL_ADMIN_BOT_REPO") or "").strip()
            branch = str(config("QCL_ADMIN_BOT_BRANCH") or "main").strip()
            token = str(config("QCL_ADMIN_BOT_GITHUB_TOKEN") or "").strip()
        else:
            repo = str(
                config("QCL_ADMIN_DATA_REPO") or "jburnett1291-dot/QCL"
            ).strip()
            branch = str(config("QCL_ADMIN_DATA_BRANCH") or "main").strip()
            token = str(config("QCL_ADMIN_GITHUB_TOKEN") or "").strip()

        repo = _validate_repo_name(repo)
        branch = _validate_branch(branch)
        context = hashlib.sha256(
            f"{uid}|{repo}|{branch}|{state['qcl_admin_expires_at']}".encode()
        ).hexdigest()[:20]
        key = f"qcl_admin_ui_{context}"
        work_key = f"qcl_admin_work_{context}"
        work = state.setdefault(work_key, {"snapshot": None, "staged": {}})
        st.caption(
            f"{repo} · {branch}"
            + (" · must be private" if private else "")
        )

        notice = state.get("qcl_admin_work_notice")
        if notice:
            st.success(
                f"Saved commit {notice['sha'][:10]} on {notice['branch']}."
            )
            st.link_button(
                "Open review PR" if notice.get("pr_url") else "Open saved change",
                notice.get("pr_url") or notice["url"],
            )
            if notice.get("warning"):
                st.warning(notice["warning"])
            st.caption(
                "PR changes are not live until merged. Direct commits become "
                "visible after the deployment/cache refresh."
            )
            if st.button("Dismiss result", key=f"{key}_dismiss"):
                state.pop("qcl_admin_work_notice", None)
                _rerun(st)

        if work["snapshot"] is None:
            if st.button("Connect and load repository", key=f"{key}_connect"):
                work["snapshot"] = _snapshot(
                    http, token, repo, branch, private
                )
                _rerun(st)
            st.info("Load the repository to browse files and stage changes.")
            return

        st.caption(
            f"Loaded commit: {work['snapshot']['head'][:12]} · "
            f"staged changes: {len(work['staged'])}"
        )
        discard = st.checkbox(
            "Discard staged changes when reloading",
            key=f"{key}_discard",
        )
        if st.button(
            "Reload repository",
            disabled=bool(work["staged"]) and not discard,
            key=f"{key}_reload",
        ):
            fresh = _snapshot(http, token, repo, branch, private)
            work["snapshot"] = fresh
            work["staged"] = {}
            # Clear editor/confirmation widgets associated with this snapshot.
            for widget_key in list(state.keys()):
                if widget_key.startswith(key):
                    state.pop(widget_key, None)
            _rerun(st)

        names = (
            ["Browse & edit", "Upload", "Review & publish", "Recent history"]
            if private else
            ["Player Cards", "Browse & edit", "Upload",
             "Review & publish", "Recent history"]
        )
        tabs = st.tabs(names)
        tab_index = 0
        if not private:
            with tabs[0]:
                try:
                    _render_cards(st, http, token, repo, work, key)
                except AdminConsoleError as exc:
                    st.error(str(exc))
            tab_index = 1

        with tabs[tab_index]:
            try:
                _render_browser(st, http, token, repo, work, key)
            except AdminConsoleError as exc:
                st.error(str(exc))
        with tabs[tab_index + 1]:
            try:
                _render_upload(st, work, destination, key)
            except AdminConsoleError as exc:
                st.error(str(exc))
        with tabs[tab_index + 2]:
            try:
                _render_review(
                    st, user, config, http, token, repo, branch,
                    private, work, key,
                )
            except AdminConsoleError as exc:
                st.error(str(exc))
        with tabs[tab_index + 3]:
            st.caption(
                "Read-only history. This console does not force-reset branches."
            )
            if st.button("Load latest 10 commits", key=f"{key}_history"):
                history = _api_request(
                    http, token, "GET",
                    f"/repos/{repo}/commits?sha={quote(branch, safe='')}&per_page=10",
                )
                for item in history if isinstance(history, list) else []:
                    title = str(
                        (item.get("commit") or {}).get("message") or "Commit"
                    ).splitlines()[0]
                    st.write(f"{str(item.get('sha', ''))[:10]} — {title}")
                    sha = str(item.get("sha") or "")
                    if sha:
                        st.link_button(
                            "View commit",
                            f"https://github.com/{repo}/commit/{sha}",
                            key=f"{key}_history_{sha}",
                        )

        st.divider()
        st.caption(
            "Hidden/credential paths, symlinks, and unsupported writes are "
            "intentionally restricted. GitHub tokens never enter browser code. "
            "PIN lockouts are session-scoped, not a distributed rate limiter. "
            "Bot publishing does not restart your locally running bot."
        )
    except AdminConsoleError as exc:
        st.error(str(exc))
    except Exception as exc:
        st.error(
            f"Admin operation failed ({type(exc).__name__}). "
            "No credentials were displayed. If publishing had started, "
            "check GitHub history before retrying."
        )
