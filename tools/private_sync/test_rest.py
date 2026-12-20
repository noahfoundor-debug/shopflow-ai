import os
import tempfile
import unittest
from unittest.mock import patch
import sync as s


class RestTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        s.git("init", "-b", "main")
        s.git("config", "user.name", "Test")
        s.git("config", "user.email", "test@localhost")
        s.git("remote", "add", "origin", s.URL)
        self.old = self.commit("base")
        s.git("update-ref", s.TRACK, self.old)
        s.git("branch", "--set-upstream-to=origin/main", "main")
        self.sha = self.commit("next")
        self.guard = self.mock("guard", return_value=self.old)
        self.api = self.mock("api")
        self.private = self.mock("private", return_value=s.REPO_ID)
        self.remote = self.mock("remote", return_value=self.old)
        self.network = self.mock("network")

    def mock(self, name, **kwargs):
        p = patch.object(s, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def commit(self, name):
        with open(name + ".md", "w") as f:
            f.write(name)
        s.git("add", name + ".md")
        s.git("commit", "-m", name)
        return s.git("rev-parse", "HEAD")

    def test_deleted_chinese_record(self):
        for raw in (bytes.fromhex("e5ba97e5908d"), br"\u5730\u5740"):
            with open("data.json", "wb") as stream:
                stream.write(b'{"' + raw + b'":"demo"}')
            s.git("add", "data.json")
            s.git("commit", "-m", "add sample")
            s.git("rm", "data.json")
            s.git("commit", "-m", "remove sample")
            tip = s.git("rev-parse", "HEAD")
            for route in (s.sync, s.rest_sync):
                with self.subTest(route=route.__name__, field=raw):
                    with self.assertRaisesRegex(RuntimeError, "history requires review"):
                        route(tip, False)
            self.guard.return_value = self.remote.return_value = tip
        self.api.assert_not_called()
        self.network.assert_not_called()

    def test_git_empty(self):
        self.remote.return_value = self.sha
        s.sync(self.sha, True)
        self.network.assert_not_called()

    def test_git_preview_and_push(self):
        s.sync(self.sha, False)
        self.network.assert_not_called()
        self.remote.side_effect = [self.old, self.old, self.sha]
        s.sync(self.sha, True)
        self.network.assert_called_once_with("push", "--no-follow-tags",
            "--recurse-submodules=no", "origin", self.sha + ":" + s.MAIN)
        self.assertEqual(s.git("rev-parse", s.TRACK), self.sha)

    def test_git_identity_race(self):
        self.private.side_effect = [s.REPO_ID, 1]
        with self.assertRaises(RuntimeError):
            s.sync(self.sha, True)
        self.network.assert_not_called()

    def test_git_head_race(self):
        self.remote.side_effect = [self.old, self.sha]
        with self.assertRaises(RuntimeError):
            s.sync(self.sha, True)
        self.network.assert_not_called()

    def test_git_upstream(self):
        s.git("branch", "--unset-upstream", "main")
        with self.assertRaises(RuntimeError):
            s.sync(self.sha, True)
        self.network.assert_not_called()

    def test_git_wrong_id(self):
        self.private.return_value = 1
        with self.assertRaises(RuntimeError):
            s.sync(self.sha, True)
        self.network.assert_not_called()

    def test_diverged(self):
        s.git("switch", "-c", "side", self.old)
        self.guard.return_value = self.commit("other")
        with self.assertRaises(RuntimeError):
            s.rest_sync(self.sha, True)
        self.api.assert_not_called()

    def test_sensitive_deleted(self):
        self.commit(".env")
        s.git("rm", ".env.md")
        s.git("commit", "-m", "remove")
        with self.assertRaisesRegex(RuntimeError, "history"):
            s.rest_sync(s.git("rev-parse", "HEAD"), True)
        self.api.assert_not_called()

    def test_empty(self):
        self.guard.return_value = self.sha
        s.rest_sync(self.sha, True)
        self.api.assert_not_called()
        self.assertEqual(s.git("rev-parse", s.TRACK), self.sha)

    def test_preview(self):
        s.rest_sync(self.sha, False)
        self.api.assert_not_called()
        self.assertEqual(s.git("rev-parse", s.TRACK), self.old)

    def test_mismatch(self):
        self.api.return_value = {"sha": self.old}
        with self.assertRaisesRegex(RuntimeError, "object mismatch"):
            s.rest_sync(self.sha, True)
        self.assertEqual(self.api.call_count, 1)

    def test_privacy_change(self):
        self.guard.side_effect = [self.old, self.old, RuntimeError("privacy")]
        self.api.side_effect = [{"sha": oid} for oid in s.plan(self.old+".."+self.sha)]
        with self.assertRaisesRegex(RuntimeError, "privacy"):
            s.rest_sync(self.sha, True)
        self.assertTrue(all(c.args[-1] == "POST" for c in self.api.call_args_list))

    def test_merge(self):
        s.git("switch", "-c", "side", self.old)
        side = self.commit("other")
        s.git("switch", "main")
        s.git("merge", "-m", "merge", side)
        tip = s.git("rev-parse", "HEAD")
        objects = s.plan(self.old+".."+tip)
        body = objects[tip][1]
        self.assertEqual(body["parents"], [self.sha, side])
        self.assertEqual(body["message"], "merge\n")
        self.guard.side_effect = [self.old]*3 + [tip]
        self.api.side_effect = [{"sha": oid} for oid in objects] + [
            {"ref": s.MAIN, "object": {"sha": tip}}]
        s.rest_sync(tip, True)
        self.api.assert_called_with("refs/heads/main", {"sha": tip, "force": False}, "PATCH")
        self.assertEqual(s.git("rev-parse", s.TRACK), tip)


if __name__ == "__main__":
    unittest.main()
