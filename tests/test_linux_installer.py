"""Tests hors ligne de l'installeur Linux/Proton (sans Steam, sans réseau)."""
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "installer"))

import install_linux as il  # noqa: E402

VDF = '''"UserLocalConfigStore"
{
	"Software"
	{
		"Valve"
		{
			"Steam"
			{
				"apps"
				{
					"1486350"
					{
						"LastPlayed"		"123"
					}
				}
			}
		}
	}
}
'''


class LaunchOptionsTests(unittest.TestCase):
    def test_add_when_missing(self):
        updated = il.update_launch_options(VDF)
        self.assertIn('"LaunchOptions"', updated)
        self.assertIn('WINEDLLOVERRIDES=\\"winhttp=n,b\\" %command%', updated)

    def test_add_is_idempotent(self):
        once = il.update_launch_options(VDF)
        twice = il.update_launch_options(once)
        self.assertEqual(once, twice)

    def test_existing_value_is_prefixed_not_replaced(self):
        text = VDF.replace('"LastPlayed"\t\t"123"', '"LaunchOptions"\t\t"-foo %command% -bar"')
        updated = il.update_launch_options(text)
        value = updated.split('"LaunchOptions"', 1)[1].split("\n", 1)[0]
        self.assertIn("WINEDLLOVERRIDES", value)
        self.assertIn("-foo", value)
        self.assertIn("-bar", value)

    def test_remove_restores_empty(self):
        updated = il.update_launch_options(VDF)
        removed = il.remove_launch_options(updated)
        self.assertIn('"LaunchOptions"\t\t""', removed)

    def test_existing_winedlloverrides_is_merged(self):
        text = VDF.replace('"LastPlayed"\t\t"123"',
                           '"LaunchOptions"\t\t"WINEDLLOVERRIDES=\\"dinput8=n,b\\" %command%"')
        updated = il.update_launch_options(text)
        self.assertIn("dinput8=n,b,winhttp=n,b", updated.replace('\\"', '"'))
        self.assertEqual(updated.count("WINEDLLOVERRIDES"), 1)

    def test_remove_keeps_other_overrides(self):
        text = VDF.replace('"LastPlayed"\t\t"123"',
                           '"LaunchOptions"\t\t"WINEDLLOVERRIDES=\\"dinput8=n,b,winhttp=n,b\\" %command%"')
        removed = il.remove_launch_options(text)
        self.assertIn("dinput8=n,b", removed.replace('\\"', '"'))
        self.assertNotIn("winhttp", removed)

    def test_missing_app_returns_none(self):
        self.assertIsNone(il.update_launch_options(VDF.replace('"1486350"', '"999"')))
        self.assertIsNone(il.update_launch_options("not a vdf"))

    def test_braces_inside_strings_do_not_break_blocks(self):
        text = VDF.replace('"LastPlayed"\t\t"123"', '"Note"\t\t"a { b } c"')
        updated = il.update_launch_options(text)
        self.assertIn('"LaunchOptions"', updated)


class GameDiscoveryTests(unittest.TestCase):
    def test_find_game(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp)
            game = lib / "steamapps" / "common" / "VRoid Studio"
            game.mkdir(parents=True)
            (game / "VRoidStudio.exe").write_bytes(b"x")
            self.assertEqual(il.find_game(None, [lib]), game.resolve())
            self.assertEqual(il.find_game(str(game), []), game.resolve())

    def test_find_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            pfx = Path(tmp) / "steamapps" / "compatdata" / "1486350" / "pfx"
            (pfx / "drive_c").mkdir(parents=True)
            self.assertEqual(il.find_prefix(str(pfx), []), pfx.resolve())
            # Le dossier compatdata (sans /pfx) est accepté.
            self.assertEqual(il.find_prefix(str(pfx.parent), []), pfx.resolve())
            self.assertIsNone(il.find_prefix("off", []))

    def test_find_prefix_rejects_bad(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(il.InstallError):
                il.find_prefix(tmp, [])


class BepInExTests(unittest.TestCase):
    def test_state_and_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp)
            self.assertEqual(il.bepinex_state(game), "none")
            core = game / "BepInEx" / "core"
            core.mkdir(parents=True)
            (core / "BepInEx.Unity.IL2CPP.dll").write_bytes(b"x")
            (core / "BepInEx.Core.dll").write_bytes(b"x")
            self.assertEqual(il.bepinex_state(game), "ok")
            backup = il.backup_bepinex(game)
            self.assertIsNotNone(backup)
            self.assertTrue((backup / "BepInEx" / "core" / "BepInEx.Core.dll").is_file())
            self.assertEqual(il.bepinex_state(game), "none")

    def test_safe_extract_rejects_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "bad.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("../evil.txt", "x")
            with self.assertRaises(il.InstallError):
                il._safe_extract(archive, Path(tmp) / "out")

    def test_safe_extract_accepts_normal(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "ok.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("BepInEx/core/x.dll", "x")
                zf.writestr("winhttp.dll", "x")
            out = Path(tmp) / "out"
            il._safe_extract(archive, out)
            self.assertTrue((out / "BepInEx" / "core" / "x.dll").is_file())


@unittest.skipUnless(os.name == "posix", "installeur Linux : chemins POSIX")
class RegistrationEnvTests(unittest.TestCase):
    def test_env_args(self):
        args = il._env_args(Path("/prefix"), Path("/mcp"))
        self.assertIn("--env=VROID_PROTON_PREFIX=/prefix", args)
        self.assertIn("--env=VROID_PRESET_CACHE=/mcp/preset_cache", args)


if __name__ == "__main__":
    unittest.main()
