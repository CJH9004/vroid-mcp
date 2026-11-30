using System;
using System.Collections.Generic;
using VRoidCore.Common.SpecificTypes;
using VRoidCore.Common.TransferableTypes;
using VRoidCore.Common.TransferableTypes.Path;
using VRoidCore.Editing;
using VRoidCore.Editing.History.Command;
using VRoidCore.Editing.History.Command.AdvancedEdit;
using Il2Gen = Il2CppSystem.Collections.Generic;

namespace VRoidMcpBridge;

/// <summary>
/// Peau (BodySkin / FaceSkin) : sa texture est une image embarquée, recalculée à l'affichage depuis
/// trois couleurs et un drapeau, donc absente de /layers. Ces deux méthodes passent par la commande
/// « édition avancée » de VRoid (la même que son bouton Éditer) pour en faire des calques : ensuite
/// Textures.Layers/Export/Import/Recolor marchent sans changement. Annulable (Ctrl+Z / /undo).
/// </summary>
public static class SkinEdit
{
    static Context Ctx() => VRoidApi.RequireContextPublic();

    static TransferableGroup Group(Context c, string groupId)
    {
        if (string.IsNullOrEmpty(groupId)) throw new ArgumentException("missing parameter: group");
        var groups = c.ActiveModel.TransferableGroups;
        if (groups == null || !groups.ContainsKey(groupId)) throw new ArgumentException($"unknown group: {groupId}");
        return groups[groupId];
    }

    /// <summary>Éléments éditables du groupe, dans l'ordre déclaré (clé → élément, avec son type).</summary>
    static List<KeyValuePair<string, TransferableGroupEditableElement>> Elements(TransferableGroup g)
    {
        var list = new List<KeyValuePair<string, TransferableGroupEditableElement>>();
        var ee = g.EditableElements;
        if (ee == null) return list;
        for (int i = 0; i < ee.Count; i++) list.Add(new(ee.GetNthKey(i), ee.GetNthValue(i)));
        return list;
    }

    static string ElementType(TransferableGroupEditableElement el) => el?.Type.ToString();

    /// <summary>Valeur courante d'un élément Bool (le paramètre n'est pas exposé par /params).</summary>
    static object BoolValue(Context c, TransferableGroupEditableElement el)
    {
        try
        {
            var transferables = c.ActiveModel.Transferables;
            if (transferables == null || el?.TransferableId == null) return null;
            if (!transferables.ContainsKey(el.TransferableId)) return null;
            var bools = transferables[el.TransferableId]?.Collection?.Common?.Bools;
            var boolId = el.BoolElement?.BoolId;
            if (bools == null || string.IsNullOrEmpty(boolId) || !bools.ContainsKey(boolId)) return null;
            return bools[boolId]?.Value;
        }
        catch (Exception e) { return $"error: {e.GetType().Name}: {e.Message}"; }
    }

    static object ColorValue(Context c, string groupId, string key)
    {
        try
        {
            var col = c.GetColorParameter(groupId, new ColorPath(key).Cast<IColorPath>());
            return new { r = col.r, g = col.g, b = col.b, a = col.a };
        }
        catch (Exception e) { return $"error: {e.GetType().Name}: {e.Message}"; }
    }

    /// <summary>Valeur courante d'un élément Float (même chemin que BoolValue : non exposé par /params).</summary>
    static object FloatValue(Context c, TransferableGroupEditableElement el)
    {
        try
        {
            var transferables = c.ActiveModel.Transferables;
            if (transferables == null || el?.TransferableId == null) return null;
            if (!transferables.ContainsKey(el.TransferableId)) return null;
            var floats = transferables[el.TransferableId]?.Collection?.Common?.Floats;
            var floatId = el.FloatElement?.FloatId;
            if (floats == null || string.IsNullOrEmpty(floatId) || !floats.ContainsKey(floatId)) return null;
            return floats[floatId]?.Value;
        }
        catch (Exception e) { return $"error: {e.GetType().Name}: {e.Message}"; }
    }

    /// <summary>Ce que contient réellement le groupe côté VRoid : éléments éditables + images des éléments.</summary>
    static List<object> CollectionImages(Context c, string transferableId)
    {
        var list = new List<object>();
        var transferables = c.ActiveModel.Transferables;
        if (transferables == null || transferableId == null || !transferables.ContainsKey(transferableId)) return list;
        try
        {
            var common = transferables[transferableId]?.Collection?.Common;
            if (common?.Images == null) return list;
            foreach (var kv in common.Images.Cast<Il2Gen.Dictionary<string, Image>>())
                list.Add(new { imageId = kv.Key, imageType = kv.Value?.Type.ToString() });
        }
        catch (Exception e) { list.Add(new { error = $"{e.GetType().Name}: {e.Message}" }); }
        return list;
    }

