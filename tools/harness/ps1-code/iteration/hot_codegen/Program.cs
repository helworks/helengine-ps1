using System.Runtime.Loader;
using System.Reflection;
using System.Text;
using System.Text.Json;
using System.Diagnostics;

namespace HotCodegen;

/// <summary>Starts the private helper with the published converter's assemblies, including its Roslyn build host.</summary>
static class Program {
    /// <summary>Resolves converter dependencies in place. Only protocol replies go to standard output.</summary>
    static void Main(string[] args) {
        Console.InputEncoding = new UTF8Encoding(false);
        Console.OutputEncoding = new UTF8Encoding(false);
        string root = Path.GetDirectoryName(Path.GetFullPath(args[0]));
        Environment.SetEnvironmentVariable("CS2_RUNTIME_ROOT", root);
        AssemblyLoadContext.Default.Resolving += (context, name) => {
            string path = Path.Combine(root, name.Name + ".dll");
            return File.Exists(path) ? context.LoadFromAssemblyPath(path) : null;
        };
        Assembly.Load("Microsoft.CodeAnalysis.CSharp.Workspaces");
        Assembly.Load("codegen");
        TextWriter replies = Console.Out;
        Console.SetOut(Console.Error);
        string gameplayRuntime = args[1] == "--gameplay-runtime" ? args[2] : null;
        Serve(gameplayRuntime == null ? args[1..] : args[3..], replies, gameplayRuntime);
    }

    /// <summary>Processes one JSON request at a time, with diagnostics routed away from the protocol.</summary>
    static void Serve(string[] args, TextWriter replies, string gameplayRuntime) {
        using HotSession session = new(args);
        string line;
        while ((line = Console.ReadLine()) != null) {
            try {
                Stopwatch clock = Stopwatch.StartNew();
                using JsonDocument request = JsonDocument.Parse(line);
                string output = request.RootElement.GetProperty("output").GetString();
                session.Convert(output);
                if (gameplayRuntime != null) {
                    // The first successful conversion validates the full runtime.
                    // Only this private, serial worker switches to gameplay outputs.
                    Environment.SetEnvironmentVariable("CS2_RUNTIME_ROOT", gameplayRuntime);
                    gameplayRuntime = null;
                }
                replies.WriteLine(JsonSerializer.Serialize(new { ok = true, elapsedMs = clock.ElapsedMilliseconds }));
            } catch (Exception error) {
                Console.Error.WriteLine(error);
                replies.WriteLine(JsonSerializer.Serialize(new { ok = false, error = error.GetBaseException().Message }));
            }
            replies.Flush();
        }
    }
}
