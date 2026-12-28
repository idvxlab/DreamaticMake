// A one-document, offline WPF test surface. The fixture is trusted local test code.
// There is no browser attachment, desktop capture, input injection or JS console.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.Wpf;

internal sealed class VisualBench : Window
{
    private static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);
    private static readonly JavaScriptSerializer Json = new JavaScriptSerializer {
        MaxJsonLength = 12 * 1024 * 1024, RecursionLimit = 32
    };
    private readonly WebView2 view = new WebView2 { Width = 1060, Height = 700, Focusable = false, IsHitTestVisible = false };
    private readonly StreamReader input = new StreamReader(Console.OpenStandardInput(), Utf8, false);
    private readonly StreamWriter output = new StreamWriter(Console.OpenStandardOutput(), Utf8) { AutoFlush = true };
    private bool closed;

    private static string LocalPath(string arg)
    {
        string path = Path.GetFullPath(arg);
        if (path.StartsWith(@"\\") || path.IndexOf(':', 2) >= 0 ||
            new DriveInfo(Path.GetPathRoot(path)).DriveType != DriveType.Fixed)
            throw new ArgumentException("Expected a local path.");
        for (string p = path; p != null; p = Path.GetDirectoryName(p))
            if ((File.Exists(p) || Directory.Exists(p)) && (File.GetAttributes(p) & FileAttributes.ReparsePoint) != 0)
                throw new ArgumentException("Links are not allowed.");
        return path;
    }

    private static string Fixture(string path)
    {
        if (!String.Equals(Path.GetExtension(path), ".html", StringComparison.OrdinalIgnoreCase) ||
            new FileInfo(path).Length > 1800000)
            throw new ArgumentException("Expected a small local HTML fixture.");
        string html = File.ReadAllText(path, Utf8);
        const string policy = "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; " +
            "script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src data:; " +
            "connect-src 'none'; frame-src 'none'; worker-src 'none'; media-src 'none'; " +
            "object-src 'none'; base-uri 'none'; form-action 'none'\">";
        return "<!doctype html><meta charset=\"utf-8\">" + policy + html;
    }

    [STAThread]
    public static int Main(string[] args)
    {
        try {
            if (args.Length != 2) throw new ArgumentException("Expected fixture.html and an empty data directory.");
            foreach (string key in Environment.GetEnvironmentVariables().Keys)
                if (key.StartsWith("WEBVIEW2_", StringComparison.OrdinalIgnoreCase))
                    throw new InvalidOperationException("WebView2 environment overrides are not allowed.");
            string html = Fixture(LocalPath(args[0])), profile = LocalPath(args[1]);
            Directory.CreateDirectory(profile);
            if (Directory.GetFileSystemEntries(profile).Length != 0)
                throw new ArgumentException("Expected a fresh, empty data directory.");
            var app = new Application();
            var window = new VisualBench();
            window.Loaded += async delegate {
                try {
                    await window.Start(html, profile);
                    await window.Serve();
                } catch (Exception ex) {
                    if (!window.closed) Fail(ex);
                } finally {
                    if (!window.closed) window.Close();
                }
            };
            app.Run(window);
            return Environment.ExitCode;
        } catch (Exception ex) {
            Fail(ex);
            return 1;
        }
    }

    private static void Fail(Exception ex)
    {
        Environment.ExitCode = 1;
        Console.Error.WriteLine("VisualBench: " + ex.GetType().Name + " " + ex.Message);
    }

    private VisualBench()
    {
        Title = "VisualBench - Offline fixture";
        ShowActivated = false;
        SizeToContent = SizeToContent.WidthAndHeight;
        ResizeMode = ResizeMode.NoResize;
        WindowStartupLocation = WindowStartupLocation.CenterScreen;
        Content = view;
        Closed += delegate { closed = true; view.Dispose(); };
    }

    private async Task Start(string html, string profile)
    {
        var options = new CoreWebView2EnvironmentOptions {
            AllowSingleSignOnUsingOSPrimaryAccount = false,
            ExclusiveUserDataFolderAccess = true,
            AreBrowserExtensionsEnabled = false,
            AdditionalBrowserArguments = "--disable-background-networking --disable-component-update --disable-sync " +
                "--disable-quic --no-pings --host-resolver-rules=\"MAP * ~NOTFOUND\" " +
                "--proxy-server=http://127.0.0.1:0 --proxy-bypass-list=<-loopback>"
        };
        var env = await CoreWebView2Environment.CreateAsync(null, profile, options);
        if (!String.Equals(Path.GetFullPath(env.UserDataFolder).TrimEnd('\\'), profile.TrimEnd('\\'), StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("Unexpected data folder.");
        await view.EnsureCoreWebView2Async(env);
        var core = view.CoreWebView2;
        var settings = core.Settings;
        settings.AreDevToolsEnabled = settings.AreDefaultContextMenusEnabled = settings.IsStatusBarEnabled = false;
        settings.AreHostObjectsAllowed = settings.IsWebMessageEnabled = settings.AreDefaultScriptDialogsEnabled = false;
        settings.IsPasswordAutosaveEnabled = settings.IsGeneralAutofillEnabled = settings.IsBuiltInErrorPageEnabled = false;
        settings.AreBrowserAcceleratorKeysEnabled = settings.IsZoomControlEnabled = settings.IsPinchZoomEnabled = false;
        settings.IsSwipeNavigationEnabled = false;
        core.IsMuted = true;
        core.NewWindowRequested += (sender, e) => e.Handled = true;
        core.FrameNavigationStarting += (sender, e) => e.Cancel = true;
        core.LaunchingExternalUriScheme += (sender, e) => e.Cancel = true;
        core.DownloadStarting += (sender, e) => { e.Cancel = true; e.Handled = true; };
        core.SaveAsUIShowing += (sender, e) => { e.Cancel = true; e.SuppressDefaultDialog = true; };
        core.PermissionRequested += (sender, e) => {
            e.State = CoreWebView2PermissionState.Deny; e.SavesInProfile = false; e.Handled = true;
        };
        core.BasicAuthenticationRequested += (sender, e) => e.Cancel = true;
        core.ClientCertificateRequested += (sender, e) => { e.Cancel = true; e.Handled = true; };
        core.NotificationReceived += (sender, e) => e.Handled = true;
        core.ScreenCaptureStarting += (sender, e) => { e.Cancel = true; e.Handled = true; };
        core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All, CoreWebView2WebResourceRequestSourceKinds.All);
        core.WebResourceRequested += (sender, e) => {
            e.Response = env.CreateWebResourceResponse(null, 403, "Offline fixture", "Cache-Control: no-store");
        };
        var loaded = new TaskCompletionSource<bool>();
        ulong? initial = null;
        string navStatus = "not started";
        core.NavigationStarting += (sender, e) => {
            Uri uri;
            navStatus = Uri.TryCreate(e.Uri, UriKind.Absolute, out uri) ? uri.Scheme : "empty URI";
            // NavigateToString reports a data:text/html URI on some runtimes,
            // even though the loaded document has an about:blank origin.
            bool inMemory = e.Uri == "about:blank" || e.Uri.StartsWith("data:text/html", StringComparison.OrdinalIgnoreCase);
            if (initial.HasValue || !inMemory || e.IsRedirected || e.IsUserInitiated) e.Cancel = true;
            else initial = e.NavigationId;
        };
        core.NavigationCompleted += (sender, e) => {
            if (initial == e.NavigationId || !initial.HasValue) {
                navStatus += " " + e.WebErrorStatus;
                loaded.TrySetResult(initial.HasValue && e.IsSuccess);
            }
        };
        core.ProcessFailed += (sender, e) => { if (!closed) { Environment.ExitCode = 1; Close(); } };
        core.NavigateToString(html);
        if (await Task.WhenAny(loaded.Task, Task.Delay(12000)) != loaded.Task || !await loaded.Task)
            throw new InvalidOperationException("Fixture navigation failed: " + navStatus);
        for (int attempt = 0; attempt < 100; attempt++) {
            string ready = await core.ExecuteScriptAsync("document.readyState==='complete' && !!window.bench && " +
                "typeof window.bench.observe==='function' && typeof window.bench.act==='function'");
            if (ready == "true") {
                await Task.Delay(75);
                output.WriteLine("{\"ready\":true}");
                return;
            }
            await Task.Delay(50);
        }
        throw new InvalidOperationException("Missing fixture functions.");
    }

    private static Dictionary<string,object> ObjectResult(string json)
    {
        var value = Json.DeserializeObject(json) as Dictionary<string,object>;
        if (value == null) throw new InvalidDataException("Expected JSON object.");
        return value;
    }

    private async Task<object> Observe()
    {
        var core = view.CoreWebView2;
        var snapshot = ObjectResult(await core.ExecuteScriptAsync(
            "({meta:window.bench.observe(),width:window.innerWidth,height:window.innerHeight})"));
        if (!(snapshot["meta"] is Dictionary<string,object>)) throw new InvalidDataException("Invalid metadata.");
        int width = (int)snapshot["width"], height = (int)snapshot["height"];
        if (width < 1000 || width > 1100 || height < 650 || height > 740)
            throw new InvalidDataException("Unexpected viewport size.");
        using (var stream = new MemoryStream()) {
            await core.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, stream);
            stream.Position = 0;
            using (var captured = new Bitmap(stream)) {
                if (captured.Width == width && captured.Height == height) {
                    snapshot["png"] = Convert.ToBase64String(stream.ToArray());
                } else {
                    using (var bitmap = new Bitmap(width, height, PixelFormat.Format32bppArgb))
                    using (var canvas = Graphics.FromImage(bitmap))
                    using (var normalized = new MemoryStream()) {
                        canvas.InterpolationMode = InterpolationMode.HighQualityBicubic;
                        canvas.PixelOffsetMode = PixelOffsetMode.Half;
                        canvas.DrawImage(captured, new Rectangle(0, 0, width, height), 0, 0, captured.Width, captured.Height, GraphicsUnit.Pixel);
                        bitmap.Save(normalized, ImageFormat.Png);
                        snapshot["png"] = Convert.ToBase64String(normalized.ToArray());
                    }
                }
            }
        }
        return snapshot;
    }

    private async Task Serve()
    {
        while (!closed) {
            string line = await Task.Run(() => input.ReadLine());
            if (line == null || closed) return;
            string reply;
            try {
                if (line.Length > 65536) throw new InvalidDataException();
                var request = ObjectResult(line);
                string action = request["action"] as string;
                if (action == "close" && request.Count == 1) return;
                if (action == "observe" && request.Count == 1) {
                    reply = Json.Serialize(await Observe());
                } else if (action == "act" && request.Count == 2) {
                    var command = request["command"] as Dictionary<string,object>;
                    if (command == null) throw new InvalidDataException();
                    // Encode only a JSON string literal. No input can supply executable syntax.
                    string data = Json.Serialize(Json.Serialize(command)).Replace("\u2028", "\\u2028").Replace("\u2029", "\\u2029");
                    string result = await view.CoreWebView2.ExecuteScriptAsync("window.bench.act(JSON.parse(" + data + "))");
                    reply = Json.Serialize(ObjectResult(result));
                    await Task.Delay(50);
                } else throw new InvalidDataException();
            } catch (Exception) {
                reply = "{\"error\":\"invalid request or fixture result\"}";
            }
            if (!closed) output.WriteLine(reply);
        }
    }
}
