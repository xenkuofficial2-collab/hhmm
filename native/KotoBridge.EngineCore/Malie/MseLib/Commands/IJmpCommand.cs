namespace KotoBridge.EngineCore.Malie.MseLib
{
    public interface IJmpCommand
    {
        uint CommandOffset { get; }
        BaseCommand Command { get; set; }
    }
}
