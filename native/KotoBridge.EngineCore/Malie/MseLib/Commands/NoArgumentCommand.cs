using KotoBridge.EngineCore.Malie.MseLib.classes;
using System.IO;

namespace KotoBridge.EngineCore.Malie.MseLib
{
    public class NoArgumentCommand : BaseCommand
    {
        private readonly CommandType commandType;

        public NoArgumentCommand(CommandType commandType)
        {
            this.commandType = commandType;
        }

        public override CommandType Type => commandType;
    }
}
