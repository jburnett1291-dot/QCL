"""PIN-protected, owner-allowlisted file publishing for the QCL Streamlit Hub."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import time
from urllib.parse import quote


GITHUB_API = "https://api.github.com"
MAX_FILES = 30
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_BATCH_BYTES = 30 * 1024 * 1024

_EXTENSIONS = {
    "qcl": {
        ".csv", ".docx", ".json", ".md", ".pdf", ".png", ".jpg",
        ".jpeg", ".webp", ".py", ".txt", ".toml", ".xlsx", ".yaml", ".yml",
    },
    "bot": {
        ".csv", ".docx", ".json", ".md", ".pdf", ".png", ".jpg",
        ".jpeg", ".webp", ".py", ".txt", ".toml", ".xlsx", ".yaml", ".yml",
    },
}

_BLOCKED_NAMES = {
    ".env", "credentials.json", "secrets.json", "secrets.toml",
    "id_rsa", "id_ed25519",
}
_SECRET_PATTERNS = (
    re.compile(rb"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(rb"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(rb"discord\.com/api/webhooks/\d{16,}/[A-Za-z0-9_-]{20,}"),
    re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(
        rb"(?im)^\s*(?:DISCORD_CLIENT_SECRET|QCL_SIGNING_SECRET|SESSION_SECRET|"
        rb"QCL_REGISTRATION_WEBHOOK_URL)\s*=\s*['\"]?(?!your\b|<)[^\s'\"#]{16,}"
    ),
)


class AdminConsoleError(ValueError):
    """A safe-to-display configuration or validation failure."""


def configured_owner_ids(value):
    """Return only numeric Discord IDs from a secret string or TOML list."""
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
    if not re.fullmatch(r"\d{6,12}", expected) or not supplied:
        return False
    return hmac.compare_digest(supplied, expected)


def _validate_repo_name(repo):
    name = str(repo or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", name):
        raise AdminConsoleError("Configure a valid GitHub repository as owner/name.")
    return name


def _validate_branch(branch):
    value = str(branch or "").strip()
    if (
        not value
        or value.startswith("/")
        or value.endswith("/")
        or "\\" in value
        or any(part in {"", ".", ".."} for part in value.split("/"))
        or not re.fullmatch(r"[A-Za-z0-9._/-]+", value)
    ):
        raise AdminConsoleError("Configure a valid GitHub branch name.")
    return value


def _validate_folder(folder):
    value = str(folder or "").strip()
    if not value:
        return ""
    if (
        value.startswith("/")
        or "\\" in value
        or any(part in {"", ".", ".."} for part in value.split("/"))
        or any(part.startswith(".") for part in value.split("/"))
        or not re.fullmatch(r"[A-Za-z0-9 _./-]+", value)
    ):
        raise AdminConsoleError("Use a normal repository folder path without hidden or parent folders.")
    return value.rstrip("/")


def _contains_secret(content):
    return any(pattern.search(content) for pattern in _SECRET_PATTERNS)


def build_upload_manifest(upload_items, folder="", destination="qcl"):
    """Validate uploaded (filename, bytes) pairs and make safe repo-relative paths."""
    if destination not in _EXTENSIONS:
        raise AdminConsoleError("Choose a supported upload destination.")
    items = list(upload_items or [])
    if not items:
        raise AdminConsoleError("Choose at least one file to upload.")
    if len(items) > MAX_FILES:
        raise AdminConsoleError(f"Upload no more than {MAX_FILES} files at a time.")

    safe_folder = _validate_folder(folder)
    seen_paths = set()
    total_bytes = 0
    manifest = []

    for filename, raw_content in items:
        name = str(filename or "").strip()
        if (
            not name
            or name in {".", ".."}
            or "/" in name
            or "\\" in name
            or name.startswith(".")
        ):
            raise AdminConsoleError("A filename is invalid or hidden.")
        lowered = name.casefold()
        if (
            lowered in _BLOCKED_NAMES
            or lowered.endswith(".env")
            or "credential" in lowered
            or "secret" in lowered
            or lowered.endswith((".pem", ".p12", ".pfx", ".key"))
        ):
            raise AdminConsoleError("Credential and secret files cannot be uploaded.")

        extension = "." + name.rsplit(".", 1)[-1].casefold() if "." in name else ""
        if extension not in _EXTENSIONS[destination]:
            raise AdminConsoleError(
                f"{name} has a file type that this console does not accept."
            )
        if not isinstance(raw_content, (bytes, bytearray)):
            raise AdminConsoleError(f"Could not read {name}.")
        content = bytes(raw_content)
        if not content:
            raise AdminConsoleError(f"{name} is empty.")
        if len(content) > MAX_FILE_BYTES:
            raise AdminConsoleError(f"{name} exceeds the 10 MB per-file limit.")
        total_bytes += len(content)
        if total_bytes > MAX_BATCH_BYTES:
            raise AdminConsoleError("The combined upload exceeds the 30 MB limit.")
        if _contains_secret(content):
            raise AdminConsoleError(
                f"{name} appears to contain a credential; remove it before uploading."
            )

        path = f"{safe_folder}/{name}" if safe_folder else name
        folded_path = path.casefold()
        if folded_path in seen_paths:
            raise AdminConsoleError("Two uploaded files would overwrite the same path.")
        seen_paths.add(folded_path)
        manifest.append({"path": path, "name": name, "content": content, "size": len(content)})

    return manifest


def manifest_digest(manifest, repo, branch):
    """Stable fingerprint to prevent accidental duplicate commits on reruns."""
    digest = hashlib.sha256()
    digest.update(f"{repo}:{branch}\0".encode("utf-8"))
    for item in sorted(manifest, key=lambda entry: entry["path"].casefold()):
        digest.update(item["path"].encode("utf-8"))
        digest.update(b"\0")
        digest.update(item["content"])
        digest.update(b"\0")
    return digest.hexdigest()


def _api_request(http, token, method, endpoint, payload=None):
    response = http.request(
        method,
        f"{GITHUB_API}{endpoint}",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        json=payload,
        timeout=20,
    )
    if response.status_code not in {200, 201}:
        raise AdminConsoleError(f"GitHub rejected the request (HTTP {response.status_code}).")
    try:
        return response.json()
    except (ValueError, TypeError):
        raise AdminConsoleError("GitHub returned an unreadable response.") from None


def check_repository(http, token, repo, require_private=False):
    """Verify repository identity, privacy, and write access before any commit."""
    if not str(token or "").strip():
        raise AdminConsoleError("GitHub publishing is not configured in Streamlit secrets.")
    full_name = _validate_repo_name(repo)
    data = _api_request(http, token, "GET", f"/repos/{full_name}")
    if str(data.get("full_name", "")).casefold() != full_name.casefold():
        raise AdminConsoleError("GitHub resolved that repository to a different destination.")
    if require_private and data.get("private") is not True:
        raise AdminConsoleError(
            "Bot files are blocked because the configured repository is not verified private."
        )
    permissions = data.get("permissions")
    if not isinstance(permissions, dict) or not any(
        permissions.get(key) is True for key in ("push", "maintain", "admin")
    ):
        raise AdminConsoleError("The configured GitHub account does not have repository write access.")
    return data


def publish_files(http, token, repo, branch, manifest, message, require_private=False):
    """Create one Git commit containing all staged files, without force-pushing."""
    full_name = _validate_repo_name(repo)
    branch = _validate_branch(branch)
    if not manifest:
        raise AdminConsoleError("There are no staged files to publish.")
    if not str(message or "").strip() or len(str(message)) > 100:
        raise AdminConsoleError("Enter a commit message of 1–100 characters.")

    check_repository(http, token, full_name, require_private=require_private)
    encoded_branch = quote(branch, safe="/")
    ref = _api_request(
        http, token, "GET",
        f"/repos/{full_name}/git/ref/heads/{encoded_branch}",
    )
    parent_sha = str((ref.get("object") or {}).get("sha") or "")
    if not parent_sha:
        raise AdminConsoleError("The GitHub branch has no readable commit.")
    parent = _api_request(
        http, token, "GET", f"/repos/{full_name}/git/commits/{parent_sha}"
    )
    base_tree = str((parent.get("tree") or {}).get("sha") or "")
    if not base_tree:
        raise AdminConsoleError("The GitHub branch has no readable file tree.")

    tree_entries = []
    for item in manifest:
        blob = _api_request(
            http, token, "POST", f"/repos/{full_name}/git/blobs",
            {
                "content": base64.b64encode(item["content"]).decode("ascii"),
                "encoding": "base64",
            },
        )
        blob_sha = str(blob.get("sha") or "")
        if not blob_sha:
            raise AdminConsoleError("GitHub did not create a file object.")
        tree_entries.append({
            "path": item["path"], "mode": "100644", "type": "blob", "sha": blob_sha,
        })

    tree = _api_request(
        http, token, "POST", f"/repos/{full_name}/git/trees",
        {"base_tree": base_tree, "tree": tree_entries},
    )
    tree_sha = str(tree.get("sha") or "")
    if not tree_sha:
        raise AdminConsoleError("GitHub did not create the staged file tree.")
    commit = _api_request(
        http, token, "POST", f"/repos/{full_name}/git/commits",
        {"message": str(message).strip(), "tree": tree_sha, "parents": [parent_sha]},
    )
    commit_sha = str(commit.get("sha") or "")
    if not commit_sha:
        raise AdminConsoleError("GitHub did not create the upload commit.")
    _api_request(
        http, token, "PATCH", f"/repos/{full_name}/git/refs/heads/{encoded_branch}",
        {"sha": commit_sha, "force": False},
    )
    return {
        "repo": full_name,
        "branch": branch,
        "sha": commit_sha,
        "url": str(commit.get("html_url") or ""),
    }


def record_pin_attempt(state, user_id, provided, configured):
    now = time_now()
    locked_until = float(state.get("qcl_admin_locked_until", 0) or 0)
    if locked_until > now:
        return False, "Too many incorrect PIN attempts. Try again later."

    if pin_matches(provided, configured):
        state["qcl_admin_user_id"] = str(user_id)
        state["qcl_admin_expires_at"] = now + 30 * 60
        state["qcl_admin_pin_attempts"] = 0
        state.pop("qcl_admin_pin_message", None)
        return True, ""
    else:
        attempts = int(state.get("qcl_admin_pin_attempts", 0)) + 1
        state["qcl_admin_pin_attempts"] = attempts
        if attempts >= 5:
            state["qcl_admin_locked_until"] = now + 15 * 60
            return False, "Too many incorrect PIN attempts. Try again in 15 minutes."
        else:
            return False, "That PIN was not accepted."


def time_now():
    return time.time()


def render_admin_console(st, user, config, http):
    """Render the protected uploader. All authorization is checked server-side."""
    st.title("🔐 Admin Console")
    user_id = str((user or {}).get("id") or "")
    if not is_owner_id(user_id, config("QCL_ADMIN_OWNER_DISCORD_IDS")):
        st.error("Access denied. This Discord account is not on the owner allowlist.")
        return

    pin = str(config("QCL_ADMIN_PIN") or "")
    if not re.fullmatch(r"\d{6,12}", pin):
        st.error("The admin console is disabled. Configure a 6–12 digit QCL_ADMIN_PIN in Streamlit secrets.")
        return

    state = st.session_state
    authenticated = (
        state.get("qcl_admin_user_id") == user_id
        and float(state.get("qcl_admin_expires_at", 0) or 0) > time_now()
    )
    if not authenticated:
        st.caption("Owner Discord login and PIN are both required. Access expires after 30 minutes.")
        locked_until = float(state.get("qcl_admin_locked_until", 0) or 0)
        if locked_until > time_now():
            st.error("Too many incorrect PIN attempts. Try again in 15 minutes.")
            return
        with st.form("qcl_admin_pin_form"):
            provided_pin = st.text_input("Admin PIN", type="password", max_chars=12)
            submitted = st.form_submit_button(
                "Unlock admin console",
                use_container_width=True,
            )
        if submitted:
            success, message = record_pin_attempt(
                state, user_id, provided_pin, pin
            )
            if success:
                st.rerun()
            state["qcl_admin_pin_message"] = message
        if state.get("qcl_admin_pin_message"):
            st.error(state["qcl_admin_pin_message"])
        if (
            state.get("qcl_admin_user_id") == user_id
            and float(state.get("qcl_admin_expires_at", 0) or 0) > time_now()
        ):
            st.rerun()
        return

    if st.button("Lock admin console", key="qcl_admin_lock"):
        for key in (
            "qcl_admin_user_id", "qcl_admin_expires_at", "qcl_admin_staged",
            "qcl_admin_pin_attempts", "qcl_admin_locked_until",
            "qcl_admin_uploads_qcl", "qcl_admin_uploads_bot",
        ):
            state.pop(key, None)
        for key in list(state.keys()):
            if key.startswith("qcl_admin_confirm_"):
                state.pop(key, None)
        st.rerun()

    st.warning(
        "Publishing to the QCL main branch can update the live Streamlit app. "
        "Bot files are accepted only by a repository verified as private."
    )
    qcl_token = str(config("QCL_ADMIN_GITHUB_TOKEN") or "").strip()
    bot_token = str(config("QCL_ADMIN_BOT_GITHUB_TOKEN") or "").strip()
    public_repo = str(config("QCL_ADMIN_DATA_REPO") or "jburnett1291-dot/QCL").strip()
    public_branch = str(config("QCL_ADMIN_DATA_BRANCH") or "main").strip()
    bot_repo = str(config("QCL_ADMIN_BOT_REPO") or "").strip()
    bot_branch = str(config("QCL_ADMIN_BOT_BRANCH") or "main").strip()

    destination_label = st.radio(
        "Upload destination",
        ["QCL Hub and data", "Bot files (private repo only)"],
        horizontal=True,
        key="qcl_admin_destination",
    )
    destination = "qcl" if destination_label == "QCL Hub and data" else "bot"
    repo = public_repo if destination == "qcl" else bot_repo
    branch = public_branch if destination == "qcl" else bot_branch
    token = qcl_token if destination == "qcl" else bot_token
    requires_private = destination == "bot"
    st.caption(
        f"Target: {repo or 'not configured'} · branch: {branch}"
        + (" · repository must be private" if requires_private else "")
    )
    folder = st.text_input(
        "Repository folder (leave blank for root)",
        key=f"qcl_admin_folder_{destination}",
        placeholder="Example: knowledge or stats/season-2",
    )
    uploads = st.file_uploader(
        "Choose files",
        accept_multiple_files=True,
        key=f"qcl_admin_uploads_{destination}",
        help="Allowed types include Python, text, JSON, CSV, common images, PDF, and DOCX/XLSX. Maximum 10 MB per file and 30 MB total.",
    )
    commit_message = st.text_input(
        "Commit message",
        value="QCL admin upload",
        max_chars=100,
        key="qcl_admin_commit_message",
    )

    manifest = []
    validation_error = None
    if uploads:
        try:
            manifest = build_upload_manifest(
                [(upload.name, upload.getvalue()) for upload in uploads],
                folder=folder,
                destination=destination,
            )
            st.dataframe(
                [{"Repository path": item["path"], "Size (bytes)": item["size"]}
                 for item in manifest],
                hide_index=True,
                use_container_width=True,
            )
        except AdminConsoleError as exc:
            validation_error = str(exc)
            st.error(validation_error)

    batch_id = manifest_digest(manifest, repo, branch) if manifest else ""
    already_published = bool(
        batch_id
        and state.get("qcl_admin_last_published_digest") == batch_id
    )
    if already_published:
        st.info("These exact files were already committed. Change a file or path to create another upload.")

    if destination == "bot" and not repo:
        st.info("Bot uploads are disabled until QCL_ADMIN_BOT_REPO names the private bot repository.")
    elif uploads and manifest and not validation_error:
        confirm_label = (
            "I reviewed these paths and understand they will be committed to GitHub."
        )
        confirm_key = f"qcl_admin_confirm_{batch_id[:16]}"
        confirmed = st.checkbox(confirm_label, key=confirm_key)
        if st.button(
            "Validate destination and commit files",
            disabled=not confirmed or already_published,
            key="qcl_admin_commit",
            type="primary",
            use_container_width=True,
        ):
            try:
                result = publish_files(
                    http=http,
                    token=token,
                    repo=repo,
                    branch=branch,
                    manifest=manifest,
                    message=commit_message,
                    require_private=requires_private,
                )
                state.pop("qcl_admin_staged", None)
                state["qcl_admin_last_published_digest"] = batch_id
                st.success(f"Committed {len(manifest)} file(s) to {result['repo']}:{result['branch']}.")
                if result["url"]:
                    st.link_button("Open GitHub commit", result["url"])
                else:
                    st.code(result["sha"])
            except AdminConsoleError as exc:
                st.error(str(exc))
            except Exception as exc:
                st.error(f"GitHub upload failed ({type(exc).__name__}). No credentials were displayed.")
