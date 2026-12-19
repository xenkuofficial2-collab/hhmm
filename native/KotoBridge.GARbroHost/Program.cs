using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Web.Script.Serialization;
using GameRes;

namespace KotoBridge.GARbroHost
{
    internal static class Program
    {
        private const int MaxListedEntries = 250000;
        private const int MaxSelectedEntries = 100000;
        private const long MaxExtractedEntryBytes = 1024L * 1024L * 1024L;
        private const long MaxExtractedTotalBytes = 16L * 1024L * 1024L * 1024L;
        private const int CopyBufferSize = 1024 * 1024;

        private static readonly JavaScriptSerializer Json = new JavaScriptSerializer
        {
            MaxJsonLength = 100 * 1024 * 1024,
            RecursionLimit = 64
        };

        private static bool _catalogInitialized;
        private static string _schemeLoadWarning;

        private static void InitializeCatalog()
        {
            if (_catalogInitialized)
                return;

            var catalog = FormatCatalog.Instance;
            string schemePath = Path.Combine(catalog.DataDirectory, "Formats.dat");
            if (File.Exists(schemePath))
            {
                try
                {
                    using (var input = File.OpenRead(schemePath))
                        catalog.DeserializeScheme(input);
                }
                catch (Exception ex)
                {
                    _schemeLoadWarning = "GARbro Formats.dat could not be loaded: " + ex.Message;
                }
            }
            _catalogInitialized = true;
        }

        private static int Main(string[] args)
        {
            Console.OutputEncoding = new UTF8Encoding(false);
            try
            {
                InitializeCatalog();
                if (args.Length == 1 && args[0] == "catalog")
                    return Catalog();
                if (args.Length == 2 && args[0] == "inspect")
                    return Inspect(args[1]);
                if (args.Length == 4 && args[0] == "extract-selected")
                    return ExtractSelected(args[1], args[2], args[3]);

                Write(new
                {
                    success = false,
                    error = "Expected catalog, inspect <archive>, or extract-selected <archive> <output-folder> <manifest.json>."
                });
                return 2;
            }
            catch (Exception ex)
            {
                Write(new
                {
                    success = false,
                    error = ex.Message,
                    exception = ex.GetType().Name
                });
                return 2;
            }
        }

        private static int Catalog()
        {
            var formats = FormatCatalog.Instance.ArcFormats
                .OrderBy(item => item.Tag, StringComparer.OrdinalIgnoreCase)
                .Select(item => new
                {
                    tag = item.Tag,
                    description = item.Description,
                    extensions = (item.Extensions ?? Enumerable.Empty<string>()).ToArray(),
                    signature = item.Signature,
                    signatures = (item.Signatures ?? Enumerable.Empty<uint>()).ToArray(),
                    can_write = item.CanWrite,
                    hierarchical = item.IsHierarchic
                })
                .ToArray();

            Write(new
            {
                success = true,
                provider = "GARbro",
                provider_version = typeof(FormatCatalog).Assembly.GetName().Version.ToString(),
                archive_format_count = formats.Length,
                title_scheme_database_loaded = File.Exists(Path.Combine(FormatCatalog.Instance.DataDirectory, "Formats.dat")),
                scheme_load_warning = _schemeLoadWarning,
                formats
            });
            return 0;
        }

        private static int Inspect(string archivePath)
        {
            string fullPath = Path.GetFullPath(archivePath);
            if (!File.Exists(fullPath))
                throw new FileNotFoundException("The selected archive does not exist.", fullPath);

            using (var archive = ArcFile.TryOpen(fullPath))
            {
                if (archive == null)
                {
                    string detail = FormatCatalog.Instance.LastError == null
                        ? "No GARbro archive reader accepted this file."
                        : FormatCatalog.Instance.LastError.Message;
                    Write(new { success = false, error = detail, archive = fullPath });
                    return 3;
                }

                if (archive.Dir.Count > MaxListedEntries)
                    throw new InvalidDataException(
                        "The archive directory exceeds the KotoBridge listing limit of " +
                        MaxListedEntries + " entries."
                    );

                var format = FormatCatalog.Instance.ArcFormats
                    .FirstOrDefault(item => item.Tag == archive.Tag);

                var entries = archive.Dir
                    .OrderBy(item => item.Name, StringComparer.OrdinalIgnoreCase)
                    .Select(item => new
                    {
                        name = item.Name,
                        size = item.Size,
                        offset = item.Offset,
                        type = item.Type
                    })
                    .ToArray();

                Write(new
                {
                    success = true,
                    archive = fullPath,
                    scheme_load_warning = _schemeLoadWarning,
                    format = new
                    {
                        tag = archive.Tag,
                        description = archive.Description,
                        can_write = format != null && format.CanWrite,
                        hierarchical = format != null && format.IsHierarchic
                    },
                    entry_count = entries.Length,
                    entries
                });
                return 0;
            }
        }

        private static int ExtractSelected(string archivePath, string outputFolder, string manifestPath)
        {
            string fullArchivePath = Path.GetFullPath(archivePath);
            string outputRoot = Path.GetFullPath(outputFolder);
            string fullManifestPath = Path.GetFullPath(manifestPath);

            if (!File.Exists(fullArchivePath))
                throw new FileNotFoundException("The selected archive does not exist.", fullArchivePath);
            if (!File.Exists(fullManifestPath))
                throw new FileNotFoundException("The extraction manifest does not exist.", fullManifestPath);

            string[] selected = Json.Deserialize<string[]>(File.ReadAllText(fullManifestPath, Encoding.UTF8));
            if (selected == null || selected.Length == 0)
                throw new InvalidDataException("The extraction manifest contains no selected entries.");
            if (selected.Length > MaxSelectedEntries)
                throw new InvalidDataException("The extraction manifest exceeds the entry-count limit.");

            EnsureSafeOutputRoot(outputRoot);
            var selectedNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string name in selected)
            {
                if (string.IsNullOrWhiteSpace(name))
                    throw new InvalidDataException("The extraction manifest contains an empty entry name.");
                if (!selectedNames.Add(NormalizeArchiveName(name)))
                    throw new InvalidDataException("The extraction manifest contains duplicate entry names.");
            }

