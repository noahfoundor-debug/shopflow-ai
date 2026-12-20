import unittest
from unittest.mock import patch
import sync


class Tests(unittest.TestCase):
    def test_content(self):
        for data in (b"api_key=" + b"x" * 12, b"abc\0", b"\xff"):
            self.assertTrue(sync.inspect(data, "src/a.py"))
        self.assertFalse(sync.inspect(b"ok", "README.md"))

    def test_files(self):
        for path in (".env", "ops/usage.csv", "x.bin", "x.pt", "shop.png", "customer.json"):
            self.assertTrue(sync.inspect(b"", path))

    def test_main(self):
        with patch.object(sync, "git", return_value="a"*40):
            with self.assertRaises(RuntimeError):
                sync.accepted("b"*40)

    def test_public(self):
        with patch.object(sync, "run", return_value='{"full_name":"noahfoundor-debug/shopflow-ai","private":false}'):
            with self.assertRaises(RuntimeError):
                sync.private()

    def test_preview(self):
        with patch.object(sync, "private", return_value=1), patch.object(sync, "target", return_value="origin"), patch.object(sync, "network", return_value="") as net, patch.object(sync, "audit") as audit, patch.object(sync, "git", side_effect=["a"*40, "false", "", ""]):
            sync.sync("a"*40, False)
            audit.assert_called_once_with("a"*40)
            net.assert_called_once_with("ls-remote", "--heads", "origin")


if __name__ == "__main__":
    unittest.main()
