using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Threading.Tasks;
using System.IO;
using System.Security.Cryptography;
using System.Runtime.InteropServices.ComTypes;
using System.Collections;
using System.Reflection.Emit;
using System.Xml.Linq;
using KotoBridge.EngineCore.Malie.MseLib.classes;
using System.Text.RegularExpressions;
using System.Net.NetworkInformation;

namespace KotoBridge.EngineCore.Malie.MseLib
{
    public class MSEScript
    {
        private uint Magic { get; set; }
        private byte[] Trailer { get; set; } = Array.Empty<byte>();
        private readonly VMParser parser;
        public List<StringItem> DataStrings { get; set; }
        public List<VarItem> Vars { get; private set; }
        public List<FunctionItem> Functions { get; private set; }
        public List<LabelItem> Labels { get; private set; }
        public List<Chapter> Chapters { get; private set; }
        public List<BaseCommand> Commands { get; private set; }
        public List<LineItem> Strings { get; private set; }
        public MSEScript(byte[] data)
        {
            if (data == null)
                throw new ArgumentNullException(nameof(data));
            if (data.Length < 32 || data.Length > 512 * 1024 * 1024)
                throw new InvalidDataException("Malie EXEC size is outside the supported safety limits.");

            var parser = new VMParser(data);
            this.parser = parser;
            Magic = parser.Magic;
            Trailer = parser.Trailer;
            Vars = parser.Vars;
            Functions = parser.Functions;
            Labels = parser.Labels;
            Chapters = parser.Chapters;
            Commands = parser.Commands;
            DataStrings = parser.DataStrings;
            Strings = parser.Strings;
            //var disasm = parser.Disasm;
            //using(var writer =new StreamWriter("disasm.txt", false, Encoding.UTF8))
            //{
            //    for(int i = 0;i < disasm.Count; i++)
            //    {
            //        var command = Commands[i];
            //        var item = disasm[i];
            //        writer.WriteLine($"{i}:{command.Offset:X}:{item}");
            //    }
            //}
        }
        public MSEScript(string filename) : this(File.ReadAllBytes(filename))
        {
        }
        private void WriteVars(BinaryWriter writer)
        {
            writer.Write(Vars.Count);
            foreach (var varItem in Vars)
            {
                var bytes = Encoding.Unicode.GetBytes(varItem.Name + '\0');
                writer.Write((uint)(bytes.Length | 0x80000000));
                writer.Write(bytes);
                foreach (var parameter in varItem.Parameters)
                {
                    writer.Write(parameter);
                }
            }
        }
        private void WriteFunctions(BinaryWriter writer)
        {
            writer.Write(Magic);
            writer.Write(Functions.Count);
            foreach (var functionItem in Functions)
            {
                var bytes = Encoding.Unicode.GetBytes(functionItem.Name + '\0');
                if(writer.BaseStream.Position > 0x6a30)
                {

                }
                writer.Write((uint)(bytes.Length | 0x80000000));
                writer.Write(bytes);
                writer.Write(functionItem.Id);
                writer.Write(functionItem.Reserved0);
                writer.Write(functionItem.Command.Offset);
                //writer.Write(pair.Value.VMCodeOffset);
            }
        }
        private void WriteLabels(BinaryWriter writer)
        {
            writer.Write(Labels.Count);
            foreach (var label in Labels)
            {
                var bytes = Encoding.Unicode.GetBytes(label.Name + '\0');
                writer.Write((uint)(bytes.Length | 0x80000000));
                writer.Write(bytes);
                writer.Write(label.Command.Offset);
                //writer.Write(pair.Value.VMCodeOffset);
            }
        }
        private void WriteTitles(BinaryWriter writer)
        {
            WriteVars(writer);
            WriteFunctions(writer);
            WriteLabels(writer);
        }
        private static readonly Regex regex = new Regex(@"\a\u0001.*\n.*");
        public uint CalcDataStringsLength()
        {
            uint offset = 0;
            foreach (var stringItem in DataStrings)
            {
                stringItem.Offset = offset;
                var line = stringItem.Dump().Replace("[NAME]", "\a\f1\0") + "\0";
                var bytes = Encoding.Unicode.GetBytes(line);
                offset += (uint)bytes.Length;
                if (regex.IsMatch(line))
                {
                    offset += sizeof(ushort);
                }
            }
            return offset;
        }
        public void WriteDataStrings(BinaryWriter writer,uint dataLength)
        {
            writer.Write(dataLength);
            foreach (var stringItem in DataStrings)
            {
                var line = stringItem.Dump().Replace("[NAME]", "\a\f1\0") + "\0";
                var bytes = Encoding.Unicode.GetBytes(line);
                writer.Write(bytes);
                if (regex.IsMatch(line))
                {
                    writer.Write((ushort)0);
                }
            }
        }
        public uint CalCodeLength()
        {
            uint offset = 0;
            foreach (var command in Commands)
            {
                command.Offset = offset;
                offset += command.Length;
            }
            return offset;
        }
        public void WriteCode(BinaryWriter writer,uint codeLength)
        {
            writer.Write(codeLength);
            foreach (var command in Commands)
            {
                command.Write(writer);
            }
        }
        public void WriteStrings(BinaryWriter writer)
        {
            writer.Write(Strings.Count);
            var offset = 0;
            var lines = new List<byte[]>();
            foreach (var lineItem in Strings)
            {
                writer.Write(offset);
                var text = (lineItem.IsModified ? lineItem.Dump() : lineItem.OriginalRaw) + '\0';
                var line = Encoding.Unicode.GetBytes(text);
                lines.Add(line);
                writer.Write(line.Length - sizeof(ushort));
                offset += line.Length;
            }
            writer.Write(offset);
            foreach (var line in lines)
            {
                writer.Write(line);
            }
        }
        private static byte[] EncodeDataString(StringItem stringItem)
        {
            var line = stringItem.Dump().Replace("[NAME]", "\a\f1\0") + "\0";
            var bytes = Encoding.Unicode.GetBytes(line);
            if (regex.IsMatch(line))
            {
                Array.Resize(ref bytes, bytes.Length + sizeof(ushort));
            }
            return bytes;
        }

