import unittest
from contextlib import nullcontext

from qcl_admin_console import (
    AdminConsoleError,
    build_upload_manifest,
    check_repository,
    is_owner_id,
    manifest_digest,
    pin_matches,
    publish_files,
    record_pin_attempt,
    render_admin_console,
    time_now,
)


class FakeResponse:
    def __init__(self, status, payload):
        self.status_code = status
        self.payload = payload

    def json(self):
        return self.payload


class FakeHttp:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.responses.pop(0)


class FakeStreamlit:
    def __init__(self, state=None):
        self.session_state = state or {}
        self.errors = []
        self.infos = []
        self.captions = []

    def title(self, *_args, **_kwargs):
        pass

    def error(self, message, *_args, **_kwargs):
        self.errors.append(message)

    def info(self, message, *_args, **_kwargs):
        self.infos.append(message)

    def caption(self, message, *_args, **_kwargs):
        self.captions.append(message)

    def warning(self, *_args, **_kwargs):
        pass

    def button(self, *_args, **_kwargs):
        return False

    def radio(self, _label, options, **_kwargs):
        return options[0]

    def text_input(self, _label, **kwargs):
        return kwargs.get("value", "")

    def file_uploader(self, *_args, **_kwargs):
        return []

    def form(self, *_args, **_kwargs):
        return nullcontext()

    def form_submit_button(self, *_args, **_kwargs):
        return False

    def rerun(self):
        raise AssertionError("Unexpected rerun")


class AdminConsoleTests(unittest.TestCase):
    def test_owner_allowlist_accepts_numeric_ids_only(self):
        self.assertTrue(is_owner_id("12345", "111, 12345; 999"))
        self.assertFalse(is_owner_id("other", "111, 12345; 999"))
        self.assertFalse(is_owner_id("12345", "12345x"))

    def test_pin_requires_numeric_minimum_and_constant_time_match(self):
        self.assertTrue(pin_matches("123456", "123456"))
        self.assertFalse(pin_matches("12345", "12345"))
        self.assertFalse(pin_matches("123456", "123457"))
        self.assertFalse(pin_matches("123456", "12345x"))

    def test_pin_attempts_lock_after_five_failures_and_unlock_owner(self):
        state = {}
        for _ in range(4):
            ok, _ = record_pin_attempt(state, "12345", "000000", "123456")
            self.assertFalse(ok)
        ok, message = record_pin_attempt(state, "12345", "000000", "123456")
        self.assertFalse(ok)
        self.assertIn("15 minutes", message)
        self.assertGreater(state["qcl_admin_locked_until"], 0)

        ok, _ = record_pin_attempt(state, "12345", "123456", "123456")
        self.assertFalse(ok)

        state = {}
        ok, _ = record_pin_attempt(state, "12345", "123456", "123456")
        self.assertTrue(ok)
        self.assertEqual(state["qcl_admin_user_id"], "12345")

    def test_upload_manifest_validates_path_and_blocks_credentials(self):
        manifest = build_upload_manifest(
            [("Season 2.csv", b"Player/Team,PTS\nA,10")],
            folder="stats/season-2",
            destination="qcl",
        )
        self.assertEqual(manifest[0]["path"], "stats/season-2/Season 2.csv")
        with self.assertRaises(AdminConsoleError):
            build_upload_manifest([("data.csv", b"x")], folder="../root")
        with self.assertRaises(AdminConsoleError):
            build_upload_manifest([(".env", b"GITHUB_TOKEN=hidden")])
        with self.assertRaises(AdminConsoleError):
            build_upload_manifest(
                [("notes.txt", b"private github_pat_123456789012345678901234567890")],
            )

    def test_bot_upload_rejects_public_or_redirected_repository(self):
        http = FakeHttp([
            FakeResponse(200, {
                "full_name": "owner/QCL",
                "private": False,
                "permissions": {"push": True},
            }),
        ])
        with self.assertRaisesRegex(AdminConsoleError, "different destination"):
            check_repository(http, "token", "owner/SPAM_HUB", require_private=True)
        self.assertEqual(len(http.calls), 1)

    def test_publish_creates_one_non_force_commit_for_batch(self):
        http = FakeHttp([
            FakeResponse(200, {
                "full_name": "owner/private-bot",
                "private": True,
                "permissions": {"push": True},
            }),
            FakeResponse(200, {"object": {"sha": "parent"}}),
            FakeResponse(200, {"tree": {"sha": "base-tree"}}),
            FakeResponse(201, {"sha": "blob-one"}),
            FakeResponse(201, {"sha": "blob-two"}),
            FakeResponse(201, {"sha": "new-tree"}),
            FakeResponse(201, {"sha": "new-commit", "html_url": "https://github.com/owner/private-bot/commit/new-commit"}),
            FakeResponse(200, {"object": {"sha": "new-commit"}}),
        ])
        manifest = build_upload_manifest(
            [("QCL2K.py", b"print('bot')"), ("guide.txt", b"setup")],
            destination="bot",
        )
        result = publish_files(
            http, "token", "owner/private-bot", "main", manifest,
            "Upload bot files", require_private=True,
        )
        self.assertEqual(result["sha"], "new-commit")
        self.assertEqual(len(http.calls), 8)
        ref_call = http.calls[-1]
        self.assertEqual(ref_call[0], "PATCH")
        self.assertFalse(ref_call[2]["json"]["force"])
        tree_call = next(call for call in http.calls if call[1].endswith("/git/trees"))
        self.assertEqual(len(tree_call[2]["json"]["tree"]), 2)

    def test_manifest_digest_changes_with_path_or_content(self):
        first = build_upload_manifest([("stats.csv", b"PTS\n10")])
        same = build_upload_manifest([("stats.csv", b"PTS\n10")])
        changed = build_upload_manifest([("stats.csv", b"PTS\n11")])
        self.assertEqual(manifest_digest(first, "owner/QCL", "main"),
                         manifest_digest(same, "owner/QCL", "main"))
        self.assertNotEqual(manifest_digest(first, "owner/QCL", "main"),
                            manifest_digest(changed, "owner/QCL", "main"))

    def test_admin_console_denies_non_owner_before_pin_or_upload(self):
        ui = FakeStreamlit()
        render_admin_console(
            ui, {"id": "999"}, lambda key: {"QCL_ADMIN_OWNER_DISCORD_IDS": ["123"]}.get(key),
            FakeHttp([]),
        )
        self.assertEqual(len(ui.errors), 1)
        self.assertIn("owner allowlist", ui.errors[0])

    def test_allowlisted_owner_renders_only_after_pin_session(self):
        ui = FakeStreamlit({
            "qcl_admin_user_id": "123",
            "qcl_admin_expires_at": time_now() + 600,
        })
        settings = {
            "QCL_ADMIN_OWNER_DISCORD_IDS": ["123"],
            "QCL_ADMIN_PIN": "123456",
            "QCL_ADMIN_DATA_REPO": "owner/QCL",
            "QCL_ADMIN_DATA_BRANCH": "main",
        }
        render_admin_console(ui, {"id": "123"}, settings.get, FakeHttp([]))
        self.assertEqual(ui.errors, [])
        self.assertIn("Target: owner/QCL · branch: main", ui.captions)


if __name__ == "__main__":
    unittest.main()
