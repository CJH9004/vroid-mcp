using System;
using System.Collections.Generic;
using UnityEngine;
using VRoid.Studio;
using VRoidStudio.GUI.AvatarEditor;
using VRoidCore.Editing;
using Il2Gen = Il2CppSystem.Collections.Generic;

namespace VRoidMcpBridge;

/// <summary>
/// Diagnostic du maillage vivant : quels renderers dessinent la peau, avec quel materiau et quelle
/// texture. Sert a comprendre ce que <c>DangerouslyGetTextureReferringMesh</c> renvoie et pourquoi il
/// ne couvre pas tous les ilots UV de la texture de peau.
/// </summary>
public static class MeshScan
{
    static Context Ctx() => VRoidApi.RequireContextPublic();

    static MainModel Main()
    {
        var ed = UnityEngine.Object.FindObjectOfType<AvatarEditor>();
        return ed?._viewModel?._mainModel ?? throw new InvalidOperationException("VRoid is not ready yet");
    }

    static string Tex(Texture t)
    {
        if (t == null) return null;
        var size = t is Texture2D t2 ? $"{t2.width}x{t2.height}" : "";
        return $"{t.GetType().Name}:{t.name}#{t.GetInstanceID()} {size}";
    }

    static object MaterialInfo(Material m)
    {
        if (m == null) return null;
        var props = new List<object>();
        try
        {
            var names = m.GetTexturePropertyNames();
            for (int i = 0; i < names.Length; i++)
            {
                Texture t = null;
                try { t = m.GetTexture(names[i]); } catch { }
                if (t != null) props.Add(new { prop = names[i], texture = Tex(t) });
            }
        }
        catch (Exception e) { props.Add(new { error = $"{e.GetType().Name}: {e.Message}" }); }
        object st = null;
        try
        {
            var v = m.GetVector("_MainTex_ST");
            // Les Vector2/Vector4 d'il2cpp exposent des proprietes (normalized, magnitude...) qui bouclent
            // a l'infini : on ne renvoie que des flottants, sinon la serialisation depasse la profondeur 64.
            var scale = m.GetTextureScale("_MainTex");
            var offset = m.GetTextureOffset("_MainTex");
            st = new { mainTexST = new { x = v.x, y = v.y, z = v.z, w = v.w },
                       texScale = new { x = scale.x, y = scale.y },
                       texOffset = new { x = offset.x, y = offset.y } };
        }
        catch (Exception e) { st = new { error = $"{e.GetType().Name}: {e.Message}" }; }
        return new { m.name, shader = m.shader != null ? m.shader.name : null, textures = props, mainTexST = st };
    }

    /// <summary>Texture concrete (cache d'acces) d'une image d'un transferable.</summary>
    static Texture ConcreteTexture(Context c, VRoid.Studio.Component.VRoidCoreModelUpdater updater, string transferableId, string imageId)
    {
        var transferables = c.ActiveModel.Transferables;
        if (transferables == null || transferableId == null || !transferables.ContainsKey(transferableId)) return null;
        var common = transferables[transferableId]?.Collection?.Common;
        if (common?.Images == null) return null;
        if (!common.Images.ContainsKey(imageId)) return null;
        return updater.DangerouslyGetConcreteTextureFromAccessedCache(transferableId, common.Images[imageId]);
    }

    static string Path(Transform t)
    {
        var parts = new List<string>();
        for (var cur = t; cur != null; cur = cur.parent) parts.Insert(0, cur.name);
        return string.Join("/", parts);
    }

    /// <summary>Etat des lieux : renderers, sous-maillages, materiaux/textures, et ce que renvoient les API mesh.</summary>
    public static object Scan(string groupId, string transferableId, string imageId, string element)
    {
        var c = Ctx();
        if (string.IsNullOrEmpty(groupId)) throw new ArgumentException("missing parameter: group");
        if (c.ActiveModel.TransferableGroups == null || !c.ActiveModel.TransferableGroups.ContainsKey(groupId))
            throw new ArgumentException($"unknown group: {groupId}");

        var group = c.ActiveModel.TransferableGroups[groupId];
        var tid = transferableId ?? UvGuide.TransferableOf(c, groupId, null);
        var iid = imageId ?? UvGuide.ImageIdOf(group, element ?? "MainImage");
        var updaters = UnityEngine.Object.FindObjectsOfType<VRoid.Studio.Component.VRoidCoreModelUpdater>();

