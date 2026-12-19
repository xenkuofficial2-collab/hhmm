using KotoBridge.EngineCore.Malie.MseLib.classes;
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;

namespace KotoBridge.EngineCore.Malie.MseLib
{
    internal class VMParser
    {
        public uint Magic { get; set; }
        public uint VMDataOffset { get; set; }
        public uint VMDataLength { get; set; }
        public uint VMCodeOffset { get; set; }
        public uint VMCodeLength { get; set; }
        public List<VarItem> Vars { get; private set; }
        public List<FunctionItem> Functions { get; private set; }
        public Dictionary<string, FunctionItem> FunctionsByName { get; private set; }
        public Dictionary<uint, FunctionItem> FunctionsById { get; private set; }
        public List<LabelItem> Labels { get; private set; }
        public Dictionary<string, LabelItem> LabelsByName { get; private set; }
        public List<StringItem> DataStrings { get; set; }
        public Dictionary<uint, StringItem> DataStringsByOffset { get; private set; }
        public List<Chapter> Chapters { get; private set; }
        public List<BaseCommand> Commands { get; private set; }
        public Dictionary<uint,BaseCommand> CommandsTable { get; private set; }
        public List<LineItem> Strings { get; private set; }
        public List<string> Disasm { get; private set; }
        // Bytes after the end of the dialogue-string payload (alignment/padding in some
        // editions). Kept verbatim so a rebuilt EXEC round-trips byte-for-byte.
        public byte[] Trailer { get; private set; } = Array.Empty<byte>();
        public byte[] Source { get; private set; }
        // Section boundaries in the original file.
        public long TitlesEnd { get; private set; }     // offset of the VM-data length field
        public long StringsStart { get; private set; }  // first byte after the VM code block
        public long StringsEnd { get; private set; }    // first byte after the dialogue-string payload
        public VMParser(byte[] data)
        {
            Source = data;
            using (var reader = new BinaryReader(new MemoryStream(data)))
            {
                ReadTitles(reader);
                TitlesEnd = reader.BaseStream.Position;
                ReadVMData(reader);
                var chapterNames = new List<string>();
                var chapterIndex = new List<uint>();
                var moji = ReadCode(reader, chapterNames, chapterIndex);
                ReadStrings(reader);
                CreateChapters(moji, chapterNames, chapterIndex);
                DataStrings = DataStrings.OrderBy(x => x.Offset).ToList();
            }
        }
        public VMParser(string filename) : this(File.ReadAllBytes(filename))
        {

        }
        private void CreateChapters(List<ChapterStringConfig> moji, List<string> chapterNames, List<uint> chapterIndex)
        {
            var chapterRegion = chapterIndex.Skip(1).Append((uint)moji.Count).ToList();
            var chapters = new List<Chapter>();
            for (int i = 0; i < chapterIndex.Count; i++)
            {
                var index = chapterIndex[i];
                string title = i < chapterNames.Count ? chapterNames[i] : $"Chapter {i + 1}";
                var endIndex = Math.Min((int)chapterRegion[i], moji.Count);
                var lines = new List<ChapterString>();
                for (var j = (int)index; j < endIndex; j++)
                {
                    var name = moji[j].Name;
                    // Some _ms_message calls carry a string pointer or id instead of a dialogue-table
                    // index; they have no entry in the dialogue table, so there is nothing to translate.
                    if (moji[j].Index >= (uint)Strings.Count)
                        continue;
                    var text = Strings[(int)moji[j].Index];
                    lines.Add(new ChapterString(name, text));
                }
                chapters.Add(new Chapter(title, lines,(int)index,endIndex));
            }
            Chapters = chapters;
        }
        private static InvalidDataException BadLength(BinaryReader reader, string table, int index, int count, uint value)
        {
            long position = reader.BaseStream.Position - 4;
            return new InvalidDataException(
                $"Malie {table} table, entry {index + 1} of {count}: expected a name-length word with 0x80 in its top byte, " +
                $"found 0x{value:X8} at file offset 0x{position:X}. This EXEC is probably not in the Malie VM layout this parser reads " +
                "(wrong decryption, an extra compression/obfuscation layer, or a newer script format).");
        }

        private const int MaximumTableItems = 1_000_000;

        // Real scripts occasionally pop more than the simplified stack model pushed
        // (the model only tracks what the dialogue extraction needs), so an empty stack
        // must read as 0 instead of aborting the whole file.
        private static uint PopOrZero(Stack<uint> stack) => stack.Count > 0 ? stack.Pop() : 0u;
        private static uint PeekOrZero(Stack<uint> stack) => stack.Count > 0 ? stack.Peek() : 0u;

        private static int ReadBoundedCount(BinaryReader reader, string tableName)
        {
            uint count = reader.ReadUInt32();
            if (count > MaximumTableItems)
                throw new InvalidDataException($"Malie {tableName} table count is not plausible: {count}.");
            return (int)count;
        }

        private static void EnsureAvailable(BinaryReader reader, long byteCount, string fieldName)
        {
            if (byteCount < 0 || reader.BaseStream.Position < 0 ||
                reader.BaseStream.Position > reader.BaseStream.Length - byteCount)
                throw new InvalidDataException($"Malie {fieldName} extends beyond the EXEC file.");
        }

        private void ReadVars(BinaryReader reader)
        {
            var count = ReadBoundedCount(reader, "variable");
            Vars = new List<VarItem>();
            for (int i = 0; i < count; i++)
            {
                var length = reader.ReadUInt32();
                if ((length >> 24) != 0x80)
                {
                    throw BadLength(reader, "variable", i, count, length);
                }
                length &= 0x7fFFFFFF;
                EnsureAvailable(reader, length, "variable name");
                var bytes = reader.ReadBytes((int)length);
                if (bytes.Length != (int)length)
                    throw new InvalidDataException("Truncated Malie variable name.");
                var name = Encoding.Unicode.GetString(bytes).TrimEnd('\0');
                var parameters = new List<uint>();
                while (true)
                {
                    var flag = reader.ReadUInt32();
                    parameters.Add(flag);
                    if (flag == 0)
                    {
                        break;
                    }
                    var value = reader.ReadUInt32();
                    parameters.Add(value);
                }
                for (int j = 0; j < 4; j++)
                {
                    var value = reader.ReadUInt32();
                    parameters.Add(value);
                }
                var varItem = new VarItem { Name = name, Parameters = parameters };
                Vars.Add(varItem);
            }
        }
        private void ReadFunctions(BinaryReader reader)
        {
            Magic = reader.ReadUInt32();
            var count = ReadBoundedCount(reader, "function");
            FunctionsByName = new Dictionary<string, FunctionItem>();
            FunctionsById = new Dictionary<uint, FunctionItem>();
            Functions = new List<FunctionItem>();
            for (int i = 0; i < count; i++)
            {
                var length = reader.ReadUInt32();
                if ((length >> 24) != 0x80)
                {
                    throw BadLength(reader, "function", i, count, length);
                }
                length &= 0x7FFFFFFF;
                EnsureAvailable(reader, (long)length + 12, "function record");
                var nameBytes = reader.ReadBytes((int)length);
                if (nameBytes.Length != (int)length)
                    throw new InvalidDataException("Truncated Malie function name.");

                var function = new FunctionItem
                {
                    Name = Encoding.Unicode.GetString(nameBytes).TrimEnd('\0'),
                    Id = reader.ReadUInt32(),
                    Reserved0 = reader.ReadUInt32(),
                    VMCodeOffset = reader.ReadUInt32()
                };
                FunctionsByName.Add(function.Name, function);
                FunctionsById.Add(function.Id, function);
                Functions.Add(function);
            }
        }
        private void ReadLabels(BinaryReader reader)
        {
            var count = ReadBoundedCount(reader, "label");
            LabelsByName = new Dictionary<string, LabelItem>();
            Labels = new List<LabelItem>();
            for (int i = 0; i < count; i++)
            {
                var length = reader.ReadUInt32();
                if ((length >> 24) != 0x80)
                {
                    throw BadLength(reader, "label", i, count, length);
                }

                length &= 0x7FFFFFFF;
                EnsureAvailable(reader, (long)length + 4, "label record");
                var nameBytes = reader.ReadBytes((int)length);
                if (nameBytes.Length != (int)length)
                    throw new InvalidDataException("Truncated Malie label name.");
                var label = new LabelItem
                {
                    Name = Encoding.Unicode.GetString(nameBytes).TrimEnd('\0'),
                    VMCodeOffset = reader.ReadUInt32()
                };
                LabelsByName.Add(label.Name, label);
                Labels.Add(label);
            }
        }
        private void ReadTitles(BinaryReader reader)
        {
            ReadVars(reader);
            ReadFunctions(reader);
            ReadLabels(reader);
        }
        private string ReadString(BinaryReader reader)
        {
            var start = reader.BaseStream.Position;
            while (reader.ReadUInt16() != 0)
            {
            }
            var end = reader.BaseStream.Position;
            reader.BaseStream.Position = start;
            var length = (int)(end - start);
            var bytes = reader.ReadBytes(length);
            var text = Encoding.Unicode.GetString(bytes).TrimEnd('\0');
            if (text == "\a\f1")
            {
                text = "[NAME]" + ReadString(reader);
            }
            return text;
        }
        private void ReadVMData(BinaryReader reader)
        {
            VMDataLength = reader.ReadUInt32();
            EnsureAvailable(reader, VMDataLength, "VM data");
            VMDataOffset = checked((uint)reader.BaseStream.Position);
            reader.BaseStream.Position += VMDataLength;
            //DataStrings = new List<StringItem>();
            //string text = null;
            //while (text != "■シナリオ終了\n")
            //{
            //    var start = (uint)reader.BaseStream.Position;
            //    var offset = start - VMDataOffset;
            //    text = ReadString(reader);
            //    var stringItem = new StringItem(text, offset);
            //    DataStrings.Add(stringItem);
            //};
            //if(reader.BaseStream.Position != VMDataOffset + VMDataLength)
            //{
            //    reader.BaseStream.Position = VMDataOffset + VMDataLength;
            //}
        }
        static string ExtractValue(string input, string pattern)
        {
            Match match = Regex.Match(input, pattern);
            if (match.Success)
            {
                return match.Groups[1].Value;
            }
            else
            {
                return null;
            }
        }
        private void ParseJmpTable(BinaryReader reader, List<uint> jmpTable, long end, ref uint pParma, ref StringItem pLastString, Stack<uint> vmStack, List<IJmpCommand> jumps)
        {
            var MALIE_END = FunctionsByName["MALIE_END"].Id;
            while (reader.BaseStream.Position < end)
            {
                var offset = checked((uint)(reader.BaseStream.Position - VMCodeOffset));
                var command = ParseCommand(reader, ref pParma, ref pLastString, vmStack, jumps);
                if (command is null || reader.BaseStream.Position > end)
                    throw new InvalidDataException($"Unsupported or truncated Malie bytecode at 0x{offset:X}.");
                CommandsTable.Add(offset, command);
                Commands.Add(command);
                command.Offset = offset;
                if (command.Type == CommandType.CALL_UINT_NO_PARAM)
                {
                    if (pParma == MALIE_END)
                    {
                        break;
                    }
                }
                else if (command.Type == CommandType.JMP)
                {
                    jmpTable.Add(pParma);
                }
            }
            if (reader.BaseStream.Position > end)
                throw new InvalidDataException("Malie jump-table parsing crossed the VM code boundary.");
        }
        private StringItem TryReadSelectString(BinaryReader reader, uint offset)
        {
            if (offset < VMDataOffset || offset - VMDataOffset >= VMDataLength)
                return null;
            return ReadDataString(reader, offset);
        }
        private StringItem ReadDataString(BinaryReader reader, uint offset)
        {
            if ((long)offset > reader.BaseStream.Length - 2)
                throw new InvalidDataException(
                    $"Malie VM script pushes a string pointer at 0x{offset:X}, which is outside the {reader.BaseStream.Length:N0}-byte EXEC.");
            var localOffset = offset - VMDataOffset;
            if (DataStringsByOffset.TryGetValue(localOffset, out var value))
            {
                return value;
            }
            var save_offset = reader.BaseStream.Position;
            reader.BaseStream.Position = offset;
            var str = ReadString(reader);
            int rawLength = checked((int)(reader.BaseStream.Position - offset));
            var stringItem = new StringItem(str, localOffset) { RawLength = rawLength };
            reader.BaseStream.Position = save_offset;
            DataStringsByOffset.Add(localOffset, stringItem);
            DataStrings.Add(stringItem);
            return stringItem;
        }
        private static Dictionary<CommandType, string> CommandName = new Dictionary<CommandType, string>
        {
            {CommandType.JMP,"jmp" },
            {CommandType.JNZ,"jnz" },
            {CommandType.JZ,"jz" },
        };
        private BaseCommand ParseCommand(BinaryReader reader, ref uint pParma, ref StringItem pLastString, Stack<uint> vmStack, List<IJmpCommand> jumps)
        {
            var code = reader.ReadByte();
            var commandType = (CommandType)code;

            switch (commandType)
            {
                case CommandType.JMP:
                case CommandType.JNZ:
                case CommandType.JZ:
                    {
                        pParma = reader.ReadUInt32();
                        var command = new JmpCommand(commandType, pParma);
                        jumps.Add(command);
                        Disasm.Add($"{CommandName[commandType]} to {pParma:X}");
                        return command;
                    }
                case CommandType.CALL_UINT_ID:
                    {
                        pParma = reader.ReadUInt32();
                        var arg = reader.ReadByte();
                        if (!FunctionsById.TryGetValue(pParma, out var function))
                        {
                            throw new Exception($"Function with Id {pParma} not found");
                        }
                        Disasm.Add($"CallUint  {function.Name} {arg:X}");
                        return new CallCommand(commandType, function, arg);
                    }
                case CommandType.CALL_BYTE_ID:
                    {
                        pParma = reader.ReadByte();
                        var arg = reader.ReadByte();
                        if (!FunctionsById.TryGetValue(pParma, out var function))
                        {
                            throw new Exception($"Function with Id {pParma} not found");
                        }
                        Disasm.Add($"CallByte  {function.Name} {arg:X}");
                        return new CallCommand(commandType, function, arg);
                    }
                case CommandType.MASK_VEIP:
                    Disasm.Add($"Mask vEIP");
                    return new NoArgumentCommand(commandType);
                case CommandType.PUSH_R32:
                    Disasm.Add($"PUSH_R32");
                    return new NoArgumentCommand(commandType);
                case CommandType.POP_R32:
                    Disasm.Add($"POP_R32");
                    PopOrZero(vmStack);
                    return new NoArgumentCommand(commandType);
                case CommandType.PUSH_INT32:
                case CommandType.PUSH_UINT32:
                    pParma = reader.ReadUInt32();
                    vmStack.Push(pParma | 0x80000000);
                    Disasm.Add($"PUSH_INT32 {pParma:X}");
                    return new UIntArgumentCommand(commandType, pParma);
                case CommandType.PUSH_STR_BYTE:
                    {
                        pParma = reader.ReadByte();
                        var offset = pParma + VMDataOffset;
                        pLastString = ReadDataString(reader, offset);
                        vmStack.Push(offset);
                        Disasm.Add($"PUSH_STR_BYTE {pLastString.Text}");
                        return new PushStringCommand(commandType, pLastString);
                    }
                case CommandType.PUSH_STR_SHORT:
                    {
                        pParma = reader.ReadUInt16();
                        var offset = pParma + VMDataOffset;
                        pLastString = ReadDataString(reader, offset);
                        vmStack.Push(offset);
                        Disasm.Add($"PUSH_STR_SHORT {pLastString.Text}");
                        return new PushStringCommand(commandType, pLastString);
                    }
                case CommandType.NONE:
                    Disasm.Add($"NONE");
                    return new NoArgumentCommand(commandType);
                case CommandType.PUSH_STR_INT:
                    {
                        pParma = reader.ReadUInt32();
                        var offset = pParma + VMDataOffset;
                        pLastString = ReadDataString(reader, offset);
                        vmStack.Push(offset);
                        Disasm.Add($"PUSH_STR_INT {pLastString.Text}");
                        return new PushStringCommand(commandType, pLastString);
                    }
                case CommandType.POP:
                    PopOrZero(vmStack);
                    Disasm.Add($"POP");
                    return new NoArgumentCommand(commandType);
                case CommandType.PUSH_0:
                    vmStack.Push(0 | 0x80000000);
                    Disasm.Add($"PUSH_0");
                    return new NoArgumentCommand(commandType);
                case CommandType.UNKNOWN_1:
                    Disasm.Add($"UNKNOWN1");
                    return new NoArgumentCommand(commandType);
                case CommandType.PUSH_0x:
                    {
                        var arg = reader.ReadByte();
                        pParma = arg;
                        vmStack.Push(pParma | 0x80000000);
                        Disasm.Add($"PUSH_0x{arg:X}");
                        return new ByteArgumentCommand(commandType, arg);
                    }
                case CommandType.PUSH_SP:
                    Disasm.Add($"PUSH_SP");
                    return new NoArgumentCommand(commandType);
                case CommandType.NEG:
                    Disasm.Add($"NEG");
                    return new NoArgumentCommand(commandType);
                case CommandType.ADD:
                    PopOrZero(vmStack);
                    Disasm.Add($"ADD");
                    return new NoArgumentCommand(commandType);
                case CommandType.SUB:
                    PopOrZero(vmStack);
                    Disasm.Add($"SUB");
                    return new NoArgumentCommand(commandType);
                case CommandType.MUL:
                    PopOrZero(vmStack);
                    Disasm.Add($"MUL");
                    return new NoArgumentCommand(commandType);
                case CommandType.DIV:
                    PopOrZero(vmStack);
                    Disasm.Add($"DIV");
                    return new NoArgumentCommand(commandType);
                case CommandType.MOD:
                    PopOrZero(vmStack);
                    Disasm.Add($"MOD");
                    return new NoArgumentCommand(commandType);
                case CommandType.AND:
                    PopOrZero(vmStack);
                    Disasm.Add($"AND");
                    return new NoArgumentCommand(commandType);
                case CommandType.OR:
                    PopOrZero(vmStack);
                    Disasm.Add($"OR");
                    return new NoArgumentCommand(commandType);
                case CommandType.XOR:
                    PopOrZero(vmStack);
                    Disasm.Add($"XOR");
                    return new NoArgumentCommand(commandType);
                case CommandType.BOOL1:
                    Disasm.Add($"BOOL1");
                    return new NoArgumentCommand(commandType);
                case CommandType.BOOL2:
                    PopOrZero(vmStack);
                    Disasm.Add($"BOOL2");
                    return new NoArgumentCommand(commandType);
                case CommandType.BOOL3:
                    PopOrZero(vmStack);
                    Disasm.Add($"BOOL3");
                    return new NoArgumentCommand(commandType);
                case CommandType.BOOL4:
                    Disasm.Add($"BOOL4");
                    return new NoArgumentCommand(commandType);
                case CommandType.ISL:
                    PopOrZero(vmStack);
                    Disasm.Add($"ISL");
                    return new NoArgumentCommand(commandType);
                case CommandType.ISLE:
                    PopOrZero(vmStack);
                    Disasm.Add($"ISLE");
                    return new NoArgumentCommand(commandType);
                case CommandType.ISNLE:
                    PopOrZero(vmStack);
                    Disasm.Add($"ISNLE");
                    return new NoArgumentCommand(commandType);
                case CommandType.ISNL:
                    PopOrZero(vmStack);
                    Disasm.Add($"ISNL");
                    return new NoArgumentCommand(commandType);
                case CommandType.ISEQ:
                    PopOrZero(vmStack);
                    Disasm.Add($"ISEQ");
                    return new NoArgumentCommand(commandType);
                case CommandType.ISNEQ:
                    PopOrZero(vmStack);
                    Disasm.Add($"ISNEQ");
                    return new NoArgumentCommand(commandType);
                case CommandType.SHL:
                    //vmStack.Pop();
                    //vmStack.Peek();
                    Disasm.Add($"SHL");
                    return new NoArgumentCommand(commandType);
                case CommandType.SAR:
                    PopOrZero(vmStack);
                    Disasm.Add($"SAR");
                    return new NoArgumentCommand(commandType);
                case CommandType.INC:
                    Disasm.Add($"INC");
                    return new NoArgumentCommand(commandType);
                case CommandType.DEC:
                    Disasm.Add($"DEC");
                    return new NoArgumentCommand(commandType);
                case CommandType.ADD_REG:
                    Disasm.Add($"ADD_REG");
                    return new NoArgumentCommand(commandType);
                case CommandType.DEBUG:
                    Disasm.Add($"DEBUG");
                    return new NoArgumentCommand(commandType);
                case CommandType.CALL_UINT_NO_PARAM:
                    {
                        pParma = reader.ReadUInt32();
                        vmStack.Push(pParma | 0x80000000);
                        if (!FunctionsById.TryGetValue(pParma, out var function))
                        {
                            throw new Exception($"Function with Id {pParma} not found");
                        }
                        Disasm.Add($"CallUint  {function.Name}");
                        return new CallCommand(commandType, function);
                    }
                case CommandType.ADD_2:
                    Disasm.Add($"ADD_2");
                    return new NoArgumentCommand(commandType);
                case CommandType.FPCOPY:
                    Disasm.Add($"FPCOPY");
                    return new NoArgumentCommand(commandType);
                case CommandType.FPGET:
                    Disasm.Add($"FPGET");
                    return new NoArgumentCommand(commandType);
                case CommandType.INITSTACK:
                    pParma = reader.ReadUInt32();
                    Disasm.Add($"INITSTACK {pParma}");
                    return new UIntArgumentCommand(commandType, pParma);
                case CommandType.Unknown2:
                    Disasm.Add($"Unknown2");
                    return new NoArgumentCommand(commandType);
                case CommandType.RET:
                    {
                        var temp = reader.ReadByte();
                        pParma = temp;
                        Disasm.Add($"RET");
                        return new ByteArgumentCommand(commandType, temp);
                    }
                default:
                    return null;
            }

        }
        private List<ChapterStringConfig> ReadCode(BinaryReader reader, List<string> chapterName, List<uint> chapterIndex)
        {
            VMCodeLength = reader.ReadUInt32();
            EnsureAvailable(reader, VMCodeLength, "VM code");
            DataStrings = new List<StringItem>();
            DataStringsByOffset = new Dictionary<uint, StringItem>();
            VMCodeOffset = (uint)reader.BaseStream.Position;
            var end = reader.BaseStream.Position + VMCodeLength;
            StringsStart = end;
            Disasm = new List<string>();

            var v = new List<ChapterStringConfig>();
            var scenarioOffset = FunctionsByName["maliescenario"].VMCodeOffset;

            var _ms_message = FunctionsByName["_ms_message"].Id;
            var MALIE_NAME = FunctionsByName["MALIE_NAME"].Id;
            var MALIE_LABLE = FunctionsByName["MALIE_LABLE"].Id;
            var tag = FunctionsByName["tag"].Id;
            var FrameLayer_SendMessage = FunctionsByName["FrameLayer_SendMessage"].Id;
            var System_GetResult = FunctionsByName["System_GetResult"].Id;

            ChapterStringConfig moji = new ChapterStringConfig();
            var jmpTable = new List<uint>();
            var selectTable = new List<uint>();
            var jmpIteratorIndex = -1;

            Commands = new List<BaseCommand>();
            CommandsTable = new Dictionary<uint, BaseCommand>();

            var vmStack = new Stack<uint>();
            uint pParma = 0;
            StringItem pLastString = null;
            var jumps = new List<IJmpCommand>();
            while (reader.BaseStream.Position < end)
            {
                var offset = checked((uint)(reader.BaseStream.Position - VMCodeOffset));
                var command = ParseCommand(reader, ref pParma, ref pLastString, vmStack, jumps);
                if (command is null || reader.BaseStream.Position > end)
                    throw new InvalidDataException($"Unsupported or truncated Malie bytecode at 0x{offset:X}.");
                command.Offset = offset;
                CommandsTable.Add(offset, command);
                Commands.Add(command);
                if (offset > scenarioOffset)
                {
                    if (jmpTable.Count != 0)
                    {
                        if (jmpIteratorIndex != jmpTable.Count && offset > jmpTable[jmpIteratorIndex])
                        {
                            jmpIteratorIndex++;
                            chapterIndex.Add((uint)v.Count);
                        }
                    }
                    if (command.Type == CommandType.CALL_UINT_NO_PARAM || command.Type == CommandType.CALL_BYTE_ID || command.Type == CommandType.CALL_UINT_ID)//vCall
                    {
                        if (pParma == tag)
                        {
                            var pos = pLastString.Text.IndexOf("<chapter");
                            if (pos != -1)
                            {
                                pLastString.Tag = StringTag.Chapter;
                                var Title = ExtractValue(pLastString.Text, @"<chapter name='(.*?)'>");

                                chapterName.Add(Title);

                                chapterIndex.Add((uint)v.Count);
                            }
                        }
                        else if (pParma == _ms_message)
                        {
                            PopOrZero(vmStack);
                            moji.Index = PeekOrZero(vmStack) & ~0x80000000;
                            while (vmStack.Count != 0) vmStack.Pop();
                            vmStack.Push(0);
                            v.Add(moji);
                            moji = new ChapterStringConfig();
                            moji.Name = "";
                            selectTable.Clear();
                        }
                        else if (pParma == MALIE_NAME)
                        {
                            moji.Name = pLastString.Text;
                            pLastString.Tag = StringTag.Name;
                        }
                        else if (pParma == MALIE_LABLE && v.Count == 0)
                        {
                            if (pLastString.Text == "_index")
                            {
                                pLastString.Tag = StringTag.Label;
                                ParseJmpTable(reader, jmpTable, end, ref pParma, ref pLastString, vmStack, jumps);
                                jmpIteratorIndex = 0;
                                continue;
                            }
                        }
                        else if (pParma == System_GetResult)
                        {
                            foreach (var x in selectTable)
                            {
                                // Menu entries are only string pointers when they land inside the VM data
                                // block; plain numbers (flagged 0x8000xxxx values, ids, counts) are skipped.
                                var s = TryReadSelectString(reader, x);
                                if (s != null)
                                    s.Tag = StringTag.Select;
                            }
                        }
                        else if (pParma == FrameLayer_SendMessage && vmStack.Count > 4)
                        {
                            vmStack.Pop(); vmStack.Pop(); vmStack.Pop(); vmStack.Pop();
                            var loc = vmStack.Peek();
                            if (loc > 0)
                            {
                                selectTable.Add(loc);
                            }
                        }
                    }
                }
            }
            if (reader.BaseStream.Position != end)
                throw new InvalidDataException("Malie VM code ended at an unexpected offset.");

            int index = 0;
            foreach (var jump in jumps)
            {
                //IDK why just 3 bytes
                var offset = jump.CommandOffset & 0xffffff;// arg.Command.Offset + arg.Value- codeOffset;
                if (!CommandsTable.TryGetValue(offset, out var command))
                {
                    // Operand does not land on a decoded command (dead code or an encoded flag word).
                    // Leave the jump unresolved; it is written back unchanged.
                    continue;
                }
                jump.Command = command;
                index++;
            }
            foreach (var function in FunctionsByName)
            {
                if (!CommandsTable.TryGetValue(function.Value.VMCodeOffset, out var command))
                {
                    throw new Exception("Function command ptr incorrect");
                }
                function.Value.Command = command;
            }
            foreach (var label in LabelsByName)
            {
                if (!CommandsTable.TryGetValue(label.Value.VMCodeOffset, out var command))
                {
                    throw new Exception("Label command ptr incorrect");
                }
                label.Value.Command = command;
            }
            //foreach (var str in DataStrings)
            //{
            //    if (!StringsByOffset.ContainsKey(str.Offset+VMDataOffset) && str.Text != "[EMPTY]")
            //    {
            //        throw new Exception("Some content string doesn't used. May be error in code");
            //    }
            //}
            return v;
        }
        private void ReadStrings(BinaryReader reader)
        {
            var count = reader.ReadInt32();
            if (count < 0 || count > MaximumTableItems)
                throw new InvalidDataException($"Malie string table count is not plausible: {count}.");
            EnsureAvailable(reader, (long)count * 8 + 4, "string index");
            var ranges = new List<(int start, int length)>();
            for (int i = 0; i < count; i++)
            {
                var start = reader.ReadInt32();
                var length = reader.ReadInt32();
                ranges.Add((start, length));
            }
            var tableLength = reader.ReadInt32();
            var startOffset = reader.BaseStream.Position;
            if (tableLength < 0 || tableLength > reader.BaseStream.Length - startOffset)
                throw new InvalidDataException("Malie string payload length is outside the EXEC file.");
            foreach (var range in ranges)
            {
                if (range.start < 0 || range.length < 0 ||
                    (long)range.start + range.length > tableLength ||
                    (range.length & 1) != 0)
                    throw new InvalidDataException("A Malie dialogue string range is invalid.");
            }
            Strings = new List<LineItem>();
            long payloadEnd = startOffset + tableLength;
            StringsEnd = payloadEnd;
            long total = reader.BaseStream.Length;
            if (payloadEnd < total)
            {
                reader.BaseStream.Position = payloadEnd;
                Trailer = reader.ReadBytes((int)(total - payloadEnd));
            }

            for (int i = 0; i < count; i++)
            {
                var offset = ranges[i].start;
                var length = ranges[i].length;
                reader.BaseStream.Position = startOffset + offset;
                var bytes = reader.ReadBytes(length);
                if (bytes.Length != length)
                    throw new InvalidDataException("Truncated Malie dialogue string.");
                var line = Encoding.Unicode.GetString(bytes);
                var text = new LineItem(line);

                Strings.Add(text);
            }
        }
    }
}
