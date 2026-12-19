using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;
using KotoBridge.EngineCore.Malie.MseLib;
using KotoBridge.EngineCore.Malie.MseLib.classes;

namespace KotoBridge.EngineHost;

internal sealed record MalieTranslationRow(
    [property: JsonPropertyName("kind")] string Kind,
    [property: JsonPropertyName("index")] int Index,
    [property: JsonPropertyName("source")] string Source,
    [property: JsonPropertyName("target")] string Target,
    [property: JsonPropertyName("context")] string? Context = null,
    [property: JsonPropertyName("tag")] string? Tag = null,
    [property: JsonPropertyName("voice")] string? Voice = null);

internal static class MalieVmProtocol
{
    private const long MaximumExecBytes = 512L * 1024 * 1024;
    private const int MaximumRows = 500_000;
    private const int MaximumJsonLineLength = 8 * 1024 * 1024;

    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        PropertyNameCaseInsensitive = true
    };

    public static int Extract(string inputExec, string outputJsonl)
    {
        string source = Path.GetFullPath(inputExec);
        string destination = Path.GetFullPath(outputJsonl);
        EnsureRegularNonLinkedFile(source, "EXEC source");
        EnsureDifferentPath(source, destination);
        byte[] original = ReadExec(source);
        MSEScript script = ParseAndVerifyOriginal(original, "source EXEC");

        var speakerContext = new Dictionary<LineItem, string>();
        foreach (Chapter chapter in script.Chapters)
        {
            foreach (ChapterString item in chapter.Strings)
            {
                var parts = new List<string>();
                if (!string.IsNullOrWhiteSpace(chapter.Title))
                    parts.Add("Chapter: " + chapter.Title);
                if (!string.IsNullOrWhiteSpace(item.Name))
                    parts.Add("Speaker: " + item.Name);
                if (parts.Count > 0)
                    speakerContext[item.Line] = string.Join(" · ", parts);
            }
        }

        var rows = new List<MalieTranslationRow>();
        for (int index = 0; index < script.Strings.Count; index++)
        {
            LineItem item = script.Strings[index];
            string sourceText = item.Text ?? string.Empty;
            if (string.IsNullOrWhiteSpace(sourceText))
                continue;

            string context = "Malie dialogue";
            if (speakerContext.TryGetValue(item, out string? speaker))
                context += " · " + speaker;
            if (!string.IsNullOrWhiteSpace(item.Voice))
                context += " · Voice: " + item.Voice;

            rows.Add(new MalieTranslationRow(
                "dialogue", index, sourceText, string.Empty, context, null, item.Voice));
        }

        for (int index = 0; index < script.DataStrings.Count; index++)
        {
            StringItem item = script.DataStrings[index];
            if (item.Tag is not (StringTag.Name or StringTag.Select))
                continue;

            string sourceText = item.Text ?? string.Empty;
            if (string.IsNullOrWhiteSpace(sourceText))
                continue;

            string tag = item.Tag.ToString();
            string context = item.Tag == StringTag.Name
                ? "Malie character name"
                : "Malie choice";
            rows.Add(new MalieTranslationRow(
                "data", index, sourceText, string.Empty, context, tag));
        }

        // UI text that lives inside script tags rather than in its own string:
        //   <chapter name='...'>   chapter titles (save/chapter menus)
        //   <char ... wb-name='...'>   speaker nameplates
        //   <SELECT SRC=.. TEXT='...'>   choice text
        for (int index = 0; index < script.DataStrings.Count; index++)
        {
            StringItem item = script.DataStrings[index];
            string text = item.Text ?? string.Empty;
            string? attribute = AttributeFor(item.Tag);
            if (attribute is null || !text.StartsWith('<'))
                continue;
            Match match = AttributeRegex(attribute).Match(text);
            if (!match.Success)
                continue;
            string value = match.Groups["value"].Value;
            if (string.IsNullOrWhiteSpace(value) || !value.Any(ch => ch > 127))
                continue;
            string role = attribute switch
            {
                "name" => "Malie chapter title",
                "wb-name" => "Malie character nameplate",
                _ => "Malie choice text"
            };
            rows.Add(new MalieTranslationRow(
                "data", index, value, string.Empty, role, "attr:" + attribute));
        }

        if (rows.Count == 0)
            throw new InvalidDataException(
                "This EXEC parsed and round-tripped, but no dialogue, character-name, or choice strings were identified.");

        Directory.CreateDirectory(Path.GetDirectoryName(destination)!);
        using (var stream = new FileStream(destination, FileMode.CreateNew, FileAccess.Write, FileShare.None))
        using (var writer = new StreamWriter(stream, new UTF8Encoding(false)))
        {
            foreach (MalieTranslationRow row in rows)
            {
                writer.WriteLine(JsonSerializer.Serialize(row, JsonOptions));
            }
        }

        WriteJson(new
        {
            success = true,
            operation = "malie-extract",
            rows = rows.Count,
            dialogue = rows.Count(row => row.Kind == "dialogue"),
            names_and_choices = rows.Count(row => row.Kind == "data"),
            ui_attributes = rows.Count(row => row.Tag != null && row.Tag.StartsWith("attr:")),
            source_bytes = original.Length,
            source_sha256 = Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(original)).ToLowerInvariant()
        });
        return 0;
    }

    public static int Insert(string inputExec, string inputJsonl, string outputExec)
    {
        string source = Path.GetFullPath(inputExec);
        string translations = Path.GetFullPath(inputJsonl);
        string destination = Path.GetFullPath(outputExec);
        EnsureRegularNonLinkedFile(source, "EXEC source");
        EnsureRegularNonLinkedFile(translations, "translation rows");
        EnsureDifferentPath(source, destination);

        byte[] original = ReadExec(source);
        MSEScript script = ParseAndVerifyOriginal(original, "source EXEC");
        List<MalieTranslationRow> rows = ReadRows(translations);
        if (rows.Count == 0)
            throw new InvalidDataException("The translation file contains no rows.");

        var seen = new HashSet<string>(StringComparer.Ordinal);
        int applied = 0;
        foreach (MalieTranslationRow row in rows)
        {
            if (row.Index < 0 || string.IsNullOrWhiteSpace(row.Kind))
                throw new InvalidDataException("A Malie translation row has an invalid kind or index.");
            if (string.IsNullOrWhiteSpace(row.Target))
                continue;

            string key = row.Kind + ":" + row.Index.ToString(System.Globalization.CultureInfo.InvariantCulture)
                + ":" + (row.Tag ?? string.Empty);
            if (!seen.Add(key))
                throw new InvalidDataException($"A duplicate Malie translation row was supplied: {key}.");

            switch (row.Kind)
            {
                case "dialogue":
                    if (row.Index >= script.Strings.Count)
                        throw new InvalidDataException($"Malie dialogue index is outside the source table: {row.Index}.");
                    LineItem line = script.Strings[row.Index];
                    if (!string.Equals(line.Text, row.Source, StringComparison.Ordinal))
                        throw new InvalidDataException($"Malie dialogue changed since extraction at row {row.Index}.");
                    line.SetTextPreservingLineBreaks(row.Target);
                    break;

                case "data":
                    if (row.Index >= script.DataStrings.Count)
                        throw new InvalidDataException($"Malie data-string index is outside the source table: {row.Index}.");
                    StringItem data = script.DataStrings[row.Index];
                    if (row.Tag is not null && row.Tag.StartsWith("attr:", StringComparison.Ordinal))
                    {
                        string attribute = row.Tag.Substring(5);
                        if (!string.Equals(AttributeFor(data.Tag), attribute, StringComparison.Ordinal))
                            throw new InvalidDataException($"Malie tag-attribute role changed since extraction at row {row.Index}.");
                        Match attributeMatch = AttributeRegex(attribute).Match(data.Text ?? string.Empty);
                        if (!attributeMatch.Success || !string.Equals(attributeMatch.Groups["value"].Value, row.Source, StringComparison.Ordinal))
                            throw new InvalidDataException($"Malie tag attribute changed since extraction at row {row.Index}.");
                        Group valueGroup = attributeMatch.Groups["value"];
                        string safe = SanitizeAttributeValue(row.Target);
                        if (safe.Length == 0)
                            throw new InvalidDataException($"The translation for Malie tag attribute row {row.Index} is empty after removing characters that would break the tag.");
                        string oldText = data.Text!;
                        data.Text = oldText.Substring(0, valueGroup.Index) + safe + oldText.Substring(valueGroup.Index + valueGroup.Length);
                        break;
                    }
                    if (data.Tag is not (StringTag.Name or StringTag.Select))
                        throw new InvalidDataException($"Malie data-string row {row.Index} is not a translatable name or choice.");
                    if (!string.Equals(data.Tag.ToString(), row.Tag, StringComparison.Ordinal))
                        throw new InvalidDataException($"Malie data-string role changed since extraction at row {row.Index}.");
                    if (!string.Equals(data.Text, row.Source, StringComparison.Ordinal))
                        throw new InvalidDataException($"Malie data-string changed since extraction at row {row.Index}.");
                    data.Text = row.Target;
                    break;

                default:
                    throw new InvalidDataException($"Unknown Malie translation row kind: {row.Kind}.");
            }

            applied++;
        }

        if (applied == 0)
            throw new InvalidDataException("No non-empty Malie translations were supplied.");

        byte[] rebuilt = script.Save();
        if (rebuilt.SequenceEqual(original))
            throw new InvalidDataException("The translated EXEC is byte-identical to the original; no script changes were written.");

        // The parser must be able to read the rebuilt file and produce the
        // exact same bytes again before anything is staged for patch output.
        MSEScript reparsed = ParseAndVerifyOriginal(rebuilt, "rebuilt EXEC");
        if (reparsed.Strings.Count != script.Strings.Count ||
            reparsed.Strings.Where((line, i) => !string.Equals(line.Dump(), script.Strings[i].Dump(), StringComparison.Ordinal)).Any())
            throw new InvalidDataException("The rebuilt EXEC does not re-read to the same dialogue table; refusing to stage it.");

        Directory.CreateDirectory(Path.GetDirectoryName(destination)!);
        if (File.Exists(destination))
            throw new IOException("The destination EXEC already exists; refusing to overwrite a staged file.");

        string temporary = destination + ".kotobridge-" + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            File.WriteAllBytes(temporary, rebuilt);
            byte[] written = File.ReadAllBytes(temporary);
            if (!written.SequenceEqual(rebuilt))
                throw new IOException("The staged EXEC did not match the validated rebuilt bytes.");
            File.Move(temporary, destination);
        }
        finally
        {
            if (File.Exists(temporary))
                File.Delete(temporary);
        }

        WriteJson(new
        {
            success = true,
            operation = "malie-insert",
            rows_applied = applied,
            original_bytes = original.Length,
            output_bytes = rebuilt.Length,
            output_sha256 = Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(rebuilt)).ToLowerInvariant()
        });
        return 0;
    }

    private static string? AttributeFor(StringTag tag) => tag switch
    {
        StringTag.Chapter => "name",
        StringTag.None => "wb-name",
        StringTag.Select => "TEXT",
        _ => null
    };

    private static System.Text.RegularExpressions.Regex AttributeRegex(string attribute) =>
        new(@"(?<![\w-])" + System.Text.RegularExpressions.Regex.Escape(attribute) + @"=(?<quote>['""])(?<value>.*?)\k<quote>",
            System.Text.RegularExpressions.RegexOptions.Singleline | System.Text.RegularExpressions.RegexOptions.CultureInvariant);

    // A value sits between quotes inside a tag, so quotes and angle brackets (and line breaks)
    // cannot appear in it. Typographic quotes keep an apostrophe readable.
    private static string SanitizeAttributeValue(string value) =>
        value.Replace('\'', '\u2019').Replace('"', '\u201D').Replace("<", "").Replace(">", "")
             .Replace("\r", " ").Replace("\n", " ").Trim();

    private static List<MalieTranslationRow> ReadRows(string path)
    {
        var rows = new List<MalieTranslationRow>();
        using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
        if (stream.Length > 128L * 1024 * 1024)
            throw new InvalidDataException("The Malie translation rows file exceeds the 128 MiB safety limit.");

        using var reader = new StreamReader(stream, Encoding.UTF8, true);
        string? line;
        while ((line = reader.ReadLine()) is not null)
        {
            if (line.Length == 0)
                continue;
            if (line.Length > MaximumJsonLineLength)
                throw new InvalidDataException("A Malie translation row exceeds the 8 MiB line limit.");
            MalieTranslationRow? row = JsonSerializer.Deserialize<MalieTranslationRow>(line, JsonOptions);
            if (row is null)
                throw new InvalidDataException("A Malie translation row could not be decoded.");
            rows.Add(row);
            if (rows.Count > MaximumRows)
                throw new InvalidDataException("The Malie translation rows exceed the 500,000-row safety limit.");
        }
        return rows;
    }

    private static MSEScript ParseAndVerifyOriginal(byte[] data, string label)
    {
        MSEScript script;
        try
        {
            script = new MSEScript(data);
        }
        catch (Exception ex) when (ex is not OutOfMemoryException)
        {
            int head = Math.Min(32, data.Length);
            string headHex = BitConverter.ToString(data, 0, head).Replace('-', ' ');
            string detail = string.IsNullOrWhiteSpace(ex.Message) ? ex.GetType().Name : ex.Message;
            throw new InvalidDataException(
                $"The {label} ({data.Length:N0} bytes, first {head} bytes: {headHex}) could not be read as a Malie VM script: {detail}", ex);
        }
        byte[] roundTrip = script.Save();
        if (!roundTrip.SequenceEqual(data))
        {
            int limit = Math.Min(roundTrip.Length, data.Length);
            int firstDiff = 0;
            while (firstDiff < limit && roundTrip[firstDiff] == data[firstDiff]) firstDiff++;
            throw new InvalidDataException(
                $"The {label} does not pass the Malie VM byte-for-byte round-trip check " +
                $"(original {data.Length:N0} bytes, rebuilt {roundTrip.Length:N0}, first difference at offset 0x{firstDiff:X}). " +
                "This game variant is not enabled for patching.");
        }
        return script;
    }

    private static byte[] ReadExec(string path)
    {
        var info = new FileInfo(path);
        if (info.Length < 32 || info.Length > MaximumExecBytes)
            throw new InvalidDataException("The Malie EXEC file is outside the supported 32-byte to 512-MiB size range.");
        return File.ReadAllBytes(path);
    }

    private static void EnsureRegularNonLinkedFile(string path, string label)
    {
        if (!File.Exists(path))
            throw new FileNotFoundException($"The {label} does not exist.", path);
        FileAttributes attributes = File.GetAttributes(path);
        if ((attributes & (FileAttributes.ReparsePoint | FileAttributes.Directory | FileAttributes.Device)) != 0)
            throw new InvalidDataException($"The {label} must be a regular, non-linked file.");
    }

    private static void EnsureDifferentPath(string source, string destination)
    {
        StringComparison comparison = OperatingSystem.IsWindows()
            ? StringComparison.OrdinalIgnoreCase
            : StringComparison.Ordinal;
        if (string.Equals(source, destination, comparison))
            throw new InvalidOperationException("Malie parsing never writes over the original EXEC file.");
    }

    private static void WriteJson(object value) =>
        Console.WriteLine(JsonSerializer.Serialize(value, JsonOptions));
}
