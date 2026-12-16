using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using helengine;
using helengine.editor;

static class CheckRoute {
    static IEnumerable<SceneEntityAsset> Flatten(IEnumerable<SceneEntityAsset> entities) {
        foreach (var entity in entities) {
            yield return entity;
            foreach (var child in Flatten(entity.Children)) yield return child;
        }
    }

    static SceneEntityAsset[] Entities(string file) {
        using var stream = File.OpenRead(file);
        var scene = (SceneAsset)helengine.editor.AssetSerializer.Deserialize(stream);
        if (stream.Position != stream.Length) throw new Exception("Unexpected trailing scene data");
        return Flatten(scene.RootEntities).ToArray();
    }

    static EngineBinaryReader Field(byte[] payload, string key) {
        var fields = new EditorTaggedSceneComponentFieldReader(payload);
        if (!fields.TryGetFieldReader(key, out var reader)) throw new Exception(key);
        return reader;
    }

    static string Text(byte[] payload, string key) {
        using var reader = Field(payload, key);
        return reader.ReadString();
    }

    static int Number(byte[] payload, string key) {
        using var reader = Field(payload, key);
        return reader.ReadInt32();
    }

    static void Main(string[] args) {
        foreach (string variant in new[] {"A", "B"}) {
            string root = Path.Combine(args.Single(), variant, "game", "assets", "scenes");
            var menu = Entities(Path.Combine(root, "DemoDiscMainMenu.helen"))
                .SelectMany(entity => entity.Components).ToArray();
            var component = menu.Single(c => c.ComponentTypeId == "DemoDisc.menu.MenuComponent, DemoDisc");
            var items = menu.Where(c => c.ComponentTypeId == "DemoDisc.menu.MenuItemComponent, DemoDisc");
            var first = items.First(c => Text(c.Payload, "PanelId") == "main").Payload;
            var second = items.First(c => Text(c.Payload, "PanelId") == "scene-select").Payload;
            if (Text(component.Payload, "InitialPanelId") != "main"
                || Text(first, "TargetId") != "scene-select" || Number(first, "ActionKind") != 1
                || Text(second, "ItemId") != "scene-code-iteration"
                || Text(second, "TargetId") != "harness-code" || Number(second, "ActionKind") != 2)
                throw new Exception("Menu route mismatch");
            var harness = Entities(Path.Combine(root, "diagnostics", "harness-code.helen"))
                .SelectMany(entity => entity.Components)
                .Single(c => c.ComponentTypeId == "DemoDisc.Harness.HarnessSceneComponent, Harness");
            if (Number(harness.Payload, "Scenario") != 6) throw new Exception("Wrong scenario");
            Console.WriteLine(variant + " main -> scene-select -> harness-code (scenario 6)");
        }
    }
}
