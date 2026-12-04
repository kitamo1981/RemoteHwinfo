using Microsoft.Diagnostics.Tracing.Parsers;
using Microsoft.Diagnostics.Tracing.Session;
using System.Text;
using System.Text.Json;

Console.OutputEncoding = new UTF8Encoding(false);
using var session = new TraceEventSession("StanPC-Disk-" + Environment.ProcessId);
session.StopOnDispose = true;
session.EnableKernelProvider(KernelTraceEventParser.Keywords.DiskIO
    | KernelTraceEventParser.Keywords.Process | KernelTraceEventParser.Keywords.Thread);

var gate = new object();
var starts = new Dictionary<int, long>();
var counters = new Dictionary<(int Disk, int Pid, long Start, string Name), (long Read, long Write)>();
var source = session.Source;

source.Kernel.ProcessStartGroup += data => starts[data.ProcessID] = data.TimeStamp.Ticks;
source.Kernel.DiskIORead += data => Record(data, false);
source.Kernel.DiskIOWrite += data => Record(data, true);

void Record(Microsoft.Diagnostics.Tracing.Parsers.Kernel.DiskIOTraceData data, bool write)
{
    if (data.ProcessID <= 0 || data.DiskNumber < 0 || data.TransferSize <= 0)
        return;

    var key = (data.DiskNumber, data.ProcessID, starts.GetValueOrDefault(data.ProcessID), data.ProcessName ?? "");
    lock (gate)
    {
        var (readBytes, writeBytes) = counters.GetValueOrDefault(key);
        counters[key] = write ? (readBytes, writeBytes + data.TransferSize) : (readBytes + data.TransferSize, writeBytes);
    }
}

Console.WriteLine("{\"ready\":true}");

using var timer = new Timer(_ =>
{
    Dictionary<(int Disk, int Pid, long Start, string Name), (long Read, long Write)> batch;
    lock (gate)
    {
        batch = counters;
        counters = new();
    }
    Console.WriteLine(JsonSerializer.Serialize(batch.Select(x => new
    {
        disk = "PhysicalDrive" + x.Key.Disk, pid = x.Key.Pid, start = x.Key.Start, name = x.Key.Name,
        read = x.Value.Read, write = x.Value.Write,
    })));
}, null, 2000, 2000);

// End the trace when the parent closes the pipe, including on application shutdown.
_ = Task.Run(() =>
{
    Console.ReadLine();
    source.StopProcessing();
});
source.Process();
