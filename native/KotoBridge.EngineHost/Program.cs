using System.Collections.Generic;
using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using KotoBridge.EngineCore;
using KotoBridge.EngineCore.Scripts;
using KotoBridge.EngineCore.Scripts.Yuris;

namespace KotoBridge.EngineHost;

internal sealed record EngineDefinition(string Id, string Name, string Format, string Extension, string? ExactFileName = null, bool IsYuris = false);

internal static class EngineCatalog
{
    private static readonly EngineDefinition[] Items =
    [
        new("advhd", "AdvHD", "AdvHd", ".ws2"),
        new("arc-game-engine", "ArcGameEngine", "Age", ".bin"),
        new("artemis-asb", "Artemis ASB", "ArtemisAsb", ".asb"),
        new("artemis-ast", "Artemis AST", "ArtemisAst", ".ast"),
        new("artemis-text", "Artemis text", "ArtemisTxt", ".art"),
        new("ethornell", "Buriko General Interpreter / Ethornell", "Ethornell", ".bgi"),
        new("catsystem2", "CatSystem2", "CatSystem", ".cst"),
        new("cyberworks", "Cyberworks C,system", "CSystem", ".a0"),
        new("kaguya", "KaGuYa", "Kaguya", ".dat", "message.dat"),
        new("kirikiri-ks", "KiriKiri KAG", "KirikiriKs", ".ks"),
        new("kirikiri-soc", "KiriKiri SOC", "KirikiriSoc", ".soc"),
        new("kirikiri-ks-text", "KiriKiri KAG text scripts", "KirikiriKs", ".txt"),
        new("artemis-text-txt", "Artemis text scripts (.txt)", "ArtemisTxt", ".txt"),
        new("kirikiri-tjs", "KiriKiri TJS", "KirikiriTjs", ".tjs"),
        new("majiro", "Majiro", "Majiro", ".mjo"),
        new("musica", "Musica", "Musica", ".sc"),
        new("mware", "Mware", "Mware", ".nut"),
        new("propeller", "Propeller / Stuff Script", "Propeller", ".msc"),
        new("qlie", "Qlie", "Qlie", ".s"),
        new("reallive", "RealLive", "RealLive", ".txt"),
        new("renpy", "Ren'Py", "Renpy", ".rpy"),
        new("shsystem", "ShSystem", "ShSystem", ".hst"),
        new("silkys-map", "Silky's / AI6WIN MAP", "SilkysMap", ".map"),
        new("silkys-mes", "Silky's / AI6WIN MES", "SilkysMes", ".mes"),
        new("softpal", "Softpal", "Softpal", ".src", "script.src"),
        new("systemnnn-dev", "SystemNNN development", "SystemNnnDev", ".nnn"),
        new("systemnnn-release", "SystemNNN release", "SystemNnnRelease", ".spt"),
        new("tmrhiro-code", "TmrHiroAdvSystem scripts", "TmrHiroAdvSystemCode", ".srp"),
        new("tmrhiro-text", "TmrHiroAdvSystem text", "TmrHiroAdvSystemText", ".txt"),
        new("whale", "Whale", "Whale", ".txt"),
        new("yuris", "YU-RIS", "Yuris", ".ybn", null, true)
    ];

    public static EngineDefinition Get(string id) =>
        Items.FirstOrDefault(item => item.Id.Equals(id, StringComparison.OrdinalIgnoreCase))
        ?? throw new ArgumentException($"Unknown built-in engine: {id}");

    public static object Describe() => Items.Select(item => new
    {
        id = item.Id,
        name = item.Name,
        extension = item.Extension,
        exact_file_name = item.ExactFileName,
        requires_selection = item.Extension is ".txt" or ".bin"
    }).ToArray();
}

