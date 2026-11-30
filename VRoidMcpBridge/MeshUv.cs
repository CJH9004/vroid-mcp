using System;
using System.Collections.Generic;
using System.IO;
using UnityEngine;
using VRoid.Studio;
using VRoidStudio.GUI.AvatarEditor;
using VRoidCore.Editing;
using Il2Gen = Il2CppSystem.Collections.Generic;

namespace VRoidMcpBridge;

/// <summary>
/// UV du maillage VIVANT tel que le rendu l'utilise : on enumere les renderers de la scene et on
/// garde les sous-maillages dont le materiau porte la texture de peau (prefixe de ressource deduit du
/// descripteur « …_uv.texture », ex. N00_000_00_Body_00). <c>DangerouslyGetTextureReferringMesh</c>
/// ne renvoie qu'une partie de ces sous-maillages.
/// </summary>
public static class MeshUv
{
    static Context Ctx() => VRoidApi.RequireContextPublic();

    static MainModel Main()
    {
        var ed = UnityEngine.Object.FindObjectOfType<AvatarEditor>();
        return ed?._viewModel?._mainModel ?? throw new InvalidOperationException("VRoid is not ready yet");
    }

    static string PathOf(Transform t)
    {
        var parts = new List<string>();
        for (var cur = t; cur != null; cur = cur.parent) parts.Insert(0, cur.name);
        return string.Join("/", parts);
    }

    /// <summary>
    /// Prefixe de materiau de la peau : le descripteur de texture de guide s'appelle
    /// « N00/N00_000_00_Body/N00_000_00_Body_00_uv.texture » ; les materiaux qui l'utilisent sont
    /// « N00_000_00_Body_00_SKIN ». On garde le nom du fichier sans « _uv.texture ».
    /// </summary>
    static string MaterialPrefix(List<string> resourceNames)
    {
        foreach (var name in resourceNames)
        {
            var file = name.Substring(name.LastIndexOf('/') + 1);
            const string suffix = "_uv.texture";
            if (file.EndsWith(suffix, StringComparison.Ordinal))
                return file.Substring(0, file.Length - suffix.Length);
        }
        return null;
    }

    static string Clean(string name) => name == null ? "" : name.Replace("\u0000", "");

    /// <summary>
    /// Ecrit les UV (UV0) et les indices de chaque sous-maillage dont le materiau utilise la texture
    /// de peau, dans outDir : uv_&lt;kind&gt;_&lt;n&gt;.uv.f32 + .tri.u32 (rastérises par
    /// tools/uv_from_vrm.py --mesh-uv). Renvoie aussi l'inventaire complet des renderers pour diagnostic.
    /// </summary>
    public static object Dump(string groupId, string transferableId, string imageId, string element, string outDir,
                              string material = null)
    {
        // "*" = tous les sous-maillages : sert a chercher quelles parties du maillage portent les ilots
        // UV que le filtre par texture de peau laisse hors du masque.
        var allMaterials = material == "*";
        if (string.IsNullOrEmpty(groupId)) throw new ArgumentException("missing parameter: group");
        var c = Ctx();
        if (c.ActiveModel.TransferableGroups == null || !c.ActiveModel.TransferableGroups.ContainsKey(groupId))
            throw new ArgumentException($"unknown group: {groupId}");

        var group = c.ActiveModel.TransferableGroups[groupId];
        var kind = (group.TypeId ?? "").IndexOf("Face", StringComparison.Ordinal) >= 0 ? "face" : "body";
        var tid = transferableId ?? UvGuide.TransferableOf(c, groupId, null);
        var iid = imageId ?? UvGuide.ImageIdOf(group, element ?? "MainImage");
        if (string.IsNullOrEmpty(iid))
            throw new InvalidOperationException(
                $"no image element {(element ?? "MainImage")} in group {groupId}; pass image_id (see /images)");

        // Prefixe de materiau : resourceNames des textures de guide du TexturePath de cette image.
        var storage = Main().assetStorage;
        var notes = new List<string>();
        var resourceNames = new List<string>();
        var transferable = c.ActiveModel.Transferables?[tid];
        var paths = new List<VRoidCore.Common.SpecificTypes.TexturePath>();
        if (transferable != null)
        {
            try { paths = UvGuide.PathsOf(transferable, iid); }
            catch (Exception e) { notes.Add($"GetTexturePathsReferringImage: {e.GetType().Name}: {e.Message}"); }
        }
        if (paths.Count == 0) paths.Add(new VRoidCore.Common.SpecificTypes.TexturePath(tid, iid));
        if (storage != null)
            foreach (var tp in paths)
                foreach (var id in GuideAssetIds(tp))
                    try
                    {
                        var name = UvGuide.ResourceNameOfBytes(storage.GetAssetBytes(id));
                        if (name != null) resourceNames.Add(name);
                    }
                    catch (Exception e) { notes.Add($"descriptor {id}: {e.GetType().Name}: {FirstLine(e.Message)}"); }

        var prefix = MaterialPrefix(resourceNames);
        notes.Add(prefix == null
            ? "no *_uv.texture resource name found: falling back to TEXCOORD renderers with a *_SKIN material"
            : $"material prefix = {prefix}");

        outDir = Path.GetFullPath(outDir ?? Path.Combine(Path.GetTempPath(), "vroid_mesh_uv"));
        Directory.CreateDirectory(outDir);
        var stem = allMaterials ? kind + "_all" : kind;
        foreach (var old in Directory.GetFiles(outDir, $"uv_{stem}_*.uv.f32")) File.Delete(old);
        foreach (var old in Directory.GetFiles(outDir, $"uv_{stem}_*.tri.u32")) File.Delete(old);

        var dumps = new List<object>();
        var inventory = new List<object>();
        int index = 0;
        var renderers = new List<Renderer>();
        renderers.AddRange(UnityEngine.Resources.FindObjectsOfTypeAll<SkinnedMeshRenderer>());
        renderers.AddRange(UnityEngine.Resources.FindObjectsOfTypeAll<MeshRenderer>());
        foreach (var renderer in renderers)
        {
            if (renderer == null) continue;
            var mesh = renderer is SkinnedMeshRenderer smr ? smr.sharedMesh
                : renderer.GetComponent<MeshFilter>()?.sharedMesh;
            if (mesh == null) continue;
            var materials = renderer.sharedMaterials;
            var uv = mesh.uv;
            int subCount = mesh.subMeshCount;
            var subs = new List<object>();
            for (int s = 0; s < subCount; s++)
            {
                var mat = s < materials.Length ? materials[s] : null;
                var matName = Clean(mat != null ? mat.name : null);
                var matches = allMaterials
                    ? true
                    : !string.IsNullOrEmpty(material)
                        ? matName.IndexOf(material, StringComparison.OrdinalIgnoreCase) >= 0
                        : prefix != null
                            ? matName.StartsWith(prefix, StringComparison.Ordinal)
                            : matName.EndsWith("_SKIN", StringComparison.Ordinal)
                              && matName.IndexOf(kind == "face" ? "Face_00_SKIN" : "Body_00_SKIN", StringComparison.Ordinal) >= 0;
                subs.Add(new { submesh = s, material = matName, matches });
                if (!matches || uv == null || uv.Length == 0) continue;
                var indices = mesh.GetIndices(s);
                if (indices == null || indices.Length < 3) continue;
                var path = System.IO.Path.Combine(outDir, $"uv_{stem}_{index}");
                WriteObj(path + ".uv.f32", uv);
                WriteInts(path + ".tri.u32", indices);
                dumps.Add(new { kind, file = index, renderer = PathOf(renderer.transform), material = matName,
                                vertices = uv.Length, indices = indices.Length,
                                uvFile = path + ".uv.f32", triFile = path + ".tri.u32" });
                index++;
            }
            inventory.Add(new { renderer = PathOf(renderer.transform), mesh = mesh.name,
                                vertices = uv != null ? uv.Length : 0, submeshes = subs });
        }

        return new { ok = dumps.Count > 0, group = groupId, kind, transferableId = tid, imageId = iid,
                     resourceNames, materialPrefix = prefix, dumps, notes, inventory };
    }

