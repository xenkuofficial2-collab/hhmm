using System.Text;

namespace KotoBridge.EngineCore.Scripts.Artemis
{
    internal interface ILuaNode
    {
        void ToString(StringBuilder result, int indentLevel);
    }
}
