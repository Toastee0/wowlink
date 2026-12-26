// Streamer.bot action "Wheel spin": adds one spin to WowLink's spinlog.txt (docs/spin-bridge.md).
// Arguments set earlier in the action win: spinCharacter, spinType, spinLabel, and the type's own
// fields (gain, target, questId, itemId, count, skill, faction, standing, zone, copper, text).
// With no spinType it writes a harmless test spin for TestCharacter.
using System;
using System.IO;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

public class CPHInline
{
    const string TestCharacter = "Mira Dawnfield"; // full name, exactly as in game

    public bool Execute()
    {
        string type = Arg("spinType");
        bool test = type == null;
        JObject spin = new JObject();
        spin["v"] = 1;
        spin["id"] = Guid.NewGuid().ToString();
        spin["time"] = DateTime.UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'");
        spin["character"] = Arg("spinCharacter") ?? TestCharacter;
        spin["type"] = test ? "manual" : type;
        if (Arg("spinLabel") != null) spin["label"] = Arg("spinLabel");
        if (test) spin["text"] = "Streamer.bot test: click me";
        else
        {
            foreach (string k in new[] { "gain", "target", "questId", "itemId", "count", "copper" })
            {
                long n;
                if (long.TryParse(Arg(k), out n)) spin[k] = n;
            }
            foreach (string k in new[] { "skill", "faction", "standing", "zone", "text", "boss", "node", "name" })
                if (Arg(k) != null) spin[k] = Arg(k);
        }

        string dir = Arg("bridgeDir") ?? Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "WowLink", "bridge");
        Directory.CreateDirectory(dir);
        byte[] line = new UTF8Encoding(false).GetBytes(spin.ToString(Formatting.None) + "\n");
        using (FileStream f = new FileStream(Path.Combine(dir, "spinlog.txt"), FileMode.Append,
                                             FileAccess.Write, FileShare.ReadWrite))
            f.Write(line, 0, line.Length);
        CPH.LogInfo("WowLink spin sent: " + (string)spin["id"]);
        return true;
    }

    string Arg(string name)
    {
        object v;
        if (!args.TryGetValue(name, out v) || v == null) return null;
        string s = v.ToString().Trim();
        return s == "" ? null : s;
    }
}
