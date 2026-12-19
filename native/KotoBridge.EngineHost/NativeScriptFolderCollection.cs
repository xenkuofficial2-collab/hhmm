using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using KotoBridge.EngineCore.Scripts;

namespace KotoBridge.EngineHost;

internal sealed class NativeScriptFolderCollection : FolderScriptCollection
{
    private static readonly HashSet<string> SkippedDirectories = new(StringComparer.OrdinalIgnoreCase)
    {
        ".git", ".svn", ".hg", "__pycache__", "node_modules",
        "bg", "background", "backgrounds", "bgm", "cg", "char", "character",
        "characters", "cache", "caches", "effect", "effects", "font", "fonts",
        "image", "images", "movie", "movies", "music", "se", "sound", "sounds",
        "voice", "voices", "video", "videos", "savedata", "save", "saves",
        "screenshot", "screenshots", "thumbnail", "thumbnails", "temp", "tmp"
    };

    private readonly string[] _scriptNames;
    private readonly string _format;
    private readonly string _extension;

    public NativeScriptFolderCollection(string folderPath, string extension, string format, string? exactFileName = null)
        : this(folderPath, extension, format, Enumerate(folderPath, extension, exactFileName))
    {
    }

    private NativeScriptFolderCollection(string folderPath, string extension, string format, string[] scriptNames)
        : base(folderPath, extension, format)
    {
        _scriptNames = scriptNames;
        _format = format;
        _extension = extension;
    }

    public override IEnumerable<string> Scripts => _scriptNames;

    public override string GetFilePath(string scriptName)
    {
        if (string.IsNullOrWhiteSpace(scriptName) || Path.IsPathRooted(scriptName))
            throw new InvalidDataException("The engine returned an invalid relative script path.");

        string normalized = scriptName.Replace('\\', Path.DirectorySeparatorChar)
                                      .Replace('/', Path.DirectorySeparatorChar);
        if (normalized.Split(Path.DirectorySeparatorChar).Any(part => part is "." or ".."))
            throw new InvalidDataException("The engine returned a script path outside its game folder.");

        string root = Path.GetFullPath(FolderPath);
        string full = Path.GetFullPath(Path.Combine(root, normalized));
        string prefix = Path.EndsInDirectorySeparator(root) ? root : root + Path.DirectorySeparatorChar;
        StringComparison comparison = OperatingSystem.IsWindows()
            ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal;
        if (!full.StartsWith(prefix, comparison))
            throw new InvalidDataException("The engine returned a script path outside its game folder.");
        return full;
    }

    public override FolderScriptCollection CreateSibling(string folderPath)
    {
        Directory.CreateDirectory(folderPath);
        return new NativeScriptFolderCollection(folderPath, _extension, _format, _scriptNames);
    }

    private static string[] Enumerate(string root, string extension, string? exactFileName)
    {
        root = Path.GetFullPath(root);
        if (!Directory.Exists(root))
            throw new DirectoryNotFoundException(root);

        var results = new List<string>();
        var pending = new Stack<(string Path, int Depth)>();
        pending.Push((root, 0));

        while (pending.Count > 0)
        {
            var (current, depth) = pending.Pop();

            // Read candidate files before enqueuing subdirectories. Enumeration is
            // intentionally bounded so corrupted or unusual games cannot make the
            // host walk an unbounded number of files.
            try
            {
                foreach (string path in Directory.EnumerateFiles(current))
                {
                    FileAttributes attributes;
                    try
                    {
                        attributes = File.GetAttributes(path);
                    }
                    catch (UnauthorizedAccessException)
                    {
                        continue;
                    }
                    catch (IOException)
                    {
                        continue;
                    }

                    // Never follow a linked script file outside the selected game.
                    if ((attributes & (FileAttributes.ReparsePoint | FileAttributes.System)) != 0)
                        continue;

                    string leaf = Path.GetFileName(path);
                    bool matches = exactFileName is not null
                        ? leaf.Equals(exactFileName, StringComparison.OrdinalIgnoreCase)
                        : Path.GetExtension(path).Equals(extension, StringComparison.OrdinalIgnoreCase);
                    if (!matches)
                        continue;

                    string relative = Path.GetRelativePath(root, path);
                    if (Path.IsPathRooted(relative) ||
                        relative.Split(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar)
                            .Any(part => part is "." or ".."))
                        continue;

                    results.Add(relative);
                    if (results.Count > 100_000)
                        throw new InvalidDataException(
                            "The selected format matched more than 100,000 scripts. Narrow the selected folder.");
                }
            }
            catch (UnauthorizedAccessException)
            {
                continue;
            }
            catch (DirectoryNotFoundException)
            {
                continue;
            }

            if (depth >= 40)
                continue;

            try
            {
                foreach (string directory in Directory.EnumerateDirectories(current))
                {
                    string name = Path.GetFileName(directory);
                    if (SkippedDirectories.Contains(name))
                        continue;

                    FileAttributes attributes;
                    try
                    {
                        attributes = File.GetAttributes(directory);
                    }
                    catch (UnauthorizedAccessException)
                    {
                        continue;
                    }
                    catch (IOException)
                    {
                        continue;
                    }

                    if ((attributes & (FileAttributes.ReparsePoint | FileAttributes.System)) != 0)
                        continue;

                    pending.Push((directory, depth + 1));
                }
            }
            catch (UnauthorizedAccessException)
            {
                // Match EnumerationOptions.IgnoreInaccessible from the previous
                // implementation, without abandoning the rest of the game tree.
            }
            catch (DirectoryNotFoundException)
            {
                // The game folder may be changing while it is inspected.
            }
        }

        return results
            .OrderBy(path => path, StringComparer.OrdinalIgnoreCase)
            .ToArray();
    }
}
