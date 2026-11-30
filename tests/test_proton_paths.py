"""Tests hors ligne de la traduction des chemins Proton et du pont MCP.

    python -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import unittest
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "mcp_server"))

import proton_paths  # noqa: E402
import vroid_mcp  # noqa: E402

# La traduction Proton ne concerne que Linux (Steam Deck / Wine) : sur Windows les chemins sont
# deja natifs et proton_paths ne traduit rien, ces cas n'ont donc pas de sens. La CI est ubuntu.
POSIX_ONLY = unittest.skipUnless(os.name == "posix", "traduction Proton : Linux uniquement")


@POSIX_ONLY
class ProtonPathTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.prefix = os.path.join(self.tmp.name, "pfx")
        os.makedirs(os.path.join(self.prefix, "drive_c", "users", "steamuser",
                                 "AppData", "LocalLow", "pixiv", "VRoid Studio"))
        self.paths = proton_paths.ProtonPaths(
            prefix=self.prefix, drives={"D": os.path.join(self.tmp.name, "data")}, source="test")
        proton_paths.configure(prefix=self.prefix, drives={"D": os.path.join(self.tmp.name, "data")})

    def tearDown(self):
        proton_paths.reset()
        self.tmp.cleanup()

    def test_host_to_windows_and_back(self):
        cases = [
            "/home/mcjo/models/a.vroid",
            "/tmp/with space/é.vrm",
            os.path.join(self.prefix, "drive_c", "users", "steamuser", "x.vroid"),
            os.path.join(self.tmp.name, "data", "games", "b.vroid"),
        ]
        for host in cases:
            win = self.paths.to_windows(host)
            self.assertTrue(proton_paths._WIN_ABS.match(win), (host, win))
            back = self.paths.to_host(win)
            self.assertEqual(os.path.normpath(back), os.path.normpath(host), (host, win, back))

    def test_drive_letters(self):
        self.assertEqual(self.paths.to_windows("/home/a"), "Z:\\home\\a")
        self.assertEqual(self.paths.to_windows(os.path.join(self.prefix, "drive_c", "users")),
                         "C:\\users")
        self.assertEqual(self.paths.to_windows(os.path.join(self.tmp.name, "data", "x")),
                         "D:\\x")
        self.assertEqual(self.paths.to_host("Z:\\home\\a"), "/home/a")
        self.assertEqual(self.paths.to_host("C:\\users"), os.path.join(self.prefix, "drive_c", "users"))
        self.assertEqual(self.paths.to_host("D:\\x"), os.path.join(self.tmp.name, "data", "x"))

    def test_unknown_drive_is_not_guessed(self):
        self.assertEqual(self.paths.to_host("E:\\jeu"), "E:\\jeu")
        self.assertEqual(self.paths.to_windows("E:\\jeu"), "E:\\jeu")

    def test_relative_and_empty_paths_are_untouched(self):
        for value in ("", "Face/Eyes/Head", "Clothing/Tops", None):
            self.assertEqual(self.paths.to_windows(value), value)
            self.assertEqual(self.paths.to_host(value), value)

    def test_windows_paths_are_normalized(self):
        self.assertEqual(self.paths.to_windows("Z:/home/a"), "Z:\\home\\a")
        self.assertEqual(self.paths.to_host("z:\\home\\a"), "/home/a")

    def test_disabled_paths_are_identity(self):
        disabled = proton_paths.ProtonPaths(prefix=None)
        self.assertFalse(disabled.enabled)
        self.assertEqual(disabled.to_windows("/home/a"), "/home/a")
        self.assertEqual(disabled.to_host("Z:\\home\\a"), "Z:\\home\\a")

    def test_parse_drives(self):
        self.assertEqual(proton_paths.parse_drives("D=/mnt/data,E=/mnt/games;F=/x"),
                         {"D": "/mnt/data", "E": "/mnt/games", "F": "/x"})
        self.assertEqual(proton_paths.parse_drives("C=/nope,Z=/nope,X=bad"), {})
        self.assertEqual(proton_paths.parse_drives(None), {})

    def test_json_walkers_only_touch_file_fields(self):
        request = self.paths.translate_request({
            "path": "/home/a.vroid",
            "file": "/home/b.vroidcustomitem",
            "param": "Face/Eyes/Head",
            "nested": [{"path": "/home/c.png"}],
        })
        self.assertEqual(request["path"], "Z:\\home\\a.vroid")
        self.assertEqual(request["file"], "Z:\\home\\b.vroidcustomitem")
        self.assertEqual(request["param"], "Face/Eyes/Head")
        self.assertEqual(request["nested"][0]["path"], "Z:\\home\\c.png")

        response = self.paths.translate_response({
            "path": "Z:\\home\\a.vroid",
            "currentFile": "C:\\users\\steamuser\\x.vroid",
            "message": "Z:\\home\\not-a-path-field",
        })
        self.assertEqual(response["path"], "/home/a.vroid")
        self.assertEqual(response["currentFile"],
                         os.path.join(self.prefix, "drive_c", "users", "steamuser", "x.vroid"))
        self.assertEqual(response["message"], "Z:\\home\\not-a-path-field")

    def test_describe(self):
        data = self.paths.describe()
        self.assertTrue(data["enabled"])
        self.assertEqual(data["appId"], proton_paths.DEFAULT_APP_ID)
        self.assertIn("D:", data["drives"])


class PrefixDiscoveryTests(unittest.TestCase):
    def test_libraryfolders_and_discovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "Steam")
            lib = os.path.join(tmp, "SteamLibrary")
            os.makedirs(os.path.join(root, "steamapps"))
            os.makedirs(os.path.join(lib, "steamapps", "compatdata", "1486350", "pfx", "drive_c"))
            with open(os.path.join(root, "steamapps", "libraryfolders.vdf"), "w", encoding="utf-8") as fh:
                fh.write('"libraryfolders"\n{\n  "1"\n  {\n    "path"\t\t"%s"\n  }\n}\n' % lib)

            self.assertIn(lib, [os.path.realpath(p) for p in proton_paths.library_paths(root)])
            found = proton_paths.discover_prefix("1486350", roots=[root])
            self.assertEqual(os.path.realpath(found),
                             os.path.realpath(os.path.join(lib, "steamapps", "compatdata", "1486350", "pfx")))

    def test_missing_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(proton_paths.discover_prefix("1486350", roots=[tmp]))


@POSIX_ONLY
class BridgeTranslationTests(unittest.TestCase):
    class Response:
        def __init__(self, payload):
            self.payload = json.dumps(payload).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return self.payload

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.prefix = os.path.join(self.tmp.name, "pfx")
        os.makedirs(os.path.join(self.prefix, "drive_c", "users", "steamuser"))
        proton_paths.configure(prefix=self.prefix)
        self.old_bridge = vroid_mcp.BRIDGE
        self.old_urlopen = urllib.request.urlopen

    def tearDown(self):
        vroid_mcp.BRIDGE = self.old_bridge
        urllib.request.urlopen = self.old_urlopen
        proton_paths.reset()
        self.tmp.cleanup()

    def test_request_and_response_are_translated(self):
        captured = {}

        def fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return self.Response({"ok": True, "path": "Z:\\home\\moi\\modele.vroid",
                                  "currentFile": "C:\\users\\steamuser\\modele.vroid"})

        urllib.request.urlopen = fake_urlopen
        result = vroid_mcp.call_bridge("/save", body={"path": "/home/moi/modele.vroid"})
        self.assertEqual(captured["body"]["path"], "Z:\\home\\moi\\modele.vroid")
        self.assertEqual(result["path"], "/home/moi/modele.vroid")
        self.assertEqual(result["currentFile"],
                         os.path.join(self.prefix, "drive_c", "users", "steamuser", "modele.vroid"))

    def test_disabled_translation_sends_linux_paths(self):
        proton_paths.configure(prefix=None)
        captured = {}

        def fake_urlopen(req, timeout=0):
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return self.Response({"ok": True, "path": "/home/moi/x.vroid"})

        urllib.request.urlopen = fake_urlopen
        result = vroid_mcp.call_bridge("/open", body={"path": "/home/moi/x.vroid"})
        self.assertEqual(captured["body"]["path"], "/home/moi/x.vroid")
        self.assertEqual(result["path"], "/home/moi/x.vroid")


if __name__ == "__main__":
    unittest.main()
