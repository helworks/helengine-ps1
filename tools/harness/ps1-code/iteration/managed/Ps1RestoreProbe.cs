using System.Diagnostics;

namespace helengine.editor;

/// <summary>Times isolated restoration of an augmented 1,244-file fixture after a verified cache publication.</summary>
static class Ps1RestoreProbe {
    /// <summary>Owns only the synthetic inputs and outputs beside this probe's binaries.</summary>
    static readonly string Root = Path.Combine(AppContext.BaseDirectory, "restore-fixture", "cache", "v2", "fixture", "b", "ps1", "Release", "release");

    /// <summary>Checks a fixture-owned junction on Windows systems where the directory symlink test cannot run.</summary>
    internal static void CheckLink() {
        string output = Path.Combine(Root, "generated-core");
        string link = Path.Combine(output, "junction-test");
        if ((File.GetAttributes(link) & FileAttributes.ReparsePoint) == 0) {
            throw new InvalidDataException("Expected the temporary test junction.");
        }
        using EditorGeneratedCoreCache cache = new(Path.Combine(Root, "engine-codegen"), CancellationToken.None);
        try {
            cache.TryRestore("fixture", output);
        } catch (InvalidDataException error) when (error.Message.EndsWith(link, StringComparison.OrdinalIgnoreCase)) {
            Console.WriteLine("Refused linked destination before cleanup.");
            return;
        }
        throw new InvalidDataException("The cache accepted a linked destination.");
    }

    /// <summary>Models the Windows directory depth and file count without accessing any PS1 build or generated source.</summary>
    internal static void Run() {
        string source = Path.Combine(Root, "source");
        string output = Path.Combine(Root, "generated-core");
        byte[] data = new byte[24576];
        Random random = new(42);
        for (int index = 0; index < 1244; index++) {
            string folder = Path.Combine(source, "engine", "core", "group" + index % 64);
            Directory.CreateDirectory(folder);
            random.NextBytes(data);
            File.WriteAllBytes(Path.Combine(folder, index + ".cpp"), data);
        }
        using EditorGeneratedCoreCache cache = new(Path.Combine(Root, "engine-codegen"), CancellationToken.None);
        Stopwatch watch = Stopwatch.StartNew();
        cache.Store("fixture", source);
        Console.WriteLine($"Store {watch.ElapsedMilliseconds} ms");
        Directory.CreateDirectory(output);
        for (int iteration = 0; iteration < 4; iteration++) {
            string extra = Path.Combine(output, "Gameplay.cpp");
            File.WriteAllText(extra, "stale");
            watch.Restart();
            bool restored = cache.TryRestore("fixture", output);
            watch.Stop();
            if (!restored || File.Exists(extra)) {
                throw new InvalidDataException("Stale game data or missing snapshot.");
            }
            Console.WriteLine($"Restore {iteration} {watch.ElapsedMilliseconds} ms");
            Verify(source, output);
        }
    }

    /// <summary>Verifies exact bytes and inventory outside the timed section, including after a previous augmentation.</summary>
    static void Verify(string source, string output) {
        string[] files = Directory.GetFiles(output, "*", SearchOption.AllDirectories);
        if (files.Length != 1244) { throw new InvalidDataException("Unexpected file count."); }
        foreach (string file in files) {
            string corresponding = Path.Combine(source, Path.GetRelativePath(output, file));
            if (!File.ReadAllBytes(corresponding).AsSpan().SequenceEqual(File.ReadAllBytes(file))) {
                throw new InvalidDataException("Restored bytes differ.");
            }
        }
    }
}
