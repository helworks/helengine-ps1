using System.Formats.Tar;
using helengine.ps1.builder;

namespace helengine.ps1.platformbuilder.tests;

/// <summary>Verifies container paths and content checks independently of Docker availability.</summary>
public sealed class PlayStation1CandidateArchiveTests : IDisposable {
    readonly string Root = Path.Combine(AppContext.BaseDirectory, "candidate-tests", Guid.NewGuid().ToString("N"));
    string Generated => Path.Combine(Root, "generated");

    public PlayStation1CandidateArchiveTests() {
        foreach (string folder in new[] { "src", "scripts", "third_party/.git", "generated", "other" }) {
            Directory.CreateDirectory(Path.Combine(Root, folder));
            File.WriteAllText(Path.Combine(Root, folder, "header with space.hpp"), "gain 3");
        }
        File.WriteAllText(Path.Combine(Root, "Makefile"), "sdk");
        File.WriteAllText(Path.Combine(Root, "toolchain.lock.json"), "{}");
        foreach (string script in new[] { "compile-scene-module-candidates.py", "scene_module_native_kernel.py",
                                         "scene_module_toolchain.py", "write-scene-module-metadata.py",
                                         "test-hvid-assets.py", "launch_in_emulator_linux.py" }) {
            File.WriteAllText(Path.Combine(Root, "scripts", script), "original");
        }
    }

    public void Dispose() => Directory.Delete(Root, true);

    [Theory]
    [InlineData("/workspace")]
    [InlineData("/build-cache")]
    public void Writes_only_expected_inputs(string mount) {
        var snapshot = new PlayStation1CandidateArchive(Root, Generated, mount, "game/generated/scene-modules/source-plan.json");
        using MemoryStream output = new();
        snapshot.Write(output, CancellationToken.None);
        snapshot.Verify(CancellationToken.None);
        output.Position = 0;
        using TarReader reader = new(output);
        List<string> names = [];
        while (reader.GetNextEntry() is TarEntry entry) {
            Assert.Equal(TarEntryType.RegularFile, entry.EntryType);
            names.Add(entry.Name);
        }
        Assert.Equal("workspace/.ps1-inputs-ready", names.Last());
        Assert.Equal(9, names.Count);
        Assert.Contains("workspace/helengine-ps1/scripts/compile-scene-module-candidates.py", names);
        Assert.DoesNotContain(names, name => name.EndsWith("test-hvid-assets.py") || name.EndsWith("launch_in_emulator_linux.py"));
        Assert.Contains(mount[1..] + "/game/generated/header with space.hpp", names);
        Assert.Contains("workspace/helengine-ps1/src/header with space.hpp", names);
        Assert.DoesNotContain(names, name => name.Contains(".git") || name.Contains("other"));
    }

    [Fact]
    public void Only_candidate_tool_changes_invalidate_the_script_snapshot() {
        var snapshot = new PlayStation1CandidateArchive(Root, Generated, "/workspace", "gen/scene-modules/source-plan.json");
        using MemoryStream output = new();
        snapshot.Write(output, CancellationToken.None);
        File.WriteAllText(Path.Combine(Root, "scripts", "launch_in_emulator_linux.py"), "changed");
        File.WriteAllText(Path.Combine(Root, "scripts", "test-hvid-assets.py"), "changed");
        snapshot.Verify(CancellationToken.None);
        File.WriteAllText(Path.Combine(Root, "scripts", "scene_module_toolchain.py"), "changed");
        Assert.Throws<IOException>(() => snapshot.Verify(CancellationToken.None));
    }

    [Theory]
    [InlineData("change")]
    [InlineData("add")]
    [InlineData("remove")]
    public void Rejects_input_drift(string action) {
        var snapshot = new PlayStation1CandidateArchive(Root, Generated, "/workspace", "gen/scene-modules/source-plan.json");
        using MemoryStream output = new();
        snapshot.Write(output, CancellationToken.None);
        string file = Path.Combine(Generated, "header with space.hpp");
        if (action == "change") {
            DateTime time = File.GetLastWriteTimeUtc(file);
            File.WriteAllText(file,"gain 5");
            File.SetLastWriteTimeUtc(file,time);
        } else if (action == "add") {
            File.WriteAllText(Path.Combine(Generated,"shadow.hpp"),"");
        } else {
            File.Delete(file);
        }
        Assert.Throws<IOException>(() => snapshot.Verify(CancellationToken.None));
    }

    [Theory]
    [InlineData("../bad/scene-modules/source-plan.json")]
    [InlineData("/bad/scene-modules/source-plan.json")]
    [InlineData("bad\\file/scene-modules/source-plan.json")]
    public void Rejects_ambiguous_archive_paths(string plan) =>
        Assert.Throws<ArgumentException>(() => new PlayStation1CandidateArchive(Root, Generated, "/workspace", plan));

    [Fact]
    public void Cancelled_archive_has_no_ready_marker() {
        var snapshot = new PlayStation1CandidateArchive(Root, Generated, "/workspace", "gen/scene-modules/source-plan.json");
        using MemoryStream output = new();
        Assert.Throws<OperationCanceledException>(() => snapshot.Write(output, new CancellationToken(true)));
        output.Position = 0;
        using TarReader reader = new(output);
        Assert.Null(reader.GetNextEntry());
    }
}
