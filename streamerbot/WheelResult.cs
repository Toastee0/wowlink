// Streamer.bot action "Wheel result": announces finished spins from WowLink's spinquestresults.txt
// (docs/spin-bridge.md). Trigger: File/Folder Watcher > Changed, on that file.
// It remembers how far it has read, so each finished spin is announced once.
using System;
using System.IO;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

public class CPHInline
{
    const bool SendToChat = false; // true once Twitch is connected

    static readonly object Gate = new object();

    public bool Execute()
    {
        object d;
        string dir = args.TryGetValue("bridgeDir", out d) && d != null ? d.ToString() : Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "WowLink", "bridge");
        string file = Path.Combine(dir, "spinquestresults.txt");
        if (!File.Exists(file)) return true;

        lock (Gate)
        {
            byte[] all = ReadAll(file);
            long from = CPH.GetGlobalVar<long>("wowlinkResultsRead", true);
            if (from > all.Length) from = 0; // the file was started afresh
            int end = Array.LastIndexOf(all, (byte)'\n') + 1; // a line without a newline is still being written
            if (end <= from) return true;
            CPH.SetGlobalVar("wowlinkResultsRead", (long)end, true);

            foreach (string line in Encoding.UTF8.GetString(all, (int)from, end - (int)from).Split('\n'))
            {
                JObject r = Parse(line);
                if (r == null || (string)r["status"] != "complete") continue;
                string msg = (string)r["character"] + " finished the wheel challenge: " + SpinText(dir, (string)r["id"]);
                CPH.LogInfo("WowLink: " + msg);
                CPH.ShowToastNotification("Wheel challenge complete", msg);
                if (SendToChat) CPH.SendMessage(msg);
            }
        }
        return true;
    }

    // What the spin asked for, from the line the wheel wrote.
    string SpinText(string dir, string id)
    {
        string file = Path.Combine(dir, "spinlog.txt");
        if (File.Exists(file))
            foreach (string line in Encoding.UTF8.GetString(ReadAll(file)).Split('\n'))
            {
                JObject s = Parse(line);
                if (s == null || (string)s["id"] != id || (string)s["type"] == "cancel") continue;
                return (string)s["label"] ?? (string)s["text"] ?? (string)s["type"];
            }
        return "done!";
    }

    static JObject Parse(string line)
    {
        try { return line.Trim() == "" ? null : JObject.Parse(line); }
        catch (JsonException) { return null; }
    }

    static byte[] ReadAll(string file)
    {
        using (FileStream f = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
        using (MemoryStream m = new MemoryStream())
        {
            f.CopyTo(m);
            return m.ToArray();
        }
    }
}