            long totalBytes = 0;
            long writtenFiles = 0;
            var extracted = new List<object>();

            using (var archive = ArcFile.TryOpen(fullArchivePath))
            {
                if (archive == null)
                {
                    string detail = FormatCatalog.Instance.LastError == null
                        ? "No GARbro archive reader accepted this file."
                        : FormatCatalog.Instance.LastError.Message;
                    Write(new { success = false, error = detail, archive = fullArchivePath });
                    return 3;
                }

                var entries = new Dictionary<string, Entry>(StringComparer.OrdinalIgnoreCase);
                foreach (var entry in archive.Dir)
                {
                    string normalized = NormalizeArchiveName(entry.Name);
                    if (!entries.ContainsKey(normalized))
                        entries.Add(normalized, entry);
                }

                foreach (string selectedName in selectedNames)
                {
                    Entry entry;
                    string normalizedName = NormalizeArchiveName(selectedName);
                    if (!entries.TryGetValue(normalizedName, out entry))
                        throw new FileNotFoundException(
                            "The selected entry was not found in the archive: " + selectedName
                        );

                    string destination = BuildSafeDestination(outputRoot, normalizedName);
                    EnsureNoReparsePointParents(outputRoot, destination);

                    string parent = Path.GetDirectoryName(destination);
                    if (!string.IsNullOrEmpty(parent))
                        Directory.CreateDirectory(parent);
                    if (File.Exists(destination) || Directory.Exists(destination))
                        throw new IOException("The extraction destination already exists: " + destination);

                    long bytesWritten = 0;
                    using (Stream input = archive.OpenEntry(entry))
                    using (var output = new FileStream(destination, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                    {
                        var buffer = new byte[CopyBufferSize];
                        int read;
                        while ((read = input.Read(buffer, 0, buffer.Length)) > 0)
                        {
                            bytesWritten += read;
                            totalBytes += read;
                            if (bytesWritten > MaxExtractedEntryBytes)
                                throw new InvalidDataException(
                                    "An extracted entry exceeded the 1-GiB per-file safety limit: " + entry.Name
                                );
                            if (totalBytes > MaxExtractedTotalBytes)
                                throw new InvalidDataException(
                                    "The selected extraction exceeded the 16-GiB total safety limit."
                                );
                            output.Write(buffer, 0, read);
                        }
                    }

                    ++writtenFiles;
                    string relativeOutput = destination.Substring(
                        outputRoot.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar).Length
                    ).TrimStart(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
                    extracted.Add(new
                    {
                        name = entry.Name,
                        output = relativeOutput.Replace('\\', '/'),
                        bytes = bytesWritten
                    });
                }
            }

            Write(new
            {
                success = true,
                operation = "extract-selected",
                archive = fullArchivePath,
                output_folder = outputRoot,
                files_extracted = writtenFiles,
                total_bytes = totalBytes,
                files = extracted
            });
            return 0;
        }

        private static string NormalizeArchiveName(string name)
        {
            string normalized = name.Replace('\\', '/');
            if (Path.IsPathRooted(name) || normalized.StartsWith("/", StringComparison.Ordinal) ||
                normalized.IndexOf(':') >= 0 || normalized.IndexOf('\0') >= 0)
                throw new InvalidDataException("The archive contains a rooted or invalid entry path.");

            string[] parts = normalized.Split('/');
            if (parts.Any(part => part.Length == 0 || part == "." || part == ".."))
                throw new InvalidDataException("The archive contains an unsafe entry path.");

            return string.Join("/", parts);
        }

        private static void EnsureSafeOutputRoot(string outputRoot)
        {
            if (Directory.Exists(outputRoot))
            {
                var attributes = File.GetAttributes(outputRoot);
                if ((attributes & FileAttributes.ReparsePoint) != 0)
                    throw new InvalidDataException("The extraction output folder must not be a symbolic link.");
                if (Directory.EnumerateFileSystemEntries(outputRoot).Any())
                    throw new IOException("The extraction output folder must be empty.");
            }
            else
            {
                Directory.CreateDirectory(outputRoot);
            }
        }

        private static string BuildSafeDestination(string root, string relativeName)
        {
            string destination = Path.GetFullPath(
                Path.Combine(root, relativeName.Replace('/', Path.DirectorySeparatorChar))
            );
            string prefix = root.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar)
                + Path.DirectorySeparatorChar;
            if (!destination.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("An archive entry would escape the extraction folder.");
            return destination;
        }

        private static void EnsureNoReparsePointParents(string root, string destination)
        {
            string relative = destination.Substring(
                root.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar).Length
            ).TrimStart(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);

            string current = root;
            string[] parts = relative.Split(Path.DirectorySeparatorChar);
            for (int i = 0; i < parts.Length - 1; ++i)
            {
                current = Path.Combine(current, parts[i]);
                if (Directory.Exists(current))
                {
                    if ((File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0)
                        throw new InvalidDataException("An extraction path traverses a symbolic link.");
                }
                else if (File.Exists(current))
                {
                    throw new IOException("An extraction folder conflicts with an existing file.");
                }
            }
        }

        private static void Write(object value)
        {
            Console.WriteLine(Json.Serialize(value));
        }
    }
}
