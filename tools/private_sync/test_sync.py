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

    def test_integration_snapshot_is_exact(self):
        reviewed = [
            ("apps/web/src/app.js", "9816b7c2a411c7623787c7b9d1dffef893e7f7d3"),
            ("apps/web/src/store.js", "456b6b3138643265a921289a5008bf77a018a4c5"),
            ("apps/web/tests/unit.test.mjs", "a00a5cda173d7c7d99393ac6b7d37c1a89c7ef41"),
            ("contracts/build.py", "23193ff89dcad7803c741f8adc993292e9f052ab"),
            ("contracts/openapi.local.json", "d99537d4f327384a8b29565997266524414e25bf"),
            ("services/api/server.py", "49dab839a34f65bf2d0365e5046628ac209ba018"),
            ("services/api/tests/manual_http_check.py", "059211bd5c67e90d4164d5e8a01600d996f556ac"),
            ("services/api/tests/test_api.py", "007393ef849d7752256aa4a2b1f3b44470f53807"),
            ("tests/qa02/test_http.py", "b99277ecc7d461ee104da4beb4ccd10c7a254d78"),
            ("ops/progress.csv", "b89be6de6e118e954d9b8ca36870ecf7e071efbe"),
        ]
        for path, oid in reviewed:
            with self.subTest(path=path):
                data = sync.run("git", "cat-file", "blob", oid)
                self.assertIsNone(sync.inspect(data, path))
                reason = "restricted path" if path.endswith(".csv") else "sensitive pattern"
                self.assertEqual(sync.inspect(data + b" ", path), reason)
                self.assertEqual(sync.inspect(data, "other/" + path), reason)

    def test_batch_review_is_exact(self):
        for pairs, count in ((sync.BATCH_IMAGES, 2), (sync.BATCH_LEDGERS, 4),
                             (sync.BATCH_TOKEN_FIXTURES, 24),
                             (sync.REVIEW_LEDGERS, 4), (sync.REVIEW_MATCHES, 86),
                             (sync.INT12_ATTRIBUTES, 1),
                             (sync.INT11_TESTS, 1), (sync.INT11_MATCHES, 33)):
            self.assertEqual(len(pairs), count)
            for path, oid in pairs:
                with self.subTest(path=path, oid=oid):
                    data = sync.run("git", "cat-file", "blob", oid)
                    self.assertIsNone(sync.inspect(data, path))
                    changed = data[:-1] + bytes([data[-1] ^ 1])
                    self.assertTrue(sync.inspect(changed, path))
                    self.assertTrue(sync.inspect(data, "other/" + path))

    def test_shop_control_reference_is_exact(self):
        ((path, oid),) = sync.SHOP_CONTROL_MATCHES
        source = "04dde8cf07544f721129d227068c60df5b7faf20"
        self.assertEqual(sync.git("ls-tree", source, "--", path), f"100644 blob {oid}\t{path}")
        data = sync.run("git", "cat-file", "blob", oid)
        self.assertEqual({m.span() for m in sync.PATTERN.finditer(data.decode())},
                         sync.SHOP_CONTROL_MATCHES[path, oid])
        self.assertIsNone(sync.inspect(data, path))
        self.assertEqual(sync.inspect(data, "other/" + path), "sensitive pattern")
        self.assertEqual(sync.inspect(b" " + data[1:], path), "sensitive pattern")

    def test_int21_review_is_exact(self):
        self.assertEqual(len(sync.INT21_IMAGES), 20)
        self.assertEqual(len(sync.INT21_MATCHES), 17)
        for path, oid in sync.INT21_IMAGES | set(sync.INT21_MATCHES):
            with self.subTest(path=path, oid=oid):
                data = sync.run("git", "cat-file", "blob", oid)
                reason = "restricted path"
                if (path, oid) in sync.INT21_MATCHES:
                    reason = "sensitive pattern"
                    self.assertEqual({m.span() for m in sync.PATTERN.finditer(data.decode())},
                                     sync.INT21_MATCHES[path, oid])
                self.assertIsNone(sync.inspect(data, path))
                self.assertEqual(sync.inspect(data, "other/" + path), reason)
                changed = bytes([data[0] ^ 1]) + data[1:]
                self.assertEqual(sync.inspect(changed, path), reason)

    def test_int12_review(self):
        ((path, oid),) = sync.INT12_ATTRIBUTES
        data = sync.run("git", "cat-file", "blob", oid)
        self.assertEqual(data, b"catalog.json -text\n")
        self.assertEqual(sync.inspect(data + b"*.json -text\n", path), "restricted path")
        self.assertEqual(len(sync.INT12_MATCHES), 5)
        for pair, spans in sync.INT12_MATCHES.items():
            data = sync.run("git", "cat-file", "blob", pair[1])
            self.assertEqual({m.span() for m in sync.PATTERN.finditer(data.decode())}, spans)

    def test_regression_matches_are_exact(self):
        self.assertEqual(len(sync.REGRESSION_MATCHES), 4)
        for (path, oid), spans in sync.REGRESSION_MATCHES.items():
            with self.subTest(path=path, oid=oid):
                data = sync.run("git", "cat-file", "blob", oid)
                self.assertEqual({m.span() for m in sync.PATTERN.finditer(data.decode())}, spans)
                self.assertEqual(sync.inspect(data + b" ", path), "sensitive pattern")
                self.assertEqual(sync.inspect(data, "other/" + path), "sensitive pattern")

    def test_exact_images(self):
        self.assertEqual(len(sync.IMAGES), 41)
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
