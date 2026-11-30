using System;
using System.Collections.Generic;
using System.IO;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using UnityEngine;
using VRoid.Studio;
using VRoidCore.AssetStorage;
using VRoidCore.Common.SpecificTypes;
using VRoidCore.Common.TransferableTypes;
using VRoidCore.Editing;
using VRoidStudio.GUI.AvatarEditor;
using Il2Gen = Il2CppSystem.Collections.Generic;

namespace VRoidMcpBridge;

/// <summary>
/// UV d'une texture : le PNG de repère que VRoid affiche dans son éditeur de texture (alpha 255 sur les
/// traits du maillage, 0 ailleurs) et les UV du maillage vivant dans l'espace texture de l'éditeur,
/// exportés en brut pour être rastérisés en masque d'îlots (tools/uv_from_vrm.py).
/// </summary>
public static class UvGuide
{
    static Context Ctx() => VRoidApi.RequireContextPublic();

    static MainModel Main()
    {
        var ed = UnityEngine.Object.FindObjectOfType<AvatarEditor>();
        return ed?._viewModel?._mainModel ?? throw new InvalidOperationException("VRoid is not ready yet");
    }

    /// <summary>Transferable du groupe qui porte une image (le premier par défaut).</summary>
    internal static string TransferableOf(Context c, string groupId, string wanted)
    {
        foreach (var kv in c.GetActiveLeafTransferables())
        {
            if (kv.Value == null || kv.Value.GroupId != groupId) continue;
            if (wanted == null) return kv.Key;
            if (kv.Key == wanted) return kv.Key;
        }
        if (wanted != null) throw new ArgumentException($"transferable {wanted} is not in group {groupId}");
        throw new InvalidOperationException($"no item in group {groupId}");
    }

    /// <summary>ImageId d'un élément Image du groupe (« Level1BodySkin_MainImage » → imageId).</summary>
    internal static string ImageIdOf(TransferableGroup g, string elementKey)
    {
        var ee = g.EditableElements;
        string first = null, match = null;
        for (int i = 0; i < ee.Count; i++)
        {
            var el = ee.GetNthValue(i);
            if (el?.Type.ToString() != "Image") continue;
            var key = ee.GetNthKey(i);
            first ??= el.ImageElement?.ImageId;
            if (elementKey != null
                && (key == elementKey || key.EndsWith("_" + elementKey, StringComparison.Ordinal)))
                match ??= el.ImageElement?.ImageId;
        }
        return elementKey == null ? first : match;
    }

