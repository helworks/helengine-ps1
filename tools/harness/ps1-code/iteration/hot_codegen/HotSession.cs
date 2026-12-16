using codegen;
using System.Security.Cryptography;
using System.Text;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.MSBuild;
using Microsoft.CodeAnalysis.Text;
using cs2.cpp;

namespace HotCodegen;

/// <summary>Opens one isolated Harness project and updates the two authored C# documents per request.</summary>
sealed class HotSession : IDisposable {
    readonly MSBuildWorkspace Workspace = MSBuildWorkspace.Create();
    readonly string[] Arguments;
    readonly string Root;
    readonly Dictionary<string, byte[]> FixedInputs = new(StringComparer.OrdinalIgnoreCase);
    readonly Dictionary<string, DocumentId> Authoring = new();
    readonly Dictionary<DocumentId, SyntaxNode> Baseline = new();
    readonly List<string> Failures = new();
    Project Current;

    /// <summary>Preserves original compiler settings and references. A changed project, catalog or direct assembly requires restart.</summary>
    internal HotSession(string[] arguments) {
        Arguments = arguments;
        string project = arguments[Array.IndexOf(arguments, "--project") + 1];
        Root = Path.GetDirectoryName(project);
        Pin(project);
        Pin(arguments[Array.IndexOf(arguments, "--feature-catalog") + 1]);
        Pin(Path.Combine(Root, "sources", "GlobalUsings.g.cs"));
        Pin(typeof(CodegenCliArgumentParser).Assembly.Location);
        Pin(typeof(cs2.core.CodeConverter).Assembly.Location);
        Pin(typeof(CPPCodeConverter).Assembly.Location);
        Workspace.WorkspaceFailed += (_, e) => {
            if (e.Diagnostic.Kind == WorkspaceDiagnosticKind.Failure) { Failures.Add(e.Diagnostic.Message); }
        };
        Current = Workspace.OpenProjectAsync(project).GetAwaiter().GetResult();
        if (Failures.Count != 0) { throw new InvalidOperationException(string.Join("\n", Failures)); }
        foreach (string name in new[] { "HarnessSceneComponent.cs", "HarnessState.cs" }) {
            string path = Path.Combine(Root, "sources", name);
            Authoring.Add(path, Current.Documents.Single(doc => doc.FilePath == path).Id);
        }
        foreach (string path in Current.MetadataReferences.OfType<PortableExecutableReference>().Select(r => r.FilePath)) {
            if (Path.GetFileName(path).StartsWith("helengine.", StringComparison.OrdinalIgnoreCase)) { Pin(path); }
        }
    }

    /// <summary>Records a SHA-256 baseline before accepting edits in the isolated session.</summary>
    void Pin(string path) {
        FixedInputs[path] = Hash(path);
    }

    /// <summary>Streams reference bytes to avoid large per-request allocations.</summary>
    static byte[] Hash(string path) {
        using FileStream stream = new(path, FileMode.Open, FileAccess.Read, FileShare.Read, 65536, FileOptions.SequentialScan);
        return SHA256.HashData(stream);
    }

    /// <summary>Uses the published CLI's parser and conversion options builder for the original PS1 argument list.</summary>
    CPPConversionOptions Options(string output) {
        string[] args = [.. Arguments, "--output", output];
        if (!CodegenCliArgumentParser.TryParseArguments(args, out var parsed, out string error)) {
            throw new InvalidDataException(error);
        }
        CPPConversionOptions options = CodegenCliOptionsBuilder.CreateConversionOptions(parsed);
        if (options.WindowsHandoffOutputFolder != output) {
            throw new InvalidDataException("An alternate emission folder is not supported.");
        }
        return options;
    }

    /// <summary>Rejects existing output trees and stale references, then emits both classes using current source bytes.</summary>
    internal void Convert(string output) {
        if (Path.GetDirectoryName(Path.GetFullPath(output)) != Root || Path.Exists(output)) {
            throw new InvalidOperationException("Expected a new output directly below the isolated project.");
        }
        foreach (KeyValuePair<string, byte[]> pin in FixedInputs) {
            if (!Hash(pin.Key).SequenceEqual(pin.Value)) {
                throw new InvalidDataException("Restart required after dependency change: " + pin.Key);
            }
        }
        Project next = Current;
        foreach (KeyValuePair<string, DocumentId> item in Authoring) {
            using FileStream input = File.OpenRead(item.Key);
            SourceText text = SourceText.From(input, Encoding.UTF8, SourceHashAlgorithm.Sha256);
            Document document = next.GetDocument(item.Value);
            if (!document.GetTextAsync().GetAwaiter().GetResult().ContentEquals(text)) {
                next = document.WithText(text).Project;
            }
        }
        Dictionary<DocumentId, SyntaxNode> shapes = new();
        foreach (DocumentId id in Authoring.Values) {
            Document document = next.GetDocument(id);
            SyntaxNode shape = HotStructure.Capture(document);
            if (Baseline.TryGetValue(id, out SyntaxNode original) &&
                !SyntaxFactory.AreEquivalent(original, shape, topLevel: false)) {
                throw new InvalidDataException("Structural edit requires full conversion: " + document.Name);
            }
            shapes.Add(id, shape);
        }
        HotConverter converter = new(Options(output), Workspace);
        converter.Emit(next, output);
        if (Baseline.Count == 0) {
            foreach (KeyValuePair<DocumentId, SyntaxNode> shape in shapes) { Baseline.Add(shape.Key, shape.Value); }
        }
        Current = next;
    }

    /// <summary>Releases the MSBuild workspace when Python closes the request stream.</summary>
    public void Dispose() => Workspace.Dispose();
}
