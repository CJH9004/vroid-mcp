"""Offline tests for the MCP layer, help, batch, labels and framing.

Run from the repository root:
    python -m unittest discover -s tests -v
No VRoid Studio instance and no network access are required.
"""
import os
import re
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "mcp_server"))

import help_i18n  # noqa: E402
import labeler  # noqa: E402
import preset_cache  # noqa: E402
import tool_i18n  # noqa: E402
import vroid_mcp  # noqa: E402

FRENCH_ACCENTS = re.compile(r"[àâçéèêëîïôùûüÿœ]")


class ToolMetadataTests(unittest.TestCase):
    def test_unique_tool_names(self):
        names = [t["name"] for t in vroid_mcp.TOOLS]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(len(names), 62)

    def test_all_tools_have_english_descriptions(self):
        self.assertEqual(vroid_mcp._MISSING_EN, [])
        for tool in vroid_mcp.TOOLS:
            self.assertTrue(tool.get("description"), tool["name"])
            self.assertIsNone(FRENCH_ACCENTS.search(tool["description"]), tool["name"])
            for prop in (tool.get("inputSchema", {}).get("properties") or {}).values():
                desc = prop.get("description", "") or ""
                self.assertIsNone(FRENCH_ACCENTS.search(desc), tool["name"])

    def test_hair_authoring_tools_are_exposed(self):
        names = {t["name"] for t in vroid_mcp.TOOLS}
        for name in ("vroid_get_hair_strand_points", "vroid_move_hair_strand_point",
                     "vroid_duplicate_hair_strand", "vroid_set_hair_material",
                     "vroid_list_hair_bones", "vroid_set_hair_bone"):
            self.assertIn(name, names)
        move = next(t for t in vroid_mcp.TOOLS if t["name"] == "vroid_move_hair_strand_point")
        self.assertEqual(move["inputSchema"]["required"],
                         ["transferable", "group", "strand", "index", "x", "y", "z"])
        bone = next(t for t in vroid_mcp.TOOLS if t["name"] == "vroid_set_hair_bone")
        self.assertEqual(bone["inputSchema"]["required"], ["transferable", "group"])

    def test_help_index_lists_every_tool(self):
        text = help_i18n.help_text("tools", "en", vroid_mcp.TOOLS)
        listed = [line.split("`")[1] for line in text.splitlines() if line.startswith("- `")]
        self.assertEqual(len(listed), len(vroid_mcp.TOOLS))
        self.assertEqual(set(listed), {t["name"] for t in vroid_mcp.TOOLS})


class CatalogScanTests(unittest.TestCase):
    """Le scan du catalogue ne doit jamais vider le cache sur une liste vide."""

    def test_empty_preset_list_is_skipped(self):
        import unittest.mock as mock

        def fake_bridge(path, **kwargs):
            if path == "/presets":
                return {"presets": []}
            if path == "/status":
                return {"modelOpen": False, "ready": False, "unity": "6000.0.62f1"}
            return {"items": []}

        calls = []
        with mock.patch.object(vroid_mcp, "call_bridge", side_effect=fake_bridge), \
             mock.patch.object(preset_cache, "scan", side_effect=lambda *a, **k: calls.append(a) or {"total": 0}):
            res = vroid_mcp.cache_sync()

        self.assertEqual(calls, [], "scan() ne doit pas être appelé sans presets")
        self.assertIn("skipped", res)
        self.assertEqual(res["removed"], [])

    def test_unreadable_customs_are_not_marked_removed(self):
        """Une lecture d'/custom_items en échec ne doit pas retirer les assets du cache."""
        import unittest.mock as mock

        def fake_bridge(path, **kwargs):
            if path == "/presets":
                return {"presets": [{"resource": "pixiv/x/N00/Base_000/a.transferablegroup", "id": "p1"}]}
            if path == "/status":
                return {"modelOpen": True, "ready": True, "unity": "6000.0.62f1", "startedUtc": "s1"}
            raise RuntimeError("bridge injoignable")

        cached = {"presets": {"custom:res#fichier.vroid": {
            "kind": "custom", "removed": False, "name": "Mon objet", "removedSince": None}}}
        with mock.patch.object(vroid_mcp, "call_bridge", side_effect=fake_bridge), \
             mock.patch.object(preset_cache, "load", side_effect=lambda: cached), \
             mock.patch.object(preset_cache, "_save", lambda cat: cached.update(cat)), \
             mock.patch.object(preset_cache, "now", lambda: "2026-01-01T00:00:00Z"), \
             mock.patch.object(preset_cache, "category_of", lambda k: ("", "")), \
             mock.patch.object(preset_cache, "slot_of", lambda k: ""):
            vroid_mcp.cache_sync()

        self.assertFalse(cached["presets"]["custom:res#fichier.vroid"]["removed"],
                         "l'objet personnalisé doit rester présent")

    def test_maybe_scan_ignores_closed_model(self):
        import unittest.mock as mock
        st = {"modelOpen": False, "ready": False, "startedUtc": "sess-1"}
        with mock.patch.object(vroid_mcp, "call_bridge", return_value=st):
            self.assertIsNone(vroid_mcp.maybe_scan())


