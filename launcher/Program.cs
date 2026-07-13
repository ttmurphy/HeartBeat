using System.Diagnostics;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.Versioning;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.Win32;

[assembly: SupportedOSPlatform("windows")]

namespace MaaXTXL.Launcher;

internal static class Program
{
    private const string UiAssemblyName = "MaaXTXL.UI.dll";
    private static readonly string LogPath = Path.Combine(AppContext.BaseDirectory, "adb-launcher.log");
    private static readonly JsonSerializerOptions ConfigJsonOptions = new()
    {
        Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
        WriteIndented = true,
    };
    private static readonly JsonSerializerOptions CompactJsonOptions = new()
    {
        Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
    };

    private sealed record MumuInstance(string Installation, int Index, string Address);
    private sealed record ProcessResult(int ExitCode, string Output);

    [STAThread]
    private static async Task<int> Main(string[] args)
    {
        // ADB 预连接失败不应阻止 UI 启动，用户仍可在界面中手动配置设备。
        try
        {
            var instances = await ConnectRunningMumuInstancesAsync();
            RepairSavedMumuConfigs(instances);
        }
        catch (Exception exception)
        {
            WriteLog($"自动连接 MuMu ADB 失败：{exception}");
        }

        return await StartUiAsync(args);
    }

    private static async Task<IReadOnlyList<MumuInstance>> ConnectRunningMumuInstancesAsync()
    {
        var installations = FindMumuInstallations().ToArray();
        if (installations.Length == 0)
        {
            WriteLog("未找到 MuMu 安装目录，跳过 ADB 预连接。");
            return [];
        }

        var runningInstances = new Dictionary<string, MumuInstance>(StringComparer.OrdinalIgnoreCase);
        foreach (var installation in installations)
        {
            var adbPath = Path.Combine(installation, "nx_main", "adb.exe");
            if (!File.Exists(adbPath))
            {
                continue;
            }

            var managerInstances = ReadMumuManagerInstances(installation);
            foreach (var instance in managerInstances)
            {
                // 只连接当前正在监听的实例，避免把未启动的多开实例加入设备列表。
                var port = new Uri($"tcp://{instance.Address}").Port;
                if (!await IsListeningAsync(port))
                {
                    continue;
                }

                var result = RunAdb(adbPath, "connect", instance.Address);
                WriteLog($"ADB 连接 {instance.Address}（MuMu 实例 {instance.Index}）：{result}");
                runningInstances[instance.Address] = instance;
            }

            // 旧版 MuMu 没有可用的 MuMuManager 输出时，仍保留原有的 ADB 端口扫描作为回退。
            if (managerInstances.Count == 0)
            {
                foreach (var port in ReadMumuAdbPorts(installation).Distinct())
                {
                    if (!await IsListeningAsync(port))
                    {
                        continue;
                    }

                    var address = $"127.0.0.1:{port}";
                    var result = RunAdb(adbPath, "connect", address);
                    WriteLog($"ADB 连接 {address}：{result}");
                }
            }
        }

        return runningInstances.Values.ToArray();
    }

    private static IReadOnlyList<MumuInstance> ReadMumuManagerInstances(string installation)
    {
        var managerPath = Path.Combine(installation, "nx_main", "MuMuManager.exe");
        if (!File.Exists(managerPath))
        {
            return [];
        }

        var result = RunProcess(managerPath, "adb", "--vmindex", "all");
        if (result.ExitCode != 0 || string.IsNullOrWhiteSpace(result.Output))
        {
            WriteLog($"读取 MuMuManager ADB 映射失败：{result.Output}");
            return [];
        }

        var instances = new List<MumuInstance>();
        try
        {
            using var document = JsonDocument.Parse(result.Output);
            foreach (var item in document.RootElement.EnumerateObject())
            {
                if (!int.TryParse(item.Name, out var index)
                    || !item.Value.TryGetProperty("adb_host", out var hostElement)
                    || !item.Value.TryGetProperty("adb_port", out var portElement)
                    || !portElement.TryGetInt32(out var port))
                {
                    continue;
                }

                var host = hostElement.GetString();
                if (string.IsNullOrWhiteSpace(host))
                {
                    continue;
                }

                instances.Add(new MumuInstance(installation, index, $"{host}:{port}"));
            }
        }
        catch (JsonException exception)
        {
            WriteLog($"解析 MuMuManager ADB 映射失败：{exception.Message}");
        }

        return instances;
    }