        private static void CompareSection(byte[] rebuilt, byte[] source, long sourceStart, long sourceLength, string label)
        {
            long limit = Math.Min(rebuilt.LongLength, sourceLength);
            long i = 0;
            while (i < limit && rebuilt[i] == source[sourceStart + i]) i++;
            if (i == limit && rebuilt.LongLength == sourceLength)
                return;
            throw new InvalidDataException(
                $"The Malie {label} do not rebuild byte-for-byte (first difference at file offset 0x{sourceStart + i:X}; " +
                $"rebuilt {rebuilt.LongLength:N0} bytes, original {sourceLength:N0}). Editing names/choices in this variant is not supported.");
        }

        private byte[] BuildTitles()
        {
            using var ms = new MemoryStream();
            using var w = new BinaryWriter(ms);
            WriteTitles(w);
            w.Flush();
            return ms.ToArray();
        }

        private byte[] BuildCode()
        {
            uint codeLength = CalCodeLength();
            using var ms = new MemoryStream();
            using var w = new BinaryWriter(ms);
            WriteCode(w, codeLength);
            w.Flush();
            return ms.ToArray();
        }

        // Rebuilds the variable/function/label tables and the VM code from the parsed model with every
        // string at its original offset, and requires them to equal the original bytes. Needed only
        // before a data-string (name/choice) edit moves offsets; dialogue edits never touch these sections.
        public void VerifyRebuildFidelity()
        {
            foreach (var item in DataStrings)
                item.Offset = item.OriginalOffset;
            byte[] code = BuildCode(); // also assigns command offsets used by the tables
            byte[] titles = BuildTitles();
            byte[] source = parser.Source;
            CompareSection(titles, source, 0, parser.TitlesEnd, "variable/function/label tables");
            long codeFieldStart = (long)parser.VMDataOffset + parser.VMDataLength;
            CompareSection(code, source, codeFieldStart, parser.StringsStart - codeFieldStart, "VM code");
        }

        private void WriteEditedPrefix(BinaryWriter writer)
        {
            byte[] source = parser.Source;
            VerifyRebuildFidelity();

            long dataStart = parser.VMDataOffset;
            long dataLength = parser.VMDataLength;
            var region = new MemoryStream();
            long cursor = 0;
            StringItem container = null;
            long containerEnd = 0;
            uint containerNew = 0;
            foreach (var item in DataStrings.OrderBy(x => x.OriginalOffset).ToList())
            {
                long start = item.OriginalOffset;
                long end = Math.Min(start + item.RawLength, dataLength);
                bool changed = !string.Equals(item.Text, item.OriginalText, StringComparison.Ordinal);
                if (start < cursor)
                {
                    // Points inside a string that was already emitted.
                    if (changed || container == null || ContainerChanged(container))
                        throw new InvalidDataException("Malie data strings overlap in the VM data block; editing them is not supported.");
                    item.Offset = containerNew + (uint)(start - container.OriginalOffset);
                    continue;
                }
                region.Write(source, (int)(dataStart + cursor), (int)(start - cursor));
                item.Offset = (uint)region.Length;
                if (changed)
                {
                    byte[] encoded = EncodeDataString(item);
                    region.Write(encoded, 0, encoded.Length);
                }
                else
                {
                    region.Write(source, (int)(dataStart + start), (int)(end - start));
                }
                cursor = end;
                container = item;
                containerEnd = end;
                containerNew = item.Offset;
            }
            region.Write(source, (int)(dataStart + cursor), (int)(dataLength - cursor));

            uint codeLength = CalCodeLength();
            WriteTitles(writer);
            writer.Write((uint)region.Length);
            writer.Write(region.ToArray());
            WriteCode(writer, codeLength);
        }

        private static bool ContainerChanged(StringItem item) =>
            !string.Equals(item.Text, item.OriginalText, StringComparison.Ordinal);

        public byte[] Save()
        {
            byte[] source = parser.Source;
            bool dataChanged = DataStrings.Any(ContainerChanged);
            bool stringsChanged = Strings.Any(line => line.IsModified);

            using (var stream = new MemoryStream())
            using (var writer = new BinaryWriter(stream))
            {
                if (dataChanged)
                    WriteEditedPrefix(writer);
                else
                    writer.Write(source, 0, (int)parser.StringsStart);

                if (stringsChanged)
                    WriteStrings(writer);
                else
                    writer.Write(source, (int)parser.StringsStart, (int)(parser.StringsEnd - parser.StringsStart));

                if (Trailer.Length > 0)
                    writer.Write(Trailer);
                writer.Flush();
                return stream.ToArray();
            }
        }
        public void Save(string fileName)
        {
            File.WriteAllBytes(fileName, Save().ToArray());
        }
    }
}