        // Texture(s) concrete(s) de l'image : ce sont les instances que les materiaux referencent.
        var concrete = new List<object>();
        foreach (var u in updaters)
        {
            try
            {
                var t = ConcreteTexture(c, u, tid, iid);
                concrete.Add(new { updater = u.GetInstanceID(), texture = Tex(t) });
            }
            catch (Exception e) { concrete.Add(new { updater = u.GetInstanceID(), error = $"{e.GetType().Name}: {e.Message}" }); }
        }

        // Tous les renderers charges (actifs ou non) : c'est la liste que le rendu utilise.
        var renderers = new List<object>();
        foreach (var r in UnityEngine.Resources.FindObjectsOfTypeAll<SkinnedMeshRenderer>())
        {
            if (r == null) continue;
            var mesh = r.sharedMesh;
            var subs = new List<object>();
            var mats = r.sharedMaterials;
            int subCount = mesh != null ? mesh.subMeshCount : 0;
            for (int s = 0; s < subCount; s++)
            {
                var uvs1 = mesh.uv.Length;
                var uv2 = mesh.uv2 != null ? mesh.uv2.Length : 0;
                var uv3 = mesh.uv3 != null ? mesh.uv3.Length : 0;
                object uv = null;
                try
                {
                    var uvs = mesh.uv;
                    var idx = mesh.GetIndices(s);
                    if (uvs != null && uvs.Length > 0 && idx.Length > 0)
                    {
                        float u0 = float.MaxValue, u1 = float.MinValue, v0 = float.MaxValue, v1 = float.MinValue;
                        for (int i = 0; i < idx.Length; i++)
                        {
                            var uv1 = uvs[idx[i]];
                            if (uv1.x < u0) u0 = uv1.x;
                            if (uv1.x > u1) u1 = uv1.x;
                            if (uv1.y < v0) v0 = uv1.y;
                            if (uv1.y > v1) v1 = uv1.y;
                        }
                        uv = new { tris = idx.Length / 3, uMin = u0, uMax = u1, vMin = v0, vMax = v1 };
                    }
                }
                catch (Exception e) { uv = new { error = $"{e.GetType().Name}: {e.Message}" }; }
                subs.Add(new
                {
                    submesh = s,
                    material = s < mats.Length ? MaterialInfo(mats[s]) : null,
                    uvRange = uv, uvLengths = new { uv0 = uvs1, uv1 = uv2, uv2ch = uv3 },
                });
            }
            renderers.Add(new
            {
                renderer = r.GetInstanceID(),
                path = Path(r.transform),
                active = r.gameObject.activeInHierarchy,
                enabled = r.enabled,
                meshName = mesh != null ? mesh.name : null,
                meshInstance = mesh != null ? mesh.GetInstanceID() : 0,
                vertices = mesh != null ? mesh.vertexCount : 0,
                submeshCount = subCount,
                bone = r.rootBone != null ? r.rootBone.name : null,
                submeshes = subs,
            });
        }

        // Ce que renvoient les API "mesh referencant la texture", merge vrai et faux.
        var referring = new List<object>();
        var storage = Main().assetStorage;
        foreach (var u in updaters)
        {
            foreach (var merge in new[] { true, false })
            {
                try
                {
                    var tp = new VRoidCore.Common.SpecificTypes.TexturePath(tid, iid);
                    var meshes = u.DangerouslyGetTextureReferringMesh(tp, merge);
                    var list = new List<object>();
                    if (meshes != null)
                        for (int m = 0; m < meshes.Length; m++)
                        {
                            var mesh = meshes[m];
                            var subKeys = new List<object>();
                            if (mesh?.Submeshes != null)
                                foreach (var sub in mesh.Submeshes)
                                    subKeys.Add(new { key = sub?.SubmeshKey, topology = sub?.MeshTopology.ToString(),
                                                      indices = sub?.Indices?.Length ?? 0 });
                            list.Add(new { index = m, vertices = mesh?.UV?.Length ?? 0, submeshes = subKeys });
                        }
                    var guids = u.DangerouslyGetUVGuideTextureAssetIds(tp);
                    var ids = new List<string>();
                    if (guids != null) foreach (var id in guids) if (!string.IsNullOrEmpty(id)) ids.Add(id);
                    referring.Add(new { updater = u.GetInstanceID(), merge, meshes = list, guideAssetIds = ids });
                }
                catch (Exception e)
                {
                    referring.Add(new { updater = u.GetInstanceID(), merge,
                                        error = $"{e.GetType().Name}: {(e.Message ?? "").Split('\n')[0]}" });
                }
            }
        }

        return new { group = groupId, transferableId = tid, imageId = iid, updaters = updaters.Length,
                     concreteTextures = concrete, rendererCount = renderers.Count, renderers, referring,
                     storageTextures = storage == null ? null : "present" };
    }
}