using cs2.core.Pipeline;
using cs2.cpp;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.MSBuild;

namespace HotCodegen;

/// <summary>A fresh converter owns all emission state. Only the immutable Roslyn project survives between requests.</summary>
sealed class HotConverter : CPPCodeConverter {
    /// <summary>Retains the converter's regular options and rules, replacing its unopened workspace with the session workspace.</summary>
    internal HotConverter(CPPConversionOptions options, MSBuildWorkspace shared) : base(new CPPConversionRules(), options) {
        workspace.Dispose();
        workspace = shared;
    }

    /// <summary>Follows CodeConverter.AddCsproj from the point after opening the requested project.</summary>
    internal void Emit(Project loaded, string output) {
        project = loaded;
        OnProjectOpened();
        ConversionSession run = new(project, workspace, program, context, rules, this);
        BuildPipeline().Execute(run);
        project = run.Project;
        Compilation compilation = project.GetCompilationAsync().GetAwaiter().GetResult()
            ?? throw new InvalidDataException("No C# compilation for the isolated project.");
        Diagnostic[] errors = compilation.GetDiagnostics()
            .Where(diagnostic => diagnostic.Severity == DiagnosticSeverity.Error).Take(8).ToArray();
        if (errors.Length != 0) {
            throw new InvalidDataException(string.Join(Environment.NewLine, errors.Select(error => error.ToString())));
        }
        WriteOutput(output);
    }
}
