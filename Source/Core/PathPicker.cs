using System;
using System.IO;
using System.Text.Json;
using System.Threading.Tasks;
using Avalonia.Controls;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Platform.Storage;

namespace AudionMediaTools.Core;

internal sealed record PathPicker(string Kind, string Start, string Result)
{
    internal static bool Supports(string kind) => kind is "source-file" or "source-folder" or "target-folder" or "lut-file";

    internal static async Task<IStorageFolder?> StartFolder(IStorageProvider storage, string path)
    {
        try
        {
            var directory = await Task.Run(() => Directory.Exists(path) ? path : Path.GetDirectoryName(path));
            return string.IsNullOrEmpty(directory) ? null : await storage.TryGetFolderFromPathAsync(directory);
        }
        catch (Exception error) when (error is IOException or ArgumentException or UnauthorizedAccessException)
        {
            return null;
        }
    }

    internal void Open(IClassicDesktopStyleApplicationLifetime desktop)
    {
        // The native dialog needs an owner. Keep it invisible and outside the taskbar.
        var owner = new Window
        {
            Width = 32, Height = 32, Opacity = 0, ShowInTaskbar = false, Topmost = true,
            WindowDecorations = WindowDecorations.None, WindowStartupLocation = WindowStartupLocation.CenterScreen,
        };
        desktop.ShutdownMode = ShutdownMode.OnExplicitShutdown;
        desktop.MainWindow = owner;
        owner.Opened += async (_, _) =>
        {
            try
            {
                var storage = owner.StorageProvider;
                using var start = await StartFolder(storage, Start);
                string? path;
                if (Kind is "source-file" or "lut-file")
                {
                    var lut = Kind == "lut-file";
                    var picked = await storage.OpenFilePickerAsync(new FilePickerOpenOptions
                    {
                        Title = Lang.T(lut ? "Файлы LUT" : "Один файл как источник"), SuggestedStartLocation = start,
                        FileTypeFilter = lut
                            ? new[] { new FilePickerFileType("LUT") { Patterns = new[] { "*.cube", "*.3dl", "*.lut" } } }
                            : null,
                    });
                    using var item = picked.Count > 0 ? picked[0] : null;
                    path = item?.TryGetLocalPath();
                }
                else
                {
                    var picked = await storage.OpenFolderPickerAsync(new FolderPickerOpenOptions
                    {
                        Title = Lang.T(Kind == "source-folder" ? "Папка-источник" : "Папка назначения"),
                        SuggestedStartLocation = start,
                    });
                    using var item = picked.Count > 0 ? picked[0] : null;
                    path = item?.TryGetLocalPath();
                }
                using (var stream = File.Open(Result, FileMode.CreateNew, FileAccess.Write))
                    JsonSerializer.Serialize(stream, path);
                desktop.Shutdown(0);
            }
            catch (Exception error)
            {
                Console.Error.WriteLine(error.Message);
                desktop.Shutdown(1);
            }
        };
    }
}