    /// <summary>
    /// Diagnostic : clés des éléments Image/Bool/Color du groupe, valeurs courantes, et images réellement
    /// présentes sur chaque transferable (y compris les images embarquées, invisibles pour /layers).
    /// </summary>
    public static object Images(string groupId)
    {
        var c = Ctx();
        var g = Group(c, groupId);
        var elements = new List<object>();
        foreach (var kv in Elements(g))
        {
            var el = kv.Value;
            var type = ElementType(el);
            object detail = null;
            switch (type)
            {
                case "Image":
                    detail = new { imageId = el.ImageElement?.ImageId };
                    break;
                case "Bool":
                    detail = new { boolId = el.BoolElement?.BoolId, value = BoolValue(c, el) };
                    break;
                case "Color":
                    detail = new { value = ColorValue(c, groupId, kv.Key) };
                    break;
                case "Float":
                    detail = new { floatId = el.FloatElement?.FloatId, value = FloatValue(c, el) };
                    break;
            }
            elements.Add(new { key = kv.Key, type, transferableId = el.TransferableId, detail });
        }

        var items = new List<object>();
        try
        {
            foreach (var kv in c.GetActiveLeafTransferables())
                if (kv.Value != null && kv.Value.GroupId == groupId)
                    items.Add(new { transferableId = kv.Key, type = kv.Value.Type,
                                    images = CollectionImages(c, kv.Key) });
        }
        catch (Exception e) { items.Add(new { error = $"{e.GetType().Name}: {e.Message}" }); }

        return new { group = groupId, elements, items };
    }

    /// <summary>
    /// Rend la texture du groupe éditable (calques), comme le bouton Éditer de VRoid. Annulable.
    /// kind : skin (trois couleurs + drapeau), texture (texture simple), iris (deux couleurs + drapeau),
    /// colorable (une couleur + drapeau). imageKey force l'élément Image visé (groupe à plusieurs images :
    /// BodySkin a MainImage et NormalMapImage).
    /// </summary>
    public static object Begin(string groupId, string kind, bool? applyColor, string layerName, string imageOverride = null)
    {
        var c = Ctx();
        var g = Group(c, groupId);
        kind = string.IsNullOrEmpty(kind) ? "skin" : kind.ToLowerInvariant();
        layerName = string.IsNullOrEmpty(layerName) ? DefaultLayerName(kind) : layerName;
        var apply = applyColor ?? true;

        // 1) Clés prises dans les éléments éditables du groupe : jamais de nom Level1BodySkin_* en dur.
        string imageKey = null;
        var imageKeys = new List<string>();
        var boolKeys = new List<string>();
        var colorKeys = new List<string>();
        foreach (var kv in Elements(g))
            switch (ElementType(kv.Value))
            {
                case "Image": imageKeys.Add(kv.Key); break;
                case "Bool": boolKeys.Add(kv.Key); break;
                case "Color": colorKeys.Add(kv.Key); break;
            }
        if (imageOverride != null)
        {
            if (!imageKeys.Contains(imageOverride))
                throw new ArgumentException(
                    $"image {imageOverride} is not an image element of {groupId} " +
                    $"(images: {string.Join(", ", imageKeys)})");
            imageKey = imageOverride;
        }
        else imageKey = imageKeys.Count > 0 ? imageKeys[0] : null;
        if (imageKey == null)
            throw new InvalidOperationException(
                $"group {groupId} has no image element (keys: {string.Join(", ", KeysOf(g))})");