    /// <summary>
    /// Diagnostic : (des)active les renderers dont le chemin contient `path`. Sert a identifier quel
    /// mesh dessine une zone de peau ; changement d'affichage seulement, hors historique d'edition.
    /// </summary>
    public static object RendererToggle(string path, bool? enabled)
    {
        var list = new List<object>();
        var renderers = new List<Renderer>();
        renderers.AddRange(UnityEngine.Object.FindObjectsOfType<SkinnedMeshRenderer>());
        renderers.AddRange(UnityEngine.Object.FindObjectsOfType<MeshRenderer>());
        foreach (var r in renderers)
        {
            if (r == null) continue;
            var p = PathOf(r.transform);
            if (path != null && p.IndexOf(path, StringComparison.OrdinalIgnoreCase) < 0) continue;
            if (enabled.HasValue) r.enabled = enabled.Value;
            var mesh = r is SkinnedMeshRenderer smr ? smr.sharedMesh : r.GetComponent<MeshFilter>()?.sharedMesh;
            list.Add(new { path = p, enabled = r.enabled, vertices = mesh != null ? mesh.vertexCount : 0 });
        }
        return new { count = list.Count, renderers = list };
    }

    static List<string> GuideAssetIds(VRoidCore.Common.SpecificTypes.TexturePath tp)
    {
        var ids = new List<string>();
        foreach (var u in UnityEngine.Object.FindObjectsOfType<VRoid.Studio.Component.VRoidCoreModelUpdater>())
            try
            {
                var arr = u.DangerouslyGetUVGuideTextureAssetIds(tp);
                if (arr != null)
                    for (int i = 0; i < arr.Length; i++)
                        if (!string.IsNullOrEmpty(arr[i]) && !ids.Contains(arr[i])) ids.Add(arr[i]);
            }
            catch { }
        return ids;
    }

    static string FirstLine(string message)
    {
        var cut = message == null ? -1 : message.IndexOf('\n');
        return cut < 0 ? message : message.Substring(0, cut);
    }

    static void WriteObj(string path, Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppStructArray<Vector2> uv)
    {
        using var w = new BinaryWriter(File.Create(path));
        for (int i = 0; i < uv.Length; i++) { w.Write(uv[i].x); w.Write(uv[i].y); }
    }

    static void WriteInts(string path, Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppStructArray<int> indices)
    {
        using var w = new BinaryWriter(File.Create(path));
        for (int i = 0; i < indices.Length; i++) w.Write(indices[i]);
    }
}