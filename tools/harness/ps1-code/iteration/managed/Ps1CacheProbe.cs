using System.Diagnostics;

namespace helengine.editor;

/// <summary>Exercises the production cache with a real SDK and a small, isolated engine and game fixture.</summary>
static class Ps1CacheProbe {
    /// <summary>Runs two independent launcher environments, then verifies a byte-only catalog change invalidates the snapshot.</summary>
    static void Main(string[] args) {
        if (args.Length == 1 && args[0] == "--check-link") {
            Ps1RestoreProbe.CheckLink();
            return;
        }
        if (args.Length == 1 && args[0] == "--restore") {
            Ps1RestoreProbe.Run();
            return;
        }
        string root = Path.Combine(AppContext.BaseDirectory, "fixture");
        string source = Path.Combine(root, "engine");
        string tool = Path.Combine(root, "payload");
        string cachePath = Path.Combine(root, "engine-codegen");
        string output = Path.Combine(root, "generated-core");
        string game = Path.Combine(root, "HarnessSceneComponent.cs");
        string project = Path.Combine(source, "Core.csproj");
        string generator = Path.Combine(tool, "codegen");
        string catalog = Path.Combine(root, "features.json");
        Directory.CreateDirectory(source);
        Directory.CreateDirectory(tool);
        Directory.CreateDirectory(output);
        File.WriteAllText(project, "<Project Sdk=\"Microsoft.NET.Sdk\" />");
        File.WriteAllText(Path.Combine(source, "Core.cs"), "class Core { }");
        File.WriteAllText(generator, "fixture");
        File.WriteAllText(catalog, "{\"feature\":1}");
        string[] arguments = ["--project", project, "--output", output, "--platform", "ps1", "--feature-catalog", catalog];
        using EditorGeneratedCoreCache cache = new(cachePath, CancellationToken.None);
        File.WriteAllText(game, "const int CodeGain = 3;");
        Environment.SetEnvironmentVariable("SSH_CONNECTION", "launch-A");
        string first = Key("A", project, generator, arguments);
        File.WriteAllText(Path.Combine(output, "Core.cpp"), "engine only");
        cache.Store(first, output);
        File.WriteAllText(Path.Combine(output, "Harness.cpp"), "CodeGain = 3");
        File.WriteAllText(game, "const int CodeGain = 5;");
        Environment.SetEnvironmentVariable("SSH_CONNECTION", "launch-B");
        string second = Key("B", project, generator, arguments);
        if (first != second || !cache.TryRestore(second, output) || File.Exists(Path.Combine(output, "Harness.cpp"))) {
            throw new InvalidDataException("Failed to reuse a clean engine.");
        }
        Console.WriteLine("B restored engine without stale game data");
        File.WriteAllText(catalog, "{\"feature\":2}");
        string third = Key("catalog", project, generator, arguments);
        if (cache.TryRestore(third, output) || cache.MissReason != "inputs-changed") {
            throw new InvalidDataException("Stale feature catalog was accepted.");
        }
        Console.WriteLine("catalog edit refused");
    }

    /// <summary>Times full input discovery and hashing without invoking C++ conversion or the native build.</summary>
    static string Key(string label, string project, string generator, string[] arguments) {
        Stopwatch watch = Stopwatch.StartNew();
        string key = EditorGeneratedCoreCacheInputs.Compute("ps1", generator, [project], arguments, CancellationToken.None);
        Console.WriteLine($"{label} {watch.ElapsedMilliseconds} ms");
        return key;
    }
}