class PreviewTests(unittest.TestCase):
    def test_screenshot_exposes_preview_quality_options(self):
        tool = next(t for t in vroid_mcp.TOOLS if t["name"] == "vroid_screenshot")
        props = tool["inputSchema"]["properties"]
        self.assertIn("msaa", props)
        self.assertIn("ssaa", props)
        self.assertIn("clean", props)
        self.assertIn("width", props)
        self.assertIn("height", props)

    def test_high_level_navigation_tools(self):
        names = {t["name"] for t in vroid_mcp.TOOLS}
        for name in ("vroid_sections", "vroid_categories", "vroid_enter", "vroid_set_param"):
            self.assertIn(name, names)
        tool = next(t for t in vroid_mcp.TOOLS if t["name"] == "vroid_set_param")
        self.assertEqual(tool["inputSchema"]["required"], ["section", "category", "param", "value"])

    def test_vrm_export_tools_and_help(self):
        names = {t["name"] for t in vroid_mcp.TOOLS}
        self.assertIn("vroid_export_vrm", names)
        self.assertIn("vroid_export_vrm_options", names)
        export = next(t for t in vroid_mcp.TOOLS if t["name"] == "vroid_export_vrm")
        props = export["inputSchema"]["properties"]
        self.assertEqual(export["inputSchema"]["required"], ["path"])
        self.assertEqual(props["version"]["enum"], ["1", "0"])
        for key in ("delete_transparent", "hair_smoothness", "hair", "face", "body", "outfit",
                    "material_mode", "combine_hair", "texture_mode", "atlas_resolution", "hair_bones", "leave"):
            self.assertIn(key, props)
        index = help_i18n.help_text("tools", "en", vroid_mcp.TOOLS)
        self.assertIn("### VRM export", index)
        self.assertIn("vroid_export_vrm", index)
        for lang in ("en", "fr", "ja", "zh"):
            text = help_i18n.help_text("export", lang, vroid_mcp.TOOLS)
            self.assertIn("vroid_export_vrm", text)
            self.assertGreater(len(text), 200)

    def test_colorize_supports_global_and_texture(self):
        tool = next(t for t in vroid_mcp.TOOLS if t["name"] == "vroid_colorize")
        props = tool["inputSchema"]["properties"]
        self.assertEqual(props["target"]["enum"], ["global", "texture", "both"])
        self.assertIn("mode", props)


class CSharpErrorTests(unittest.TestCase):
    def test_user_facing_csharp_errors_are_english(self):
        root = os.path.join(ROOT, "VRoidMcpBridge")
        for name in os.listdir(root):
            if not name.endswith(".cs"):
                continue
            with open(os.path.join(root, name), encoding="utf-8") as f:
                for number, line in enumerate(f, 1):
                    if ("throw new " in line or 'message = "' in line or 'error = "' in line):
                        self.assertIsNone(FRENCH_ACCENTS.search(line), f"{name}:{number}: {line.strip()}")


