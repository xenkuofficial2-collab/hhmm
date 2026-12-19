using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

namespace KotoBridge.EngineCore.Scripts.Kirikiri
{
    /// <summary>
    /// Dispatches TJS files to the compiled-bytecode or plain-text parser.
    /// Both variants use KotoBridge's normal string extraction/reinsertion path.
    /// </summary>
    public class KirikiriTjsScript : IScript
    {
        private IScript? _innerScript;

        public string Extension => ".tjs";

        public void Load(ScriptLocation location)
        {
            byte[] magic = new byte[KirikiriTjsCompiledScript.MagicLength];
            int magicLength = 0;
            using (Stream stream = File.OpenRead(location.ToFilePath()))
            {
                while (magicLength < magic.Length)
                {
                    int bytesRead = stream.Read(magic, magicLength, magic.Length - magicLength);
                    if (bytesRead == 0)
                        break;
                    magicLength += bytesRead;
                }
            }

            bool isCompiled = magicLength == magic.Length &&
                              KirikiriTjsCompiledScript.HasMagic(magic);
            _innerScript = isCompiled
                ? new KirikiriTjsCompiledScript()
                : new KirikiriTjsTextScript();
            _innerScript.Load(location);
        }

        public IEnumerable<ScriptString> GetStrings() =>
            _innerScript?.GetStrings() ?? Enumerable.Empty<ScriptString>();

        public void WritePatched(IEnumerable<ScriptString> strings, ScriptLocation location)
        {
            if (_innerScript is null)
                throw new InvalidOperationException("The TJS script has not been loaded.");
            _innerScript.WritePatched(strings, location);
        }
    }
}