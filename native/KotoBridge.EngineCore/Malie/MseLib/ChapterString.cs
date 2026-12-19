using KotoBridge.EngineCore.Malie.MseLib.classes;

namespace KotoBridge.EngineCore.Malie.MseLib
{
    public class ChapterString
    {
        public string Name { get; }
        public LineItem Line { get; }
        public ChapterString(string name, LineItem line)
        {
            Name = name;
            Line = line;
        }
    }
}