class HelpTests(unittest.TestCase):
    def test_all_topics_and_languages(self):
        for lang in ("en", "fr", "ja", "zh"):
            for topic in help_i18n.TOPICS:
                text = help_i18n.help_text(topic, lang, vroid_mcp.TOOLS)
                self.assertGreater(len(text), 40, (lang, topic))

    def test_aliases_and_fallback(self):
        self.assertEqual(help_i18n.normalize_lang("zh-CN"), "zh")
        self.assertEqual(help_i18n.normalize_lang("jp"), "ja")
        self.assertEqual(help_i18n.normalize_lang("unknown"), "en")
        text = help_i18n.help_text("/help", "fr", vroid_mcp.TOOLS)
        self.assertIn("lang=fr", text)

    def test_help_works_without_vroid(self):
        old = vroid_mcp.BRIDGE
        vroid_mcp.BRIDGE = "http://127.0.0.1:1"
        try:
            result = vroid_mcp.handle({
                "method": "tools/call",
                "params": {"name": "vroid_help", "arguments": {"topic": "overview", "lang": "ja"}},
            })
        finally:
            vroid_mcp.BRIDGE = old
        self.assertFalse(result["isError"])
        self.assertEqual(result["content"][0]["type"], "text")
        self.assertIn("lang=ja", result["content"][0]["text"])

    def test_initialize_instructions_and_prompt(self):
        init = vroid_mcp.handle({"method": "initialize", "params": {}})
        self.assertIn("vroid_help", init["instructions"])
        self.assertIn("prompts", init["capabilities"])
        prompts = vroid_mcp.handle({"method": "prompts/list", "params": {}})
        self.assertEqual(prompts["prompts"][0]["name"], "help")
        result = vroid_mcp.handle({
            "method": "prompts/get",
            "params": {"name": "help", "arguments": {"topic": "lifecycle", "lang": "zh-CN"}},
        })
        self.assertGreater(len(result["messages"][0]["content"]["text"]), 40)

    def test_agent_reference_resources(self):
        init = vroid_mcp.handle({"method": "initialize", "params": {}})
        self.assertIn("resources", init["capabilities"])
        self.assertIn("vroid://agent/reference", init["instructions"])

        listing = vroid_mcp.handle({"method": "resources/list", "params": {}})
        uris = {r["uri"] for r in listing["resources"]}
        for expected in (
            "vroid://agent/reference",
            "vroid://agent/face",
            "vroid://agent/body",
            "vroid://agent/outfit",
            "vroid://agent/accessories",
            "vroid://agent/look",
            "vroid://agent/physical",
            "vroid://agent/tools",
        ):
            self.assertIn(expected, uris)

        full = vroid_mcp.handle({"method": "resources/read", "params": {"uri": "vroid://agent/reference"}})
        face = vroid_mcp.handle({"method": "resources/read", "params": {"uri": "vroid://agent/face"}})
        tools = vroid_mcp.handle({"method": "resources/read", "params": {"uri": "vroid://agent/tools"}})
        self.assertGreater(len(full["contents"][0]["text"]), 10000)
        self.assertIn("## Face parameters", face["contents"][0]["text"])
        self.assertIn("Complete MCP tool reference", tools["contents"][0]["text"])


class BatchTests(unittest.TestCase):
    def test_sequential_local_operations(self):
        result = vroid_mcp.run_tool("vroid_batch", {"operations": [
            {"tool": "vroid_framing_get", "args": {"category": "Clothing/Tops"}},
            {"tool": "vroid_framing_get", "args": {"category": "Hair/Back"}},
        ]})
        summary = result["__batch__"]
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["executed"], 2)
        self.assertEqual(summary["failed"], 0)
        self.assertEqual(len(result["__images__"]), 0)

    def test_nested_batch_is_rejected(self):
        result = vroid_mcp.run_tool("vroid_batch", {"operations": [
            {"tool": "vroid_batch", "args": {"operations": []}},
        ]})
        summary = result["__batch__"]
        self.assertFalse(summary["ok"])
        self.assertEqual(summary["stopped_at"], 0)
        self.assertIn("nested", summary["results"][0]["error"])

    def test_stop_on_error(self):
        result = vroid_mcp.run_tool("vroid_batch", {"operations": [
            {"tool": "vroid_create", "args": {}},
            {"tool": "vroid_status", "args": {}},
        ]})
        summary = result["__batch__"]
        self.assertFalse(summary["ok"])
        self.assertEqual(summary["executed"], 1)
        self.assertEqual(summary["stopped_at"], 0)

    def test_continue_on_error(self):
        result = vroid_mcp.run_tool("vroid_batch", {"operations": [
            {"tool": "vroid_batch", "args": {}},
            {"tool": "vroid_framing_get", "args": {"category": "Clothing/Tops"}},
        ], "stop_on_error": False})
        summary = result["__batch__"]
        self.assertEqual(summary["executed"], 2)
        self.assertEqual(summary["failed"], 1)