    private static void RepairSavedMumuConfigs(IReadOnlyList<MumuInstance> instances)
    {
        if (instances.Count == 0)
        {
            return;
        }

        var instancesPath = Path.Combine(AppContext.BaseDirectory, "config", "instances");
        if (!Directory.Exists(instancesPath))
        {
            return;
        }

        foreach (var configPath in Directory.EnumerateFiles(instancesPath, "*.json", SearchOption.TopDirectoryOnly))
        {
            try
            {
                var root = JsonNode.Parse(File.ReadAllText(configPath)) as JsonObject;
                var adbDevice = root?["AdbDevice"] as JsonObject;
                var serial = adbDevice?["AdbSerial"]?.GetValue<string>();
                var adbPath = adbDevice?["AdbPath"]?.GetValue<string>();
                if (adbDevice is null || string.IsNullOrWhiteSpace(serial) || string.IsNullOrWhiteSpace(adbPath))
                {
                    continue;
                }

                var instance = instances.FirstOrDefault(candidate =>
                    candidate.Address.Equals(serial, StringComparison.OrdinalIgnoreCase)
                    && PathsEqual(adbPath, Path.Combine(candidate.Installation, "nx_main", "adb.exe")));
                if (instance is null)
                {
                    continue;
                }

                var nativeConfig = JsonSerializer.Serialize(
                    new
                    {
                        extras = new
                        {
                            mumu = new
                            {
                                enable = true,
                                path = instance.Installation.Replace('\\', '/'),
                                app_cloned_index = instance.Index,
                            },
                        },
                    },
                    CompactJsonOptions);

                var currentConfig = adbDevice["Config"]?.GetValue<string>();
                if (adbDevice["ScreencapMethods"]?.GetValue<long>() == 64
                    && adbDevice["InputMethods"]?.GetValue<long>() == 8
                    && root!["UseFingerprintMatching"]?.GetValue<bool>() == false
                    && string.Equals(currentConfig, nativeConfig, StringComparison.Ordinal))
                {
                    continue;
                }

                // 关闭该实例的指纹重匹配，防止 UI 用 MaaToolkit 误判出的 Androws 对象覆盖原生配置。
                root!["UseFingerprintMatching"] = false;
                adbDevice["ScreencapMethods"] = 64;
                adbDevice["InputMethods"] = 8;
                adbDevice["Config"] = nativeConfig;
                WriteConfigAtomically(configPath, root);
                WriteLog($"已修正 MuMu 原生控制器配置：{Path.GetFileName(configPath)}，实例={instance.Index}，地址={serial}");
            }
            catch (Exception exception)
            {
                WriteLog($"修正 MuMu 实例配置失败：{configPath}，{exception.Message}");
            }
        }
    }

    private static bool PathsEqual(string left, string right)
    {
        try
        {
            return Path.GetFullPath(left).Equals(Path.GetFullPath(right), StringComparison.OrdinalIgnoreCase);
        }
        catch
        {
            return false;
        }
    }

    private static void WriteConfigAtomically(string configPath, JsonObject root)
    {
        var tempPath = configPath + ".tmp";
        try
        {
            File.WriteAllText(tempPath, root.ToJsonString(ConfigJsonOptions));
            File.Move(tempPath, configPath, overwrite: true);
        }
        finally
        {
            if (File.Exists(tempPath))
            {
                File.Delete(tempPath);
            }
        }
    }

    private static IEnumerable<string> FindMumuInstallations()
    {
        var candidates = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        // 正在运行的 MuMu 进程最能准确反映用户当前实际使用的安装位置。
        foreach (var process in Process.GetProcesses())
        {
            try
            {
                var executable = process.MainModule?.FileName;
                if (executable is null || !process.ProcessName.Contains("MuMu", StringComparison.OrdinalIgnoreCase))
                {
                    continue;
                }

                AddInstallationCandidate(candidates, Path.GetDirectoryName(executable));
            }
            catch
            {
                // 某些受保护进程不允许读取 MainModule，忽略后继续检查注册表。
            }
            finally
            {
                process.Dispose();
            }
        }

        foreach (var view in new[] { RegistryView.Registry64, RegistryView.Registry32 })
        {
            using var baseKey = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, view);
            using var uninstall = baseKey.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall");
            if (uninstall is null)
            {
                continue;
            }

            foreach (var subKeyName in uninstall.GetSubKeyNames())
            {
                using var application = uninstall.OpenSubKey(subKeyName);
                var displayName = application?.GetValue("DisplayName") as string;
                if (displayName?.Contains("MuMu", StringComparison.OrdinalIgnoreCase) != true)
                {
                    continue;
                }

                AddInstallationCandidate(candidates, application?.GetValue("InstallLocation") as string);
                AddInstallationCandidate(candidates, application?.GetValue("DisplayIcon") as string);
            }
        }

