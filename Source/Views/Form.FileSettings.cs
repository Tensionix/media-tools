using System.Text.Json;
using Avalonia;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Controls.Primitives;
using Avalonia.Layout;
using Avalonia.Media;
using AudionMediaTools.Core;

namespace AudionMediaTools.Views;

public sealed partial class Form
{
    public Control FileSettingsBar(JsonElement scope)
    {
        var count = scope.GetProperty("count").GetInt32();
        var position = scope.GetProperty("position").GetInt32();
        var assigned = scope.GetProperty("assigned").GetInt32();
        bool individual = scope.GetProperty("individual").GetBoolean();
        bool changed = scope.GetProperty("changed").GetBoolean();
        string name = scope.GetProperty("name").GetString() ?? "";

        Button IconButton(string icon, string tip, string id, bool enabled)
        {
            var button = new Button { Classes = { "tool" }, Content = Icons.Sign(icon), IsEnabled = enabled };
            AutomationProperties.SetAutomationId(button, id);
            ToolTip.SetTip(button, Lang.T(tip));
            return button;
        }

        void Change(Control control, string action, int step = 0)
        {
            control.Focus();
            _values.Request("file_scope", new System.Text.Json.Nodes.JsonObject { ["action"] = action, ["step"] = step });
        }

        var previous = IconButton("chevron-left", "Предыдущий файл", "file_scope_previous", count > 1);
        var next = IconButton("chevron-right", "Следующий файл", "file_scope_next", count > 1);
        var details = IconButton("scan-search", "Сведения о файле", "file_scope_details", count > 0);
        previous.Click += (_, _) => Change(previous, "step", -1);
        next.Click += (_, _) => Change(next, "step", 1);
        details.Click += async (_, _) => await ShowProbe(details, "file_probe");

        var fileName = new TextBlock
        {
            Classes = { "takename" }, VerticalAlignment = VerticalAlignment.Center,
            TextTrimming = TextTrimming.CharacterEllipsis,
            Text = count > 0 ? name : Lang.T("В источнике нет подходящих файлов"),
        };
        ToolTip.SetTip(fileName, name);
        var fileIndex = new TextBlock { Classes = { "note" }, Text = count > 0 ? $"{position}/{count}" : "",
            VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(8, 0, 0, 0) };
        Grid.SetColumn(fileIndex, 1);
        var badge = new Border
        {
            Classes = { "takebadge" }, Margin = new Thickness(4, 0), Padding = new Thickness(10, 3), MinHeight = 28,
            Child = new Grid { ColumnDefinitions = new ColumnDefinitions("*,Auto"), Children = { fileName, fileIndex } },
        };
        AutomationProperties.SetAutomationId(badge, "file_scope_name");

        ToggleButton ScopeButton(string title, string action, bool selected)
        {
            var button = new ToggleButton { Classes = { "switch" }, Content = Lang.T(title), IsChecked = selected,
                IsEnabled = count > 0 };
            AutomationProperties.SetAutomationId(button, "file_scope_" + action);
            button.Click += (_, _) =>
            {
                button.IsChecked = selected;
                Change(button, action);
            };
            return button;
        }

        var clear = IconButton("undo-2", "Сбросить настройки этого файла", "file_scope_clear", changed);
        clear.Click += (_, _) => Change(clear, "clear");
        var assignedText = new TextBlock { Classes = { "note" }, Text = Lang.F("Свои настройки · {0}", assigned),
            IsVisible = assigned > 0, VerticalAlignment = VerticalAlignment.Center };
        var controls = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 5 };
        controls.Children.Add(ScopeButton("Для всех", "common", !individual));
        controls.Children.Add(ScopeButton("Этот файл", "individual", individual));
        controls.Children.Add(clear);
        controls.Children.Add(assignedText);

        var row = new Grid { ColumnDefinitions = new ColumnDefinitions("Auto,*,Auto,Auto,Auto") };
        row.Children.Add(previous);
        Grid.SetColumn(badge, 1);
        row.Children.Add(badge);
        Grid.SetColumn(next, 2);
        row.Children.Add(next);
        Grid.SetColumn(details, 3);
        row.Children.Add(details);
        Grid.SetColumn(controls, 4);
        controls.Margin = new Thickness(8, 0, 0, 0);
        row.Children.Add(controls);
        return new Border { Classes = { "card" }, Padding = new Thickness(10, 8), Child = row };
    }
}