internal static class Program
{
    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower
    };

    public static int Main(string[] args)
    {
        Environment.CurrentDirectory = AppContext.BaseDirectory;
        try
        {
            if (args.Length == 1 && args[0] == "catalog")
            {
                WriteJson(new { success = true, engines = EngineCatalog.Describe() });
                return 0;
            }

            if (args.Length == 3 && args[0] == "malie-extract")
                return MalieVmProtocol.Extract(args[1], args[2]);

            if (args.Length == 4 && args[0] == "malie-insert")
                return MalieVmProtocol.Insert(args[1], args[2], args[3]);

            if (args.Length == 4 && args[0] == "extract")
            {
                string root = Path.GetFullPath(args[1]);
                string textRoot = Path.GetFullPath(args[2]);
                EngineDefinition definition = EngineCatalog.Get(args[3]);
                return Extract(root, textRoot, definition);
            }

            if (args.Length == 6 && args[0] == "insert")
            {
                string root = Path.GetFullPath(args[1]);
                string scriptRoot = Path.GetFullPath(args[2]);
                string outputRoot = Path.GetFullPath(args[3]);
                EngineDefinition definition = EngineCatalog.Get(args[4]);
                string manifestPath = Path.GetFullPath(args[5]);
                return Insert(root, scriptRoot, outputRoot, definition, manifestPath);
            }

            WriteJson(new { success = false, error = "Expected catalog, malie-extract <EXEC> <rows.jsonl>, malie-insert <EXEC> <rows.jsonl> <output.EXEC>, extract <game-folder> <text-folder> <engine-id>, or insert <game-folder> <text-folder> <output-folder> <engine-id> <manifest.json>." });
            return 2;
        }
        catch (Exception ex)
        {
            WriteJson(new { success = false, error = ex.Message, exception = ex.GetType().Name });
            return 2;
        }
    }

    private static IScriptCollection CreateInput(string root, EngineDefinition definition)
    {
        if (!Directory.Exists(root))
            throw new DirectoryNotFoundException("The selected game folder no longer exists.");

        if (definition.IsYuris)
        {
            if (!YurisFolderScriptCollection.IsApplicable(root, "Yuris"))
                throw new InvalidDataException("YU-RIS was selected, but yst_list.ybn was not found in this folder.");
            return new YurisFolderScriptCollection(root, "Yuris");
        }

        return new NativeScriptFolderCollection(
            root, definition.Extension, definition.Format, definition.ExactFileName);
    }

    private static void EnsureOutsideSource(string root, string other)
    {
        string fullRoot = Path.GetFullPath(root);
        string fullOther = Path.GetFullPath(other);
        StringComparison comparison = OperatingSystem.IsWindows()
            ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal;
        string prefix = Path.EndsInDirectorySeparator(fullRoot)
            ? fullRoot : fullRoot + Path.DirectorySeparatorChar;

        if (fullOther.Equals(fullRoot, comparison) || fullOther.StartsWith(prefix, comparison))
            throw new InvalidOperationException("Temporary text and patch output must be outside the original game folder.");
    }

    private static int Extract(string root, string textRoot, EngineDefinition definition)
    {
        EnsureOutsideSource(root, textRoot);
        if (Directory.Exists(textRoot) && Directory.EnumerateFileSystemEntries(textRoot).Any())
            throw new IOException("The temporary extraction folder must be empty.");

        Directory.CreateDirectory(textRoot);
        IScriptCollection input = CreateInput(root, definition);
        int discovered = input.Scripts.Count();
        if (discovered == 0)
            throw new InvalidDataException($"No {definition.Name} script files were found.");

        var textCollection = new FolderScriptCollection(textRoot, ".jsonl");
        var extractor = new Extracter(input, textCollection, exportProjectFiles: false);
        extractor.ExtractAll();

        string[] outputs = Directory.EnumerateFiles(textRoot, "*.jsonl", SearchOption.AllDirectories)
            .OrderBy(path => path, StringComparer.OrdinalIgnoreCase)
            .Select(path => Path.GetRelativePath(textRoot, path).Replace('\\', '/'))
            .ToArray();

        WriteJson(new
        {
            success = outputs.Length > 0,
            operation = "extract",
            engine = definition.Id,
            discovered_scripts = discovered,
            total_lines = extractor.TotalLines,
            total_characters = extractor.TotalCharacters,
            files = outputs,
            errors = extractor.Errors
        });
        return outputs.Length > 0 ? 0 : 3;
    }

    private sealed record InsertManifestItem(string InputScript, string TextScript);

    private static int Insert(
        string root, string scriptsRoot, string outputRoot,
        EngineDefinition definition, string manifestPath)
    {
        EnsureOutsideSource(root, scriptsRoot);
        EnsureOutsideSource(root, outputRoot);
        EnsureOutsideSource(root, manifestPath);
        if (!File.Exists(manifestPath))
            throw new FileNotFoundException("The changed-script manifest is missing.", manifestPath);
        if (!Directory.Exists(scriptsRoot))
            throw new DirectoryNotFoundException("The extracted translation rows are missing.");
        if (Directory.Exists(outputRoot) && Directory.EnumerateFileSystemEntries(outputRoot).Any())
            throw new IOException("The patch staging folder must be empty.");

        Directory.CreateDirectory(outputRoot);
        IScriptCollection input = CreateInput(root, definition);
        IScriptCollection scripts = new FolderScriptCollection(scriptsRoot, ".jsonl");
        if (input is not FolderScriptCollection folder)
            throw new InvalidOperationException("The selected engine does not support folder-based insertion.");

        FolderScriptCollection output = folder.CreateSibling(outputRoot);
        var inserter = new Inserter(input, scripts, output);
        List<InsertManifestItem> manifest = JsonSerializer.Deserialize<List<InsertManifestItem>>(
            File.ReadAllText(manifestPath), JsonOptions) ?? [];
        if (manifest.Count == 0)
            throw new InvalidDataException("The changed-script manifest contains no files.");

        var seenScripts = new System.Collections.Generic.HashSet<string>(
            OperatingSystem.IsWindows() ? StringComparer.OrdinalIgnoreCase : StringComparer.Ordinal);
        foreach (InsertManifestItem item in manifest)
        {
            ValidateRelativeScriptName(item.InputScript, "input script");
            ValidateRelativeScriptName(item.TextScript, "translation script");
            if (!seenScripts.Add(item.InputScript))
                throw new InvalidDataException($"The changed-script manifest repeats '{item.InputScript}'.");
            inserter.InsertOne(item.InputScript, item.TextScript, item.InputScript);
        }

        string[] outputs = Directory.EnumerateFiles(outputRoot, "*", SearchOption.AllDirectories)
            .Where(path => !Path.GetFileName(path).Equals("yst_list.ybn", StringComparison.OrdinalIgnoreCase))
            .OrderBy(path => path, StringComparer.OrdinalIgnoreCase)
            .Select(path => Path.GetRelativePath(outputRoot, path).Replace('\\', '/'))
            .ToArray();

        WriteJson(new
        {
            success = outputs.Length > 0,
            operation = "insert",
            engine = definition.Id,
            files = outputs
        });
        return outputs.Length > 0 ? 0 : 3;
    }

    private static void ValidateRelativeScriptName(string path, string description)
    {
        if (string.IsNullOrWhiteSpace(path) || Path.IsPathRooted(path))
            throw new InvalidDataException($"The {description} path must be relative.");

        string normalized = path.Replace('\\', '/');
        if (normalized.Split('/').Any(part => part is "" or "." or ".."))
            throw new InvalidDataException($"The {description} path contains an unsafe component.");
    }

    private static void WriteJson(object value) =>
        Console.WriteLine(JsonSerializer.Serialize(value, JsonOptions));
}