    /// <summary>
    /// PNG de guide UV du TexturePath (transferable, image) + dumps UV du maillage, écrits dans outDir.
    /// transferable/imageId directs, sinon element (clé d'élément Image, MainImage par défaut).
    /// Bloquant : à appeler sur le thread principal.
    /// </summary>
    public static object Get(string groupId, string transferableId, string imageId, string element, string outDir,
        bool mergeMeshes = true)
    {
        if (string.IsNullOrEmpty(groupId)) throw new ArgumentException("missing parameter: group");
        var c = Ctx();
        var g = groupId;
        if (c.ActiveModel.TransferableGroups == null || !c.ActiveModel.TransferableGroups.ContainsKey(g))
            throw new ArgumentException($"unknown group: {groupId}");

        var group = c.ActiveModel.TransferableGroups[g];
        // Nom court du masque attendu en sortie : FaceSkin -> face, le reste -> body.
        var kind = (group.TypeId ?? "").IndexOf("Face", StringComparison.Ordinal) >= 0 ? "face" : "body";
        var tid = TransferableOf(c, g, transferableId);
        var iid = imageId ?? ImageIdOf(group, element ?? "MainImage");
        if (string.IsNullOrEmpty(iid))
            throw new InvalidOperationException(
                $"no image element {(element ?? "MainImage")} in group {groupId}; " +
                "pass image_id (see /images) or element=<key>");

        var storage = Main().assetStorage;
        if (storage == null) throw new InvalidOperationException("asset storage not found");

        // TexturePath = (transferableId, textureId) : textureId est la clé de Common.Textures qui
        // référence l'image, pas l'imageId. GetTexturePathsReferringImage donne ce mapping.
        var notes = new List<string>();
        var paths = new List<TexturePath>();
        var transferable = c.ActiveModel.Transferables?[tid];
        if (transferable != null)
        {
            try { paths = PathsOf(transferable, iid); }
            catch (Exception e) { notes.Add($"GetTexturePathsReferringImage: {e.GetType().Name}: {e.Message}"); }
        }
        if (paths.Count == 0) paths.Add(new TexturePath(tid, iid));
        else notes.Add($"texturePathsReferringImage={paths.Count}");

        var updaters = UnityEngine.Object.FindObjectsOfType<VRoid.Studio.Component.VRoidCoreModelUpdater>();
        var ids = new List<string>();
        var errors = new List<string>();
        var attempts = new List<object>();
        VRoid.Studio.Component.VRoidCoreModelUpdater answered = null;
        foreach (var tp in paths)
            for (int u = 0; u < updaters.Length; u++)
            {
                try
                {
                    var arr = updaters[u].DangerouslyGetUVGuideTextureAssetIds(tp);
                    var found = new List<string>();
                    if (arr != null)
                        for (int i = 0; i < arr.Length; i++)
                            if (!string.IsNullOrEmpty(arr[i])) found.Add(arr[i]);
                    attempts.Add(new { updater = u, path = tp.ToString(), ids = found });
                    foreach (var id in found) if (!ids.Contains(id)) ids.Add(id);
                    if (found.Count > 0 && answered == null) answered = updaters[u];
                }
                catch (Exception e)
                {
                    var msg = $"updater {u} {tp}: {e.GetType().Name}: {e.Message.Split('\n')[0]}";
                    errors.Add(msg);
                    attempts.Add(new { updater = u, path = tp.ToString(), error = msg });
                }
            }

        outDir = Path.GetFullPath(outDir ?? Path.Combine(Path.GetTempPath(), "vroid_uv_guide"));
        Directory.CreateDirectory(outDir);
        var files = new List<object>();
        var textures = new List<object>();
        foreach (var id in ids)
        {
            try
            {
                // L'asset « .texture » est le protobuf du descripteur (pas des pixels) : il porte les
                // imageIds par qualité, et ce sont ces assets-là qui contiennent le PNG.
                var descriptor = ToBytes(storage.GetAssetBytes(id));
                if (descriptor == null || descriptor.Length == 0) throw new InvalidOperationException("empty asset bytes");
                if (IsPng(descriptor))
                {
                    files.Add(Write(outDir, id, descriptor));
                    continue;
                }
                var imageIds = ImageIdsOf(descriptor);
                textures.Add(new
                {
                    textureId = id,
                    resourceName = ResourceNameOf(descriptor),
                    imageIds = imageIds.ConvertAll(i => (object)new { quality = i.quality, imageId = i.imageId }),
                });
                foreach (var img in imageIds)
                    files.Add(Write(outDir, img.imageId, ToBytes(storage.GetAssetBytes(img.imageId))));
            }
            catch (Exception e)
            {
                files.Add(new { assetId = id, ok = false, error = $"{e.GetType().Name}: {e.Message}" });
            }
        }
        // UV de l'espace texture de l'ÉDITEUR (pas de l'atlas du .vrm exporté) : outils externes
        // (tools/uv_from_vrm.py --mesh-uv) rastérisent ces triangles en masque d'îlots.
        var meshDumps = new List<object>();
        if (answered != null)
            foreach (var tp in paths)
            {
                try
                {
                    var meshes = answered.DangerouslyGetTextureReferringMesh(tp, mergeMeshes);
                    if (meshes == null) continue;
                    for (int m = 0; m < meshes.Length; m++)
                    {
                        var mesh = meshes[m];
                        if (mesh?.UV == null || mesh.Submeshes == null) continue;
                        var tris = new List<int>();
                        foreach (var sub in mesh.Submeshes)
                        {
                            if (sub?.Indices == null) continue;
                            for (int i = 0; i < sub.Indices.Length; i++) tris.Add(sub.Indices[i]);
                        }
                        if (tris.Count < 3) continue;
                        var prefix = Path.Combine(outDir, $"uv_{kind}_{m}");
                        WriteRaw(prefix + ".uv.f32", mesh.UV);
                        WriteRawInts(prefix + ".tri.u32", tris);
                        meshDumps.Add(new { kind, mesh = m, uv = prefix + ".uv.f32",
                                            triangles = prefix + ".tri.u32",
                                            vertices = mesh.UV.Length, indices = tris.Count });
                    }
                }
                catch (Exception e)
                {
                    meshDumps.Add(new { path = tp.ToString(), error = $"{e.GetType().Name}: {FirstLine(e.Message)}" });
                }
            }

        return new
        {
            ok = files.Count > 0,
            group = groupId,
            transferableId = tid,
            textureId = iid,
            updaters = updaters.Length,
            assetIds = ids,
            attempts,
            textures,
            files,
            meshUv = meshDumps,
            errors,
            notes,
        };
    }

