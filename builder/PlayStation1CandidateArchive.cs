using System.Formats.Tar;
using System.Security.Cryptography;

[assembly: System.Runtime.CompilerServices.InternalsVisibleTo("helengine.ps1.platformbuilder.tests")]

namespace helengine.ps1.builder;

/// <summary>Stages the PS1 compiler's read-only input trees in Linux memory without changing GCC paths.</summary>
internal sealed class PlayStation1CandidateArchive {
    readonly string Repository;
    readonly string Generated;
    readonly string GeneratedPrefix;
    readonly Dictionary<string, byte[]> Inventory = new(StringComparer.Ordinal);

    /// <summary>Maps the generated tree to the same absolute container path used by the bind-mount compiler.</summary>
    internal PlayStation1CandidateArchive(string repository, string generated, string mount, string relativePlan) {
        Repository = Path.GetFullPath(repository);
        Generated = Path.GetFullPath(generated);
        const string suffix = "/scene-modules/source-plan.json";
        if (mount is not ("/workspace" or "/build-cache") || !relativePlan.EndsWith(suffix, StringComparison.Ordinal)
            || relativePlan.Split('/').Any(segment => segment is "" or "." or ".." || segment.Contains('\\') || segment.Contains(':'))) {
            throw new ArgumentException("Invalid PS1 candidate plan path.", nameof(relativePlan));
        }
        GeneratedPrefix = mount[1..] + "/" + relativePlan[..^suffix.Length];
        if (GeneratedPrefix == "workspace/helengine-ps1" || GeneratedPrefix.StartsWith("workspace/helengine-ps1/", StringComparison.Ordinal)) {
            throw new InvalidOperationException("Generated inputs overlap the PS1 SDK.");
        }
    }

    /// <summary>Writes only regular files to the candidate container. No host repository is mounted.</summary>
    internal void Write(Stream stream, CancellationToken cancellationToken) {
        using TarWriter tar = new(stream, TarEntryFormat.Pax, leaveOpen: true);
        foreach (var input in EnumerateInputs()) {
            cancellationToken.ThrowIfCancellationRequested();
            byte[] bytes = File.ReadAllBytes(input.Value);
            Inventory.Add(input.Key, SHA256.HashData(bytes));
            using MemoryStream data = new(bytes, writable: false);
            tar.WriteEntry(new PaxTarEntry(TarEntryType.RegularFile, input.Key) {
                DataStream = data, ModificationTime = File.GetLastWriteTimeUtc(input.Value)
            });
        }
        // A disposed TarWriter can finish a partial archive after cancellation or a failed read.
        tar.WriteEntry(new PaxTarEntry(TarEntryType.RegularFile, "workspace/.ps1-inputs-ready"));
    }

    /// <summary>Rejects mid-analysis changes, including new headers that shadow a previous resolution.</summary>
    internal void Verify(CancellationToken cancellationToken) {
        int count = 0;
        foreach (var input in EnumerateInputs()) {
            cancellationToken.ThrowIfCancellationRequested();
            using FileStream stream = File.OpenRead(input.Value);
            if (!Inventory.TryGetValue(input.Key, out byte[] hash) || !SHA256.HashData(stream).SequenceEqual(hash)) {
                throw new IOException("PS1 input changed during candidate analysis: " + input.Key);
            }
            count++;
        }
        if (count != Inventory.Count) throw new IOException("PS1 inputs removed during candidate analysis.");
    }

    /// <summary>Restricts the snapshot to the compiler's SDK, scripts, platform sources and generated input.</summary>
    IEnumerable<KeyValuePair<string, string>> EnumerateInputs() {
        const string prefix = "workspace/helengine-ps1/";
        foreach (string name in new[] { "Makefile", "toolchain.lock.json" }) {
            string path = Path.Combine(Repository, name);
            RejectLink(path);
            yield return new(prefix + name, path);
        }
        // The kernel probe calls the metadata generator only in declarations-only
        // mode. Launcher, test and packaging scripts never enter this container.
        string scripts = Path.Combine(Repository, "scripts");
        RejectLink(scripts);
        foreach (string name in new[] { "compile-scene-module-candidates.py", "scene_module_native_kernel.py",
                                       "scene_module_toolchain.py", "write-scene-module-metadata.py" }) {
            string path = Path.Combine(scripts, name);
            RejectLink(path);
            yield return new(prefix + "scripts/" + name, path);
        }
        foreach (string name in new[] { "src", "third_party" }) {
            foreach (var file in Tree(Path.Combine(Repository, name), prefix + name)) yield return file;
        }
        foreach (var file in Tree(Generated, GeneratedPrefix)) yield return file;
    }

    /// <summary>Never follows a directory junction or archives version-control metadata.</summary>
    static IEnumerable<KeyValuePair<string, string>> Tree(string directory, string prefix) {
        RejectLink(directory);
        foreach (FileSystemInfo entry in new DirectoryInfo(directory).EnumerateFileSystemInfos()) {
            if (entry.Name is ".git" or "__pycache__") continue;
            if (entry.Name.Contains('\\') || entry.Name.Contains(':')) throw new IOException("Invalid PS1 input name.");
            if (entry is DirectoryInfo) {
                foreach (var file in Tree(entry.FullName, prefix + "/" + entry.Name)) yield return file;
            } else {
                RejectLink(entry.FullName);
                yield return new(prefix + "/" + entry.Name, entry.FullName);
            }
        }
    }

    /// <summary>Prevents input links from escaping the selected source tree or aliasing writable outputs.</summary>
    static void RejectLink(string path) {
        if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) throw new IOException("Linked PS1 input: " + path);
    }
}
