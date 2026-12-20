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

    def test_records(self):
        for field in ("shop_name", "address", "shopName"):
            data = sync.json.dumps([{"nested": {field: "example"}}]).encode()
            self.assertEqual(sync.inspect(data, "data.json"), "merchant record")
        schema = b'{"properties":{"shop_name":{"type":"string"},"address":{"type":"string"}}}'
        self.assertIsNone(sync.inspect(schema, "schema.json"))
        self.assertIsNone(sync.inspect(b"export default 1", "unit.mjs"))
        self.assertTrue(sync.inspect(b"api_key=" + b"x"*12, "unit.mjs"))
        self.assertTrue(sync.inspect(b"\x00", "unit.mjs"))

    def test_chinese_fields(self):
        for hex_bytes in ("e5ba97e5908d", "e59586e5aeb6e5908de7a7b0",
                          "e997a8e5ba97e5908de7a7b0", "e59cb0e59d80", "e794b5e8af9d"):
            key = bytes.fromhex(hex_bytes).decode("utf8")
            for escaped in (False, True):
                record = {"items": [[{"detail": {key: "demo"}}]]}
                data = sync.json.dumps(record, ensure_ascii=escaped).encode()
                self.assertNotIn(b"?", data)
                self.assertIn(br"\u" if escaped else bytes.fromhex(hex_bytes), data)
                self.assertEqual(sync.inspect(data, "data.json"), "merchant record")
            schema = {"properties": {key: {"type": "string"}}}
            self.assertIsNone(sync.inspect(sync.json.dumps(schema).encode(), "schema.json"))
        self.assertIsNone(sync.inspect(b'{"items":[{"title":"sample","count":2}]}', "data.json"))
        self.assertIsNone(sync.inspect(b'{"??":"sample"}', "data.json"))

    def test_exact_images(self):
        self.assertEqual(len(sync.IMAGES), 19)
        name = "tests/a.png"
        data = b"\x89PNG"
        oid = sync.hashlib.sha1(b"blob 4\0" + data).hexdigest()
        with patch.object(sync, "IMAGES", {(name, oid)}):
            self.assertIsNone(sync.inspect(data, name))
            self.assertTrue(sync.inspect(data + b"x", name))
            self.assertTrue(sync.inspect(data, "other.png"))

    def test_wrong_id(self):
        data = dict(full_name=sync.REPO, private=True, id=1, permissions={"push": True},
                    archived=False, clone_url=sync.URL)
        with patch.object(sync, "run", return_value=sync.json.dumps(data)):
            with self.assertRaises(RuntimeError):
                sync.private()


if __name__ == "__main__":
    unittest.main()