    /// <summary>
    /// TexturePath(s) qui référencent une image. L'IEnumerable IL2CPP n'est pas foreach-able :
    /// on passe par le List concret, sinon par MoveNext natif.
    /// </summary>
    internal static List<TexturePath> PathsOf(Transferable transferable, string imageId)
    {
        var result = new List<TexturePath>();
        var src = transferable.GetTexturePathsReferringImage(imageId);
        if (src == null) return result;
        var list = src.TryCast<Il2Gen.List<TexturePath>>();
        if (list != null)
        {
            for (int i = 0; i < list.Count; i++)
                if (list[i] != null) result.Add(list[i]);
            return result;
        }
        var e = src.Cast<Il2Gen.IEnumerable<TexturePath>>().GetEnumerator()
                   .Cast<Il2CppSystem.Collections.IEnumerator>();
        while (e.MoveNext())
        {
            var tp = e.Current?.Cast<TexturePath>();
            if (tp != null) result.Add(tp);
        }
        return result;
    }

    static object Write(string dir, string assetId, byte[] bytes)
    {
        if (bytes == null || bytes.Length == 0)
            return new { assetId, ok = false, error = "empty image bytes" };
        var name = SafeName(assetId);
        if (name.EndsWith(".png", StringComparison.OrdinalIgnoreCase)) name = name.Substring(0, name.Length - 4);
        var path = Path.Combine(dir, name + ".png");
        File.WriteAllBytes(path, bytes);
        return new { assetId, ok = true, path, bytes = bytes.Length, magic = Magic(bytes) };
    }

    /// <summary>
    /// imageIds du protobuf Texture ({int quality, string imageId} en champ 10, dans l'ordre 100/70/30),
    /// plus le resourceName (champ 4) qui montre de quoi il s'agit (« …_uv.texture »).
    /// </summary>
    static List<(int quality, string imageId)> ImageIdsOf(byte[] protobuf)
    {
        var result = new List<(int, string)>();
        foreach (var (field, wire, value, str) in Fields(protobuf))
        {
            if (field != 10 || wire != 2 || str == null) continue;
            int quality = 0;
            string imageId = null;
            foreach (var (f2, w2, v2, s2) in Fields(str))
            {
                if (f2 == 1 && w2 == 0) quality = (int)v2;
                if (f2 == 2 && w2 == 2) imageId = System.Text.Encoding.UTF8.GetString(s2, 0, s2.Length);
            }
            if (!string.IsNullOrEmpty(imageId)) result.Add((quality, imageId));
        }
        return result;
    }