        var editables = new Il2Gen.List<BeginAdvancedEditCommand.IMakeImageEditable>();
        if (kind == "skin")
        {
            var highlight = PickKey(colorKeys, "HighlightColor");
            var main = PickKey(colorKeys, "MainColor");
            var shadow = PickKey(colorKeys, "ShadowColor");
            var flag = PickKey(boolKeys, "SkinColorDisableFlag");
            if (highlight == null || main == null || shadow == null || flag == null)
                throw new InvalidOperationException(
                    $"group {groupId} is missing skin keys (image={imageKey}, highlight={highlight}, " +
                    $"main={main}, shadow={shadow}, flag={flag}; colors: {string.Join(", ", colorKeys)}, " +
                    $"bools: {string.Join(", ", boolKeys)})");
            var key = new BeginAdvancedEditCommand.SkinTextureKey(
                new ImagePath(imageKey).Cast<IImagePath>(),
                new ColorPath(highlight).Cast<IColorPath>(),
                new ColorPath(main).Cast<IColorPath>(),
                new ColorPath(shadow).Cast<IColorPath>(),
                new BoolPath(flag).Cast<IBoolPath>(),
                apply);
            editables.Add(key.Cast<BeginAdvancedEditCommand.IMakeImageEditable>());
        }
        else if (kind == "texture")
        {
            var key = new BeginAdvancedEditCommand.SimpleTextureKey(new ImagePath(imageKey).Cast<IImagePath>());
            editables.Add(key.Cast<BeginAdvancedEditCommand.IMakeImageEditable>());
        }
        else if (kind == "iris")
        {
            var left = PickKey(colorKeys, "LeftOverlayColor");
            var right = PickKey(colorKeys, "RightOverlayColor");
            var flag = PickKey(boolKeys, "OverlayColorDisableFlag");
            if (left == null || right == null || flag == null)
                throw new InvalidOperationException(
                    $"group {groupId} is missing iris keys (image={imageKey}, left={left}, right={right}, " +
                    $"flag={flag}; colors: {string.Join(", ", colorKeys)}, bools: {string.Join(", ", boolKeys)})");
            var key = new BeginAdvancedEditCommand.IrisTextureKey(
                new ImagePath(imageKey).Cast<IImagePath>(),
                new ColorPath(left).Cast<IColorPath>(),
                new ColorPath(right).Cast<IColorPath>(),
                new BoolPath(flag).Cast<IBoolPath>(),
                apply);
            editables.Add(key.Cast<BeginAdvancedEditCommand.IMakeImageEditable>());
        }
        else if (kind == "colorable")
        {
            var overlay = PickKey(colorKeys, "OverlayColor");
            var flag = PickKey(boolKeys, "OverlayColorDisableFlag");
            if (overlay == null || flag == null)
                throw new InvalidOperationException(
                    $"group {groupId} is missing colorable keys (image={imageKey}, overlay={overlay}, " +
                    $"flag={flag}; colors: {string.Join(", ", colorKeys)}, bools: {string.Join(", ", boolKeys)})");
            var key = new BeginAdvancedEditCommand.ColorableTextureKey(
                new ImagePath(imageKey).Cast<IImagePath>(),
                new ColorPath(overlay).Cast<IColorPath>(),
                new BoolPath(flag).Cast<IBoolPath>(),
                apply);
            editables.Add(key.Cast<BeginAdvancedEditCommand.IMakeImageEditable>());
        }
        else throw new ArgumentException($"unknown kind: {kind} (skin|texture|iris|colorable)");

        // 2) Un OverlayInput par transferable du groupe (comme BeginClothingAdvancedEditCommand).
        var ids = new List<string>();
        foreach (var kv in c.GetActiveLeafTransferables())
            if (kv.Value != null && kv.Value.GroupId == groupId) ids.Add(kv.Key);
        if (ids.Count == 0) throw new InvalidOperationException("no item in this group");
        var inputs = new Il2Gen.List<BeginAdvancedEditCommand.Input>();
        foreach (var tid in ids)
            inputs.Add(new BeginAdvancedEditCommand.OverlayInput(tid, groupId,
                editables.Cast<Il2Gen.IEnumerable<BeginAdvancedEditCommand.IMakeImageEditable>>()));

        // 3) Exécution sur le thread principal, via l'historique : Ctrl+Z revient à l'image embarquée.
        var cmd = new BeginAdvancedEditCommand(
            inputs.Cast<Il2Gen.IReadOnlyCollection<BeginAdvancedEditCommand.Input>>(), layerName);
        c.ExecuteSyncCommand(cmd.Cast<ISyncCommand<Context.HistoryManagerContext, Model>>());

        return new { ok = true, group = groupId, kind, applyColor = apply, layer = layerName,
                     transferables = ids.Count, imageKey, imageKeys, colorKeys, boolKeys };
    }

    static string DefaultLayerName(string kind) => kind switch
    {
        "skin" => "Skin",
        "iris" => "Iris",
        "colorable" => "Overlay",
        _ => "Layer",
    };

    static IEnumerable<string> KeysOf(TransferableGroup g)
    {
        foreach (var kv in Elements(g)) yield return $"{kv.Key}:{ElementType(kv.Value)}";
    }

    /// <summary>
    /// Clé la plus courte se terminant par <c>_suffix</c>. L'underscore compte : sans lui,
    /// « OverlayColor » attraperait LeftOverlayColor / RightOverlayColor du groupe Iris.
    /// </summary>
    static string PickKey(List<string> keys, string suffix)
    {
        string best = null;
        foreach (var k in keys)
            if (k.EndsWith("_" + suffix, StringComparison.Ordinal) && (best == null || k.Length < best.Length))
                best = k;
        return best;
    }
}