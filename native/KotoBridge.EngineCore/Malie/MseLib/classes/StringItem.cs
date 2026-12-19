using System.Collections.Generic;
using System.ComponentModel;
using KotoBridge.EngineCore.Malie.MseLib.classes;

namespace KotoBridge.EngineCore.Malie.MseLib.classes
{
    public enum StringTag
    {
        None = 0,
        Name,
        Label,
        Chapter,
        Select
    }
    public class StringItem : INotifyPropertyChanged
    {
        private string text;
        private uint offset;

        public event PropertyChangedEventHandler PropertyChanged;
        public uint Offset
        {
            get => offset;
            set
            {
                offset = value;
            }
        }
        public string Text
        {
            get => text;
            set
            {
                text = value;
                PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(nameof(Text)));
            }
        }
        public StringTag Tag { get; set; }
        // Snapshot of the string as read from the EXEC, used to leave untouched strings byte-identical.
        public string OriginalText { get; private set; }
        public uint OriginalOffset { get; private set; }
        // Byte length of the string's original span in the VM data block (including terminators).
        public int RawLength { get; set; }
        public StringItem(string line, uint offset, bool auto_unescape = true)
        {
            Offset = offset;
            Text = line;
            if (auto_unescape)
            {
                Text = Text.Escape();
            }
            OriginalText = Text;
            OriginalOffset = offset;
        }
        public string Dump()
        {
            return Text.Unescape();
        }
        public override string ToString()
        {
            return Text;
        }
    }
}