class LabelTests(unittest.TestCase):
    def test_structural_label(self):
        entry = {"kind": "preset", "category": "Clothing/Tops", "number": "013"}
        data = labeler.generate(entry)
        self.assertEqual(data["label"], "Tops 013")
        self.assertEqual(data["labelSource"], "generated")
        self.assertIn("top", data["generated"]["tags"])

    def test_manual_label_is_protected(self):
        entry = {"kind": "preset", "category": "Clothing/Tops", "number": "013",
                 "label": "Manual name", "labelSource": "manual"}
        labeler.apply(entry, force=True)
        self.assertEqual(entry["label"], "Manual name")
        self.assertEqual(entry["labelSource"], "manual")

    def test_visual_label(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not installed")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "swatch.png")
            image = Image.new("RGB", (160, 160), (230, 230, 230))
            for x in range(30, 130):
                for y in range(30, 130):
                    image.putpixel((x, y), (30, 90, 190))
            image.save(path)
            entry = {"kind": "preset", "category": "Clothing/Tops", "number": "001"}
            data = labeler.generate(entry, path)
            self.assertIn("blue", data["label"])
            self.assertEqual(data["generated"]["method"], "structural+thumbnail")
            self.assertIn("blue", data["generated"]["colors"])


class FramingTests(unittest.TestCase):
    def test_defaults_and_validation(self):
        f = preset_cache.framing_for("VRoid/ClothingSet")
        self.assertEqual(f["fit"], "full-body")
        self.assertEqual(f["source"], "default")
        with self.assertRaises(ValueError):
            preset_cache.set_framing("Clothing/Tops", {"yaw": 999})

    def test_set_and_reset(self):
        old = preset_cache.FRAMING_OVERRIDES
        with tempfile.TemporaryDirectory() as d:
            preset_cache.FRAMING_OVERRIDES = os.path.join(d, "framing_overrides.json")
            try:
                result = preset_cache.set_framing("Clothing/Tops", {"yaw": 45, "distance": 3.5})
                self.assertEqual(result["effective"]["source"], "override")
                self.assertEqual(result["effective"]["yaw"], 45)
                reset = preset_cache.reset_framing("Clothing/Tops")
                self.assertEqual(reset["effective"]["source"], "default")
                self.assertEqual(reset["effective"]["yaw"], 0)
            finally:
                preset_cache.FRAMING_OVERRIDES = old


if __name__ == "__main__":
    unittest.main()


class DeepSeekHarnessRegistrationTests(unittest.TestCase):
    """installer/register_dsh.py must cover every Harness profile (web, desktop, ...)."""

    def setUp(self):
        sys.path.insert(0, os.path.join(ROOT, "installer"))
        import register_dsh
        self.reg = register_dsh
        self.home = tempfile.mkdtemp()
        os.environ["DSH_HOME"] = self.home
        for name, patch in (("web", "- id: a\n  name: x\n"), ("desktop", None)):
            d = os.path.join(self.home, "profiles", name)
            os.makedirs(d)
            with open(os.path.join(d, "package.json"), "w", encoding="utf-8") as fh:
                fh.write('{"dsh": {"profile": {"bundles": []}}}')
            if patch:
                with open(os.path.join(d, "cordis.patch.yml"), "w", encoding="utf-8") as fh:
                    fh.write(patch)
        os.makedirs(os.path.join(self.home, "profiles", "node_modules"))

    def tearDown(self):
        os.environ.pop("DSH_HOME", None)

    def read(self, profile):
        with open(self.reg.patch_path(profile), encoding="utf-8") as fh:
            return fh.read()

    def test_all_profiles_registered_and_removed(self):
        self.assertEqual(self.reg.all_profiles(), ["desktop", "web"])
        for p in self.reg.all_profiles():
            self.reg.update(p, "py.exe", "srv.py", remove=False)
        for p in ("web", "desktop"):
            self.assertEqual(self.read(p).count("id: mcp-vroid"), 1)
        self.reg.update("web", "py.exe", "srv.py", remove=False)  # idempotent
        self.assertEqual(self.read("web").count("id: mcp-vroid"), 1)
        self.reg.update("web", "py.exe", "srv.py", remove=True)
        self.assertNotIn("mcp-vroid", self.read("web"))
        self.assertIn("- id: a", self.read("web"))

    def test_env_is_written_for_proton(self):
        self.reg.update("web", "py.exe", "srv.py", remove=False,
                        env={"VROID_PROTON_PREFIX": "/home/x/pfx",
                             "VROID_PRESET_CACHE": "/home/x/cache"})
        text = self.read("web")
        self.assertIn("VROID_PROTON_PREFIX", text)
        self.assertIn("/home/x/pfx", text)
        self.assertIn("VROID_PRESET_CACHE", text)
        self.reg.update("web", "py.exe", "srv.py", remove=True)


class PromptAndSkillTests(unittest.TestCase):
    """MCP prompts and the vroid-studio skill give clients a working context."""

    def test_prompts_listed_and_rendered(self):
        names = [p["name"] for p in vroid_mcp.handle({"method": "prompts/list"})["prompts"]]
        self.assertEqual(names, ["help", "start", "character", "export_vrm"])
        start = vroid_mcp.handle({"method": "prompts/get", "params": {"name": "start", "arguments": {"goal": "x"}}})
        self.assertIn("vroid_status", start["messages"][0]["content"]["text"])
        exp = vroid_mcp.handle({"method": "prompts/get", "params": {
            "name": "export_vrm", "arguments": {"path": "D:/o.vrm", "preset": "light"}}})
        self.assertIn("material_mode=1", exp["messages"][0]["content"]["text"])
        with self.assertRaises(ValueError):
            vroid_mcp.handle({"method": "prompts/get", "params": {"name": "character", "arguments": {}}})

    def test_skill_is_valid_and_mentions_real_tools(self):
        path = os.path.join(ROOT, "agent", "skills", "vroid-studio", "SKILL.md")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertTrue(text.startswith("---\n"))
        front = text.split("---\n", 2)[1]
        meta = dict(line.split(":", 1) for line in front.strip().splitlines())
        self.assertEqual(meta["name"].strip(), "vroid-studio")
        self.assertRegex(meta["name"].strip(), r"^[a-z0-9]+(-[a-z0-9]+)*$")
        self.assertLessEqual(len(meta["description"].strip()), 1024)
        known = {t["name"] for t in vroid_mcp.TOOLS}
        used = set(re.findall(r"\bvroid_[a-z_]+[a-z]", text))
        self.assertEqual(sorted(used - known), [])


class AgentReferenceHeadingTests(unittest.TestCase):
    def test_numbered_headings_still_match_resources(self):
        blocks = vroid_mcp._agent_heading_blocks("# T\n\n## 2. Start and lifecycle\nbody\n## Face parameters\nx\n")
        self.assertIn("Start and lifecycle", blocks)
        self.assertIn("Face parameters", blocks)

    def test_every_resource_section_exists_in_installed_reference(self):
        for slug, _, _, headings in vroid_mcp.AGENT_RESOURCE_GROUPS:
            text = vroid_mcp.read_agent_resource("vroid://agent/" + slug)["contents"][0]["text"]
            self.assertNotIn("not present in the installed reference", text, slug)