        return candidates.Where(path => File.Exists(Path.Combine(path, "nx_main", "adb.exe")));
    }

    private static void AddInstallationCandidate(HashSet<string> candidates, string? path)
    {
        if (string.IsNullOrWhiteSpace(path))
        {
            return;
        }

        var normalized = path.Trim().Trim('"');
        if (File.Exists(normalized))
        {
            normalized = Path.GetDirectoryName(normalized) ?? normalized;
        }

        // MuMu 可执行文件通常位于 <安装目录>/nx_main，配置位于同级的 vms。
        if (Path.GetFileName(normalized).Equals("nx_main", StringComparison.OrdinalIgnoreCase))
        {
            normalized = Directory.GetParent(normalized)?.FullName ?? normalized;
        }

        candidates.Add(normalized);
    }

    private static IReadOnlyList<int> ReadMumuAdbPorts(string installation)
    {
        var ports = new List<int>();
        var vmsPath = Path.Combine(installation, "vms");
        if (!Directory.Exists(vmsPath))
        {
            return ports;
        }

        foreach (var configPath in Directory.EnumerateFiles(vmsPath, "vm_config.json", SearchOption.AllDirectories))
        {
            try
            {
                using var document = JsonDocument.Parse(File.ReadAllText(configPath));
                if (TryReadMumuAdbPort(document.RootElement, out var port))
                {
                    ports.Add(port);
                }
            }
            catch (Exception exception)
            {
                WriteLog($"读取 MuMu 配置失败：{configPath}，{exception.Message}");
            }
        }

        return ports;
    }

    private static bool TryReadMumuAdbPort(JsonElement root, out int port)
    {
        // 只读取 adb 转发端口，不能误用 api、input 等相邻服务的 host_port。
        if (root.TryGetProperty("vm", out var vm)
            && vm.TryGetProperty("nat", out var nat)
            && nat.TryGetProperty("port_forward", out var portForward)
            && portForward.TryGetProperty("adb", out var adb)
            && adb.TryGetProperty("host_port", out var hostPort)
            && TryReadPort(hostPort, out port))
        {
            return true;
        }

        port = 0;
        return false;
    }

    private static bool TryReadPort(JsonElement element, out int port)
    {
        return element.ValueKind switch
        {
            JsonValueKind.Number => element.TryGetInt32(out port),
            JsonValueKind.String => int.TryParse(element.GetString(), out port),
            _ => ReturnNoPort(out port),
        };
    }

    private static bool ReturnNoPort(out int port)
    {
        port = 0;
        return false;
    }

    private static async Task<bool> IsListeningAsync(int port)
    {
        using var client = new TcpClient();
        try
        {
            await client.ConnectAsync("127.0.0.1", port).WaitAsync(TimeSpan.FromMilliseconds(300));
            return true;
        }
        catch
        {
            return false;
        }
    }

    private static string RunAdb(string adbPath, params string[] arguments)
    {
        return RunProcess(adbPath, arguments).Output;
    }

    private static ProcessResult RunProcess(string executablePath, params string[] arguments)
    {
        var startInfo = new ProcessStartInfo
        {
            FileName = executablePath,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
        };
        foreach (var argument in arguments)
        {
            startInfo.ArgumentList.Add(argument);
        }

        using var process = Process.Start(startInfo);
        if (process is null)
        {
            return new ProcessResult(-1, $"无法启动 {Path.GetFileName(executablePath)}");
        }

        // 提前异步排空输出管道，避免管理器输出较多时 WaitForExit 与管道缓冲区互相等待。
        var standardOutput = process.StandardOutput.ReadToEndAsync();
        var standardError = process.StandardError.ReadToEndAsync();
        if (!process.WaitForExit(5_000))
        {
            process.Kill(entireProcessTree: true);
            process.WaitForExit();
            return new ProcessResult(-1, $"{Path.GetFileName(executablePath)} 执行超时");
        }

        var output = (standardOutput.GetAwaiter().GetResult() + standardError.GetAwaiter().GetResult()).Trim();
        return new ProcessResult(process.ExitCode, output);
    }

    private static async Task<int> StartUiAsync(string[] args)
    {
        var uiPath = Path.Combine(AppContext.BaseDirectory, UiAssemblyName);
        if (!File.Exists(uiPath))
        {
            WriteLog($"找不到 UI 程序集：{uiPath}");
            return 1;
        }

        var assembly = Assembly.LoadFrom(uiPath);
        var entryPoint = assembly.EntryPoint ?? throw new MissingMethodException("MFAAvalonia 缺少入口点。");
        var parameters = entryPoint.GetParameters().Length == 0 ? null : new object?[] { args };
        var result = entryPoint.Invoke(null, parameters);

        if (result is Task task)
        {
            await task;
            var resultProperty = task.GetType().GetProperty("Result");
            return resultProperty?.GetValue(task) as int? ?? 0;
        }

        return result as int? ?? 0;
    }

    private static void WriteLog(string message)
    {
        try
        {
            File.AppendAllText(LogPath, $"[{DateTime.Now:yyyy-MM-dd HH:mm:ss.fff}] {message}{Environment.NewLine}");
        }
        catch
        {
            // 日志不可写时保持静默，避免影响主程序启动。
        }
    }
}