    static string ResourceNameOf(byte[] protobuf)
    {
        // Champ 1 = entête : il contient le resourceName (champ 4). On regarde d'abord là,
        // sinon une chaîne faite de texte imprimable qui finit par « .texture » (et non l'assetId).
        foreach (var (field, wire, value, str) in Fields(protobuf))
        {
            if (wire != 2 || str == null) continue;
            if (field == 1)
            {
                var nested = ResourceNameOf(str);
                if (nested != null) return nested;
                continue;
            }
            var text = System.Text.Encoding.UTF8.GetString(str);
            if (Printable(str) && text.EndsWith(".texture", StringComparison.Ordinal) && text.Contains("/"))
                return text;
        }
        return null;
    }

    /// <summary>resourceName du descripteur « .texture » a partir de ses octets (protobuf).</summary>
    internal static string ResourceNameOfBytes(Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppStructArray<byte> bytes)
        => ResourceNameOf(ToBytes(bytes));

    static bool Printable(byte[] b)
    {
        foreach (var c in b)
            if (c < 32 || c > 126) return false;
        return b.Length > 0;
    }

    /// <summary>Découpage protobuf minimal (varint + longueur) — suffisant pour ces descripteurs.</summary>
    static List<(int field, int wire, ulong value, byte[] bytes)> Fields(byte[] b)
    {
        var result = new List<(int, int, ulong, byte[])>();
        int i = 0;
        while (i < b.Length)
        {
            ulong key = 0;
            if (!Varint(b, ref i, out key)) break;
            int field = (int)(key >> 3), wire = (int)(key & 7);
            if (wire == 0)
            {
                if (!Varint(b, ref i, out var v)) break;
                result.Add((field, wire, v, null));
            }
            else if (wire == 2)
            {
                if (!Varint(b, ref i, out var len) || i + (int)len > b.Length) break;
                var sub = new byte[(int)len];
                Array.Copy(b, i, sub, 0, (int)len);
                i += (int)len;
                result.Add((field, wire, 0, sub));
            }
            else if (wire == 5) i += 4;
            else if (wire == 1) i += 8;
            else break;
        }
        return result;
    }

    static bool Varint(byte[] b, ref int i, out ulong value)
    {
        value = 0;
        int shift = 0;
        while (i < b.Length)
        {
            byte c = b[i++];
            value |= (ulong)(c & 0x7f) << shift;
            if ((c & 0x80) == 0) return true;
            shift += 7;
            if (shift > 63) return false;
        }
        return false;
    }

    static bool IsPng(byte[] b) => b.Length > 4 && b[0] == 0x89 && b[1] == 0x50 && b[2] == 0x4e && b[3] == 0x47;

    static string FirstLine(string message)
    {
        var cut = message == null ? -1 : message.IndexOf('\n');
        return cut < 0 ? message : message.Substring(0, cut);
    }

    static void WriteRaw(string path, Il2CppStructArray<UnityEngine.Vector2> uv)
    {
        using var w = new BinaryWriter(File.Create(path));
        for (int i = 0; i < uv.Length; i++)
        {
            w.Write(uv[i].x);
            w.Write(uv[i].y);
        }
    }

    static void WriteRawInts(string path, List<int> indices)
    {
        using var w = new BinaryWriter(File.Create(path));
        foreach (var i in indices) w.Write(i);
    }

    static byte[] ToBytes(Il2CppStructArray<byte> a)
    {
        if (a == null) return null;
        var b = new byte[a.Length];
        for (int i = 0; i < b.Length; i++) b[i] = a[i];
        return b;
    }

    static string Magic(byte[] b) =>
        b.Length > 8 && b[0] == 0x89 && b[1] == 0x50 ? "png" : $"raw:{b.Length}";

    static string SafeName(string id)
    {
        var sb = new System.Text.StringBuilder();
        foreach (var ch in id)
            sb.Append(char.IsLetterOrDigit(ch) || ch == '-' || ch == '_' || ch == '.' ? ch : '_');
        return sb.ToString().Trim('_');
    }
}