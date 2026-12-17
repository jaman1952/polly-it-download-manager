using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("Polly IT Download Manager Setup")]
[assembly: AssemblyProduct("Polly IT Download Manager")]
[assembly: AssemblyCompany("Polly IT")]
[assembly: AssemblyVersion("2.1.19.0")]
[assembly: AssemblyFileVersion("2.1.19.0")]

namespace PollyITSetup
{
    static class Program
    {
        public const string APP_NAME = "Polly IT Download Manager";
        public const string APP_VERSION = "2.1.19";
        public const string EXE_NAME = "PollyITDownloadManager.exe";
        public const string FIXED_EXT_ID = "ideopdejjhnnmbjipfjkodlafkpniofm";
        public const string EDGE_STORE_EXT_ID = "adhfnkeapaimlkfndoaeonkkbbhpdlob";
        public const string CHROME_STORE_EXT_ID = ""; // Set after publishing on Chrome Web Store
        public const string FIREFOX_EXT_ID = "pollyit-dlm@pollyit.local";
        public const string FIREFOX_SELF_EXT_ID = "pollyit-dlm-self@pollyit.local";
        public const string NATIVE_HOST_NAME = "com.pollyit.dlm";
        public const string UNINSTALL_REG_KEY = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\PollyITDownloadManager";
        public const string RUN_REG_KEY = @"Software\Microsoft\Windows\CurrentVersion\Run";
        public const string PAYLOAD_RESOURCE_NAME = "app_payload.tar.xz";

        [DllImport("user32.dll")]
        private static extern bool SetProcessDPIAware();

        private static void ClearPythonBootEnv()
        {
            string[] keys = new[]
            {
                "_PYI_APPLICATION_HOME_DIR",
                "_PYI_ARCHIVE_FILE",
                "_PYI_PARENT_PROCESS_LEVEL",
                "_PYI_SPLASH_IPC",
                "_MEIPASS",
                "_MEIPASS2",
                "PYTHONHOME",
                "PYTHONPATH",
                "TCL_LIBRARY",
                "TK_LIBRARY"
            };
            foreach (string k in keys)
            {
                try { Environment.SetEnvironmentVariable(k, null); } catch { }
            }
        }

        [STAThread]
        static void Main(string[] args)
        {
            ClearPythonBootEnv();
            try { SetProcessDPIAware(); } catch { }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            bool silentUninstall = false;
            bool autoUpdate = false;
            bool relaunch = false;
            string targetInstallDir = "";
            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i] ?? "";
                if (string.Equals(a, "--uninstall", StringComparison.OrdinalIgnoreCase))
                    silentUninstall = true;
                else if (string.Equals(a, "--auto-update", StringComparison.OrdinalIgnoreCase))
                    autoUpdate = true;
                else if (string.Equals(a, "--relaunch", StringComparison.OrdinalIgnoreCase))
                    relaunch = true;
                else if (string.Equals(a, "--install-dir", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                    targetInstallDir = (args[++i] ?? "").Trim().Trim('"');
            }
            Application.Run(new SetupWizardForm(silentUninstall, autoUpdate, relaunch, targetInstallDir));
        }
    }

    class ExistingInstallInfo
    {
        public string PathDir;
        public string Version;
    }

    class ExtScanResult
    {
        public List<string> Browsers = new List<string>();
        public List<string> Ids = new List<string>();
    }

    public class SetupWizardForm : Form
    {
        private readonly string[] Steps = new[] { "1. Welcome", "2. Options", "3. Installing", "4. Complete" };
        private Panel sidebar;
        private Label[] stepLabels;
        private Panel contentPanel;
        private Button backBtn;
        private Button nextBtn;
        private Button cancelBtn;

        private int currentStep = 0;
        private string installMode = "fresh"; // fresh | upgrade | uninstall
        private string installDir = "";
        private bool createDesktop = true;
        private bool createStartMenu = true;
        private bool launchOnStartup = true;
        private bool openExtFolder = false;

        private ExistingInstallInfo existingInstall;
        private List<string> detectedBrowsers;
        private ExtScanResult extScan;
        private string installedExePath = "";
        private string installedExtDir = "";

        // Dynamic controls referenced across steps
        private TextBox dirTextBox;
        private ProgressBar progressBar;
        private Label statusLabel;
        private RadioButton rbUpgrade, rbFresh, rbUninstall;
        private CheckBox chkDesktop, chkStartMenu, chkStartup, chkLaunchNow, chkOpenExt;

        private bool autoUpdate = false;
        private bool relaunchAfterUpdate = false;
        private bool autoUpdateStarted = false;

        private static readonly string DefaultProgramsDir = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "Programs",
            Program.APP_NAME
        );

        public SetupWizardForm(bool startUninstall, bool autoUpdateMode = false, bool relaunch = false, string targetInstallDir = "")
        {
            Text = Program.APP_NAME + " Setup v" + Program.APP_VERSION;
            ClientSize = new Size(640, 460);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.White;
            Font = new Font("Segoe UI", 9f);
            try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }

            this.autoUpdate = autoUpdateMode && !startUninstall;
            this.relaunchAfterUpdate = relaunch || this.autoUpdate;

            detectedBrowsers = DetectInstalledBrowsers();
            existingInstall = DetectExistingInstallation();

            if (!string.IsNullOrEmpty(targetInstallDir) && Directory.Exists(targetInstallDir))
            {
                installDir = targetInstallDir;
                installMode = "upgrade";
                createDesktop = File.Exists(GetDesktopShortcutPath());
                createStartMenu = File.Exists(GetStartMenuShortcutPath());
                launchOnStartup = IsStartupRegistered();
            }
            else if (existingInstall != null)
            {
                installDir = existingInstall.PathDir;
                installMode = startUninstall ? "uninstall" : "upgrade";
                createDesktop = File.Exists(GetDesktopShortcutPath());
                createStartMenu = File.Exists(GetStartMenuShortcutPath());
                launchOnStartup = IsStartupRegistered();
            }
            else
            {
                installDir = DefaultProgramsDir;
                installMode = this.autoUpdate ? "upgrade" : "fresh";
            }

            BuildShell();
            if (!this.autoUpdate)
                ShowStep(0);
        }

        protected override void OnShown(EventArgs e)
        {
            base.OnShown(e);
            if (autoUpdate && !autoUpdateStarted)
            {
                autoUpdateStarted = true;
                ShowStep(2);
            }
        }

        private void BuildShell()
        {
            sidebar = new Panel
            {
                Dock = DockStyle.Left,
                Width = 190,
                BackColor = Color.FromArgb(15, 81, 50)
            };
            Controls.Add(sidebar);

            var lblBrand = new Label
            {
                Text = "Polly IT",
                ForeColor = Color.White,
                BackColor = Color.Transparent,
                Font = new Font("Segoe UI", 16f, FontStyle.Bold),
                Location = new Point(54, 20),
                AutoSize = true
            };
            if (Icon != null)
            {
                try
                {
                    var pbLogo = new PictureBox
                    {
                        Image = Icon.ToBitmap(),
                        SizeMode = PictureBoxSizeMode.Zoom,
                        BackColor = Color.Transparent,
                        Location = new Point(16, 22),
                        Size = new Size(34, 34)
                    };
                    sidebar.Controls.Add(pbLogo);
                }
                catch { }
            }
            sidebar.Controls.Add(lblBrand);

            var lblSub = new Label
            {
                Text = "Download Manager",
                ForeColor = Color.FromArgb(167, 243, 208),
                BackColor = Color.Transparent,
                Font = new Font("Segoe UI", 9.5f),
                Location = new Point(18, 58),
                AutoSize = true
            };
            sidebar.Controls.Add(lblSub);

            stepLabels = new Label[Steps.Length];
            for (int i = 0; i < Steps.Length; i++)
            {
                var lbl = new Label
                {
                    Text = "  " + Steps[i],
                    ForeColor = Color.FromArgb(167, 243, 208),
                    BackColor = Color.FromArgb(15, 81, 50),
                    Font = new Font("Segoe UI", 9f),
                    Location = new Point(12, 98 + i * 32),
                    Size = new Size(166, 26),
                    TextAlign = ContentAlignment.MiddleLeft
                };
                sidebar.Controls.Add(lbl);
                stepLabels[i] = lbl;
            }

            var lblVer = new Label
            {
                Text = "v" + Program.APP_VERSION + " • Windows x64",
                ForeColor = Color.FromArgb(110, 231, 183),
                BackColor = Color.Transparent,
                Font = new Font("Segoe UI", 8f),
                Location = new Point(18, 428),
                AutoSize = true
            };
            sidebar.Controls.Add(lblVer);

            var rightContainer = new Panel
            {
                Dock = DockStyle.Fill,
                BackColor = Color.White
            };
            Controls.Add(rightContainer);
            rightContainer.BringToFront();

            var footer = new Panel
            {
                Dock = DockStyle.Bottom,
                Height = 56,
                BackColor = Color.FromArgb(248, 250, 252)
            };
            rightContainer.Controls.Add(footer);

            var divider = new Panel
            {
                Dock = DockStyle.Bottom,
                Height = 1,
                BackColor = Color.FromArgb(226, 232, 240)
            };
            rightContainer.Controls.Add(divider);

            contentPanel = new Panel
            {
                Dock = DockStyle.Fill,
                BackColor = Color.White,
                Padding = new Padding(24, 22, 24, 16)
            };
            rightContainer.Controls.Add(contentPanel);
            contentPanel.BringToFront();

            cancelBtn = new Button
            {
                Text = "Cancel",
                Size = new Size(86, 30),
                Location = new Point(346, 13),
                FlatStyle = FlatStyle.System
            };
            cancelBtn.Click += (s, e) => Close();
            footer.Controls.Add(cancelBtn);

            nextBtn = new Button
            {
                Text = "Next >",
                Size = new Size(116, 30),
                Location = new Point(222, 13),
                BackColor = Color.FromArgb(21, 153, 87),
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                Cursor = Cursors.Hand
            };
            nextBtn.FlatAppearance.BorderSize = 0;
            nextBtn.Click += OnNextClick;
            footer.Controls.Add(nextBtn);

            backBtn = new Button
            {
                Text = "< Back",
                Size = new Size(86, 30),
                Location = new Point(128, 13),
                FlatStyle = FlatStyle.System
            };
            backBtn.Click += (s, e) => { if (currentStep > 0) ShowStep(currentStep - 1); };
            footer.Controls.Add(backBtn);
        }

        private void UpdateSidebar(int step)
        {
            for (int i = 0; i < stepLabels.Length; i++)
            {
                if (i == step)
                {
                    stepLabels[i].BackColor = Color.FromArgb(21, 128, 61);
                    stepLabels[i].ForeColor = Color.White;
                    stepLabels[i].Font = new Font("Segoe UI", 9f, FontStyle.Bold);
                }
                else if (i < step)
                {
                    stepLabels[i].BackColor = Color.FromArgb(15, 81, 50);
                    stepLabels[i].ForeColor = Color.FromArgb(110, 231, 183);
                    stepLabels[i].Font = new Font("Segoe UI", 9f);
                }
                else
                {
                    stepLabels[i].BackColor = Color.FromArgb(15, 81, 50);
                    stepLabels[i].ForeColor = Color.FromArgb(167, 243, 208);
                    stepLabels[i].Font = new Font("Segoe UI", 9f);
                }
            }
        }

        private void ShowStep(int step)
        {
            currentStep = step;
            UpdateSidebar(step);
            contentPanel.Controls.Clear();

            if (step == 0)
            {
                BuildWelcomeStep();
            }
            else if (step == 1)
            {
                BuildOptionsStep();
            }
            else if (step == 2)
            {
                BuildProgressStep();
            }
            else if (step == 3)
            {
                BuildCompleteStep();
            }
        }

        private void BuildWelcomeStep()
        {
            int y = 20;
            if (existingInstall != null)
            {
                var hdr = new Label
                {
                    Text = "Upgrade or Manage " + Program.APP_NAME,
                    Font = new Font("Segoe UI", 12.5f, FontStyle.Bold),
                    ForeColor = Color.FromArgb(15, 23, 42),
                    Location = new Point(22, y),
                    Size = new Size(406, 28)
                };
                contentPanel.Controls.Add(hdr);
                y += 34;

                var card = new Panel
                {
                    Location = new Point(22, y),
                    Size = new Size(402, 74),
                    BackColor = Color.FromArgb(239, 246, 255),
                    BorderStyle = BorderStyle.FixedSingle
                };
                var cardLbl = new Label
                {
                    Text = "Existing installation detected (v" + existingInstall.Version + ")\n"
                         + "Location: " + existingInstall.PathDir + "\n"
                         + "Upgrading updates the app & browser extension while keeping all downloads and settings.",
                    Location = new Point(10, 8),
                    Size = new Size(382, 58),
                    ForeColor = Color.FromArgb(30, 58, 138),
                    Font = new Font("Segoe UI", 8.25f)
                };
                card.Controls.Add(cardLbl);
                contentPanel.Controls.Add(card);
                y += 86;

                var actLbl = new Label
                {
                    Text = "Choose an action:",
                    Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                    ForeColor = Color.FromArgb(51, 65, 85),
                    Location = new Point(22, y),
                    AutoSize = true
                };
                contentPanel.Controls.Add(actLbl);
                y += 24;

                rbUpgrade = new RadioButton
                {
                    Text = "Upgrade / Update to v" + Program.APP_VERSION + " (Recommended — keep settings & history)",
                    Location = new Point(24, y),
                    Size = new Size(404, 24),
                    Checked = (installMode == "upgrade")
                };
                rbFresh = new RadioButton
                {
                    Text = "Clean Reinstall / Choose custom folder",
                    Location = new Point(24, y + 28),
                    Size = new Size(404, 24),
                    Checked = (installMode == "fresh")
                };
                rbUninstall = new RadioButton
                {
                    Text = "Uninstall " + Program.APP_NAME + " from this PC",
                    Location = new Point(24, y + 56),
                    Size = new Size(404, 24),
                    Checked = (installMode == "uninstall")
                };
                rbUpgrade.CheckedChanged += (s, e) => { if (rbUpgrade.Checked) { installMode = "upgrade"; UpdateWelcomeButton(); } };
                rbFresh.CheckedChanged += (s, e) => { if (rbFresh.Checked) { installMode = "fresh"; UpdateWelcomeButton(); } };
                rbUninstall.CheckedChanged += (s, e) => { if (rbUninstall.Checked) { installMode = "uninstall"; UpdateWelcomeButton(); } };
                contentPanel.Controls.Add(rbUpgrade);
                contentPanel.Controls.Add(rbFresh);
                contentPanel.Controls.Add(rbUninstall);
                y += 92;
            }
            else
            {
                var hdr = new Label
                {
                    Text = "Welcome to " + Program.APP_NAME,
                    Font = new Font("Segoe UI", 13.5f, FontStyle.Bold),
                    ForeColor = Color.FromArgb(15, 23, 42),
                    Location = new Point(22, y),
                    Size = new Size(406, 30)
                };
                contentPanel.Controls.Add(hdr);
                y += 38;

                var desc = new Label
                {
                    Text = "This wizard installs Polly IT Download Manager cleanly on your PC.\n\n"
                         + "Included advantages over standard downloaders:\n"
                         + "  • Up to 32x multi-threaded download acceleration + Instant Resume\n"
                         + "  • YouTube & 1,800+ sites HD/4K/MP3 engine + QuickJS runtime\n"
                         + "  • Site Grabber, Batch Downloader, Speed Limiter & Queue Scheduler\n"
                         + "  • Chrome, Edge, Brave & Firefox extensions + Bengali Setup Guide",
                    Location = new Point(22, y),
                    Size = new Size(404, 148),
                    ForeColor = Color.FromArgb(51, 65, 85),
                    Font = new Font("Segoe UI", 9f)
                };
                contentPanel.Controls.Add(desc);
                y += 160;
            }

            string bText = detectedBrowsers.Count > 0 ? string.Join(", ", detectedBrowsers.ToArray()) : "None detected";
            var scanBox = new Panel
            {
                Location = new Point(22, Math.Max(y, 290)),
                Size = new Size(402, 56),
                BackColor = Color.FromArgb(240, 253, 244),
                BorderStyle = BorderStyle.FixedSingle
            };
            var scanLbl = new Label
            {
                Text = "Smart Scan — Detected Browsers: " + bText,
                Location = new Point(10, 10),
                Size = new Size(382, 38),
                ForeColor = Color.FromArgb(22, 101, 52),
                Font = new Font("Segoe UI", 8.5f, FontStyle.Bold)
            };
            scanBox.Controls.Add(scanLbl);
            contentPanel.Controls.Add(scanBox);

            backBtn.Enabled = false;
            cancelBtn.Enabled = true;
            UpdateWelcomeButton();
        }

        private void UpdateWelcomeButton()
        {
            nextBtn.Enabled = true;
            if (installMode == "uninstall") nextBtn.Text = "Uninstall >";
            else if (installMode == "upgrade") nextBtn.Text = "Upgrade >";
            else nextBtn.Text = "Next >";
        }

        private void BuildOptionsStep()
        {
            bool isUpg = (installMode == "upgrade");
            var hdr = new Label
            {
                Text = isUpg ? "Upgrade Options" : "Installation Options",
                Font = new Font("Segoe UI", 12.5f, FontStyle.Bold),
                ForeColor = Color.FromArgb(15, 23, 42),
                Location = new Point(22, 22),
                Size = new Size(406, 28)
            };
            contentPanel.Controls.Add(hdr);

            var flbl = new Label
            {
                Text = isUpg ? "Existing Install Folder:" : "Install Folder:",
                ForeColor = Color.FromArgb(51, 65, 85),
                Location = new Point(22, 66),
                AutoSize = true
            };
            contentPanel.Controls.Add(flbl);

            dirTextBox = new TextBox
            {
                Text = installDir,
                Location = new Point(22, 90),
                Size = new Size(314, 24)
            };
            contentPanel.Controls.Add(dirTextBox);

            var browseBtn = new Button
            {
                Text = "Browse...",
                Location = new Point(342, 89),
                Size = new Size(82, 26),
                FlatStyle = FlatStyle.System
            };
            browseBtn.Click += (s, e) =>
            {
                using (var fbd = new FolderBrowserDialog())
                {
                    fbd.SelectedPath = dirTextBox.Text;
                    if (fbd.ShowDialog(this) == DialogResult.OK && !string.IsNullOrEmpty(fbd.SelectedPath))
                    {
                        string p = fbd.SelectedPath;
                        if (!p.EndsWith(Program.APP_NAME, StringComparison.OrdinalIgnoreCase))
                            p = Path.Combine(p, Program.APP_NAME);
                        dirTextBox.Text = p;
                    }
                }
            };
            contentPanel.Controls.Add(browseBtn);

            chkDesktop = new CheckBox
            {
                Text = "Create Desktop shortcut",
                Location = new Point(22, 138),
                Size = new Size(380, 24),
                Checked = createDesktop
            };
            chkStartMenu = new CheckBox
            {
                Text = "Create Start Menu shortcut",
                Location = new Point(22, 168),
                Size = new Size(380, 24),
                Checked = createStartMenu
            };
            chkStartup = new CheckBox
            {
                Text = "Launch " + Program.APP_NAME + " automatically on Windows startup",
                Location = new Point(22, 198),
                Size = new Size(400, 24),
                Checked = launchOnStartup
            };
            contentPanel.Controls.Add(chkDesktop);
            contentPanel.Controls.Add(chkStartMenu);
            contentPanel.Controls.Add(chkStartup);

            backBtn.Enabled = true;
            cancelBtn.Enabled = true;
            nextBtn.Enabled = true;
            nextBtn.Text = isUpg ? "Upgrade Now" : "Install";
        }

        private void BuildProgressStep()
        {
            string hdrText = installMode == "uninstall"
                ? "Uninstalling " + Program.APP_NAME + "..."
                : (installMode == "upgrade"
                    ? "Upgrading " + Program.APP_NAME + " to v" + Program.APP_VERSION + "..."
                    : "Installing " + Program.APP_NAME + "...");

            var hdr = new Label
            {
                Text = hdrText,
                Font = new Font("Segoe UI", 11.5f, FontStyle.Bold),
                ForeColor = Color.FromArgb(15, 23, 42),
                Location = new Point(22, 20),
                Size = new Size(406, 48)
            };
            contentPanel.Controls.Add(hdr);

            statusLabel = new Label
            {
                Text = "Preparing...",
                ForeColor = Color.FromArgb(71, 85, 105),
                Location = new Point(22, 78),
                Size = new Size(402, 24)
            };
            contentPanel.Controls.Add(statusLabel);

            progressBar = new ProgressBar
            {
                Location = new Point(22, 108),
                Size = new Size(402, 22),
                Minimum = 0,
                Maximum = 100,
                Value = 5
            };
            contentPanel.Controls.Add(progressBar);

            backBtn.Enabled = false;
            nextBtn.Enabled = false;
            cancelBtn.Enabled = false;

            Thread t = new Thread(installMode == "uninstall" ? new ThreadStart(RunUninstall) : new ThreadStart(RunInstall));
            t.IsBackground = true;
            t.Start();
        }

        private void BuildCompleteStep()
        {
            string title, msg;
            if (installMode == "uninstall")
            {
                title = "Uninstall Complete!";
                msg = Program.APP_NAME + " has been removed and browser extensions were signaled to auto-disable.";
            }
            else if (installMode == "upgrade")
            {
                title = "Upgrade to v" + Program.APP_VERSION + " Complete!";
                msg = Program.APP_NAME + " has been upgraded cleanly. All your downloads and settings were preserved.";
            }
            else
            {
                title = "Installation Complete!";
                msg = Program.APP_NAME + " has been installed successfully on your computer.";
            }

            var hdr = new Label
            {
                Text = title,
                Font = new Font("Segoe UI", 13.5f, FontStyle.Bold),
                ForeColor = Color.FromArgb(21, 128, 61),
                Location = new Point(22, 22),
                Size = new Size(406, 30)
            };
            contentPanel.Controls.Add(hdr);

            var lbl = new Label
            {
                Text = msg,
                ForeColor = Color.FromArgb(51, 65, 85),
                Location = new Point(22, 60),
                Size = new Size(402, 48)
            };
            contentPanel.Controls.Add(lbl);

            if (installMode != "uninstall")
            {
                int y = 118;
                ExtScanResult scan = extScan ?? ScanInstalledExtensionIds();
                string extChkText;
                if (scan.Browsers.Count > 0)
                {
                    var banner = new Panel
                    {
                        Location = new Point(22, y),
                        Size = new Size(402, 46),
                        BackColor = Color.FromArgb(240, 253, 244),
                        BorderStyle = BorderStyle.FixedSingle
                    };
                    banner.Controls.Add(new Label
                    {
                        Text = "Extension detected (" + string.Join(", ", scan.Browsers.ToArray()) + ") — auto-enabled!",
                        ForeColor = Color.FromArgb(22, 101, 52),
                        Font = new Font("Segoe UI", 8.5f, FontStyle.Bold),
                        Location = new Point(10, 12),
                        Size = new Size(382, 24)
                    });
                    contentPanel.Controls.Add(banner);
                    y += 58;
                    openExtFolder = false;
                    extChkText = "Open Browser Extension folder (re-add or update manually)";
                }
                else
                {
                    openExtFolder = true;
                    extChkText = "Open browser extension setup now (1-click Load unpacked)";
                }

                chkLaunchNow = new CheckBox
                {
                    Text = "Launch " + Program.APP_NAME + " now",
                    Location = new Point(22, y),
                    Size = new Size(390, 24),
                    Checked = true
                };
                chkOpenExt = new CheckBox
                {
                    Text = extChkText,
                    Location = new Point(22, y + 30),
                    Size = new Size(400, 24),
                    Checked = openExtFolder
                };
                contentPanel.Controls.Add(chkLaunchNow);
                contentPanel.Controls.Add(chkOpenExt);
            }

            backBtn.Enabled = false;
            cancelBtn.Enabled = false;
            nextBtn.Enabled = true;
            nextBtn.Text = "Finish";
        }

        private void OnNextClick(object sender, EventArgs e)
        {
            if (currentStep == 0)
            {
                if (installMode == "uninstall")
                {
                    if (MessageBox.Show(
                        this,
                        "Are you sure you want to uninstall " + Program.APP_NAME + " from:\n" + installDir + "?",
                        "Uninstall " + Program.APP_NAME,
                        MessageBoxButtons.YesNo,
                        MessageBoxIcon.Question) != DialogResult.Yes)
                        return;
                    ShowStep(2);
                }
                else
                {
                    ShowStep(1);
                }
            }
            else if (currentStep == 1)
            {
                installDir = (dirTextBox != null ? dirTextBox.Text.Trim() : installDir);
                if (string.IsNullOrEmpty(installDir)) installDir = DefaultProgramsDir;
                createDesktop = chkDesktop != null && chkDesktop.Checked;
                createStartMenu = chkStartMenu != null && chkStartMenu.Checked;
                launchOnStartup = chkStartup != null && chkStartup.Checked;
                ShowStep(2);
            }
            else if (currentStep == 3)
            {
                if (installMode != "uninstall")
                {
                    if (chkLaunchNow != null && chkLaunchNow.Checked && File.Exists(installedExePath))
                    {
                        try
                        {
                            Process.Start(new ProcessStartInfo
                            {
                                FileName = installedExePath,
                                WorkingDirectory = Path.GetDirectoryName(installedExePath),
                                UseShellExecute = true
                            });
                        }
                        catch { }
                    }
                    if (chkOpenExt != null && chkOpenExt.Checked && Directory.Exists(installedExtDir))
                    {
                        try { Process.Start("explorer.exe", installedExtDir); } catch { }
                        OpenBrowserExtensionsPage();
                    }
                }
                Close();
            }
        }

        private void SetProgress(int pct, string msg)
        {
            if (IsDisposed || !IsHandleCreated) return;
            BeginInvoke((Action)(() =>
            {
                if (progressBar != null && !progressBar.IsDisposed)
                    progressBar.Value = Math.Max(0, Math.Min(100, pct));
                if (statusLabel != null && !statusLabel.IsDisposed)
                    statusLabel.Text = msg;
            }));
        }

        private static void StopRunningInstances()
        {
            string procBase = Path.GetFileNameWithoutExtension(Program.EXE_NAME);
            for (int attempt = 0; attempt < 8; attempt++)
            {
                Process[] procs = Process.GetProcessesByName(procBase);
                if (procs.Length == 0)
                    break;
                foreach (Process p in procs)
                {
                    try { p.Kill(); p.WaitForExit(1500); } catch { }
                    try { p.Dispose(); } catch { }
                }
                RunHidden("taskkill.exe", "/F /T /IM " + Program.EXE_NAME);
                Thread.Sleep(250);
            }
        }

        private static void MoveOrDeleteRuntime(string installDir, List<string> staleTrash)
        {
            if (!Directory.Exists(installDir)) return;
            string oldExe = Path.Combine(installDir, Program.EXE_NAME);
            if (File.Exists(oldExe))
            {
                try { File.SetAttributes(oldExe, FileAttributes.Normal); } catch { }
                try
                {
                    File.Delete(oldExe);
                }
                catch
                {
                    string movedExe = Path.Combine(Path.GetTempPath(), "pollyit_old_exe_" + Guid.NewGuid().ToString("N") + ".bak");
                    try
                    {
                        File.Move(oldExe, movedExe);
                        staleTrash.Add(movedExe);
                    }
                    catch { }
                }
            }
            string oldInternal = Path.Combine(installDir, "_internal");
            if (Directory.Exists(oldInternal))
            {
                try
                {
                    Directory.Delete(oldInternal, true);
                }
                catch
                {
                    string movedDir = Path.Combine(Path.GetTempPath(), "pollyit_old_int_" + Guid.NewGuid().ToString("N"));
                    try
                    {
                        Directory.Move(oldInternal, movedDir);
                        staleTrash.Add(movedDir);
                    }
                    catch { }
                }
            }
        }

        private static void MoveOrCopyDirectory(string src, string dst)
        {
            if (Directory.Exists(dst))
                try { Directory.Delete(dst, true); } catch { }
            try
            {
                Directory.Move(src, dst);
                return;
            }
            catch { }
            CopyDirectory(src, dst);
            try { Directory.Delete(src, true); } catch { }
        }

        private static void MoveOrCopyFile(string src, string dst)
        {
            if (File.Exists(dst))
                try { File.SetAttributes(dst, FileAttributes.Normal); File.Delete(dst); } catch { }
            try
            {
                File.Move(src, dst);
                return;
            }
            catch { }
            File.Copy(src, dst, true);
            try { File.Delete(src); } catch { }
        }

        private void RunInstall()
        {
            string tmpArchive = Path.Combine(Path.GetTempPath(), "pollyit_payload_" + Guid.NewGuid().ToString("N") + ".tar.xz");
            string stageParent = Path.GetDirectoryName(installDir);
            if (string.IsNullOrEmpty(stageParent) || !Directory.Exists(stageParent))
                stageParent = Path.GetTempPath();
            string stageDir = Path.Combine(stageParent, "_pollyit_stage_" + Guid.NewGuid().ToString("N"));
            var staleTrash = new List<string>();
            try
            {
                SetProgress(12, "Unpacking compressed application archive...");
                Assembly asm = Assembly.GetExecutingAssembly();
                string resName = null;
                foreach (string rn in asm.GetManifestResourceNames())
                {
                    if (rn.EndsWith(Program.PAYLOAD_RESOURCE_NAME, StringComparison.OrdinalIgnoreCase))
                    {
                        resName = rn;
                        break;
                    }
                }
                if (resName == null)
                    throw new InvalidOperationException("Embedded installer payload missing.");

                using (Stream src = asm.GetManifestResourceStream(resName))
                using (FileStream dst = File.Create(tmpArchive))
                {
                    byte[] buf = new byte[262144];
                    long total = src.Length > 0 ? src.Length : 1;
                    long copied = 0;
                    int read;
                    while ((read = src.Read(buf, 0, buf.Length)) > 0)
                    {
                        dst.Write(buf, 0, read);
                        copied += read;
                        int pct = 12 + (int)(copied * 26 / total);
                        SetProgress(pct, "Staging installation archive...");
                    }
                }

                SetProgress(42, "Extracting application files (LZMA2)...");
                try
                {
                    Directory.CreateDirectory(stageDir);
                }
                catch
                {
                    stageDir = Path.Combine(Path.GetTempPath(), "_pollyit_stage_" + Guid.NewGuid().ToString("N"));
                    Directory.CreateDirectory(stageDir);
                }
                string tarExe = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "tar.exe");
                if (!File.Exists(tarExe)) tarExe = "tar.exe";

                int tarExit = 0;
                string tarErr = "";
                var psi = new ProcessStartInfo
                {
                    FileName = tarExe,
                    Arguments = "-xf \"" + tmpArchive + "\" -C \"" + stageDir + "\"",
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardError = true
                };
                using (Process proc = Process.Start(psi))
                {
                    tarErr = proc.StandardError.ReadToEnd();
                    proc.WaitForExit();
                    tarExit = proc.ExitCode;
                }
                if (tarExit != 0)
                    throw new InvalidOperationException("Archive extraction failed (" + tarExit + "): " + tarErr);

                string stagedExe = Path.Combine(stageDir, Program.EXE_NAME);
                string stagedInternal = Path.Combine(stageDir, "_internal");
                if (!File.Exists(stagedExe) || !File.Exists(Path.Combine(stagedInternal, "python312.dll")))
                    throw new InvalidOperationException("Staged Python runtime is incomplete.");

                SetProgress(64, "Closing running instances...");
                StopRunningInstances();

                if (installMode == "fresh" && Directory.Exists(installDir) && existingInstall != null
                    && string.Equals(installDir, existingInstall.PathDir, StringComparison.OrdinalIgnoreCase))
                {
                    SetProgress(68, "Cleaning previous program files...");
                    try { Directory.Delete(installDir, true); } catch { }
                }

                SetProgress(72, "Refreshing runtime libraries...");
                MoveOrDeleteRuntime(installDir, staleTrash);
                Directory.CreateDirectory(installDir);

                // Deploy _internal before moving the EXE so browsers or users never launch an EXE with an incomplete runtime.
                string targetInternal = Path.Combine(installDir, "_internal");
                MoveOrCopyDirectory(stagedInternal, targetInternal);
                foreach (string entry in Directory.GetDirectories(stageDir))
                {
                    string name = Path.GetFileName(entry);
                    if (!string.Equals(name, "_internal", StringComparison.OrdinalIgnoreCase))
                        MoveOrCopyDirectory(entry, Path.Combine(installDir, name));
                }
                foreach (string file in Directory.GetFiles(stageDir))
                {
                    string name = Path.GetFileName(file);
                    if (!string.Equals(name, Program.EXE_NAME, StringComparison.OrdinalIgnoreCase))
                        MoveOrCopyFile(file, Path.Combine(installDir, name));
                }

                SetProgress(80, "Installing browser extensions & icons...");
                installedExePath = Path.Combine(installDir, Program.EXE_NAME);
                MoveOrCopyFile(stagedExe, installedExePath);
                if (!File.Exists(installedExePath))
                    throw new FileNotFoundException("Extracted executable not found", installedExePath);

                string icoPath = Path.Combine(installDir, "app_icon.ico");
                string internalIco = Path.Combine(installDir, "_internal", "app_icon.ico");
                if (!File.Exists(icoPath) && File.Exists(internalIco))
                    File.Copy(internalIco, icoPath, true);

                foreach (string extFolder in new[] { "browser_extension", "browser_extension_firefox" })
                {
                    string internalExt = Path.Combine(installDir, "_internal", extFolder);
                    string topExt = Path.Combine(installDir, extFolder);
                    if (Directory.Exists(internalExt))
                    {
                        if (Directory.Exists(topExt))
                            try { Directory.Delete(topExt, true); } catch { }
                        CopyDirectory(internalExt, topExt);
                    }
                }
                installedExtDir = Path.Combine(installDir, "browser_extension");

                SetProgress(88, "Creating shortcuts...");
                string deskLnk = GetDesktopShortcutPath();
                string startLnk = GetStartMenuShortcutPath();
                if (createDesktop)
                    CreateShortcut(installedExePath, deskLnk, icoPath, installDir);
                if (createStartMenu)
                {
                    Directory.CreateDirectory(Path.GetDirectoryName(startLnk));
                    CreateShortcut(installedExePath, startLnk, icoPath, installDir);
                }

                SetProgress(94, "Registering startup, browser host & uninstaller...");
                RegisterStartup(installedExePath, launchOnStartup);
                extScan = ScanInstalledExtensionIds();
                RegisterNativeMessaging(installDir, installedExePath, extScan.Ids);
                long kb = GetDirectorySizeKb(installDir);
                RegisterUninstaller(installDir, File.Exists(icoPath) ? icoPath : installedExePath, (int)Math.Max(1024, kb));

                if (autoUpdate)
                {
                    SetProgress(100, "Update complete! Launching " + Program.APP_NAME + "...");
                    Thread.Sleep(250);
                    BeginInvoke((Action)(() =>
                    {
                        if (relaunchAfterUpdate && File.Exists(installedExePath))
                        {
                            try
                            {
                                Process.Start(new ProcessStartInfo
                                {
                                    FileName = installedExePath,
                                    WorkingDirectory = Path.GetDirectoryName(installedExePath),
                                    UseShellExecute = true
                                });
                            }
                            catch { }
                        }
                        Close();
                    }));
                }
                else
                {
                    SetProgress(100, "Done!");
                    Thread.Sleep(250);
                    BeginInvoke((Action)(() => ShowStep(3)));
                }
            }
            catch (Exception ex)
            {
                BeginInvoke((Action)(() =>
                {
                    autoUpdate = false;
                    MessageBox.Show(this, ex.Message, "Installation Error", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    cancelBtn.Enabled = true;
                    ShowStep(1);
                }));
            }
            finally
            {
                try { if (File.Exists(tmpArchive)) File.Delete(tmpArchive); } catch { }
                try { if (Directory.Exists(stageDir)) Directory.Delete(stageDir, true); } catch { }
                foreach (string trash in staleTrash)
                {
                    try
                    {
                        if (File.Exists(trash)) File.Delete(trash);
                        else if (Directory.Exists(trash)) Directory.Delete(trash, true);
                    }
                    catch { }
                }
            }
        }

        private void RunUninstall()
        {
            try
            {
                SetProgress(15, "Notifying browser extension to auto-disable...");
                try
                {
                    var req = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:45920/api/uninstall_notify");
                    req.Method = "POST";
                    req.Timeout = 800;
                    using (var s = req.GetRequestStream()) s.Write(new byte[] { (byte)'{', (byte)'}' }, 0, 2);
                    using (var r = req.GetResponse()) { }
                    Thread.Sleep(300);
                }
                catch { }

                SetProgress(30, "Stopping running instances...");
                StopRunningInstances();

                SetProgress(55, "Removing shortcuts, startup & browser native host...");
                TryDeleteFile(GetDesktopShortcutPath());
                TryDeleteFile(GetStartMenuShortcutPath());
                RegisterStartup("", false);
                UnregisterNativeMessaging();
                try { Registry.CurrentUser.DeleteSubKeyTree(Program.UNINSTALL_REG_KEY, false); } catch { }

                SetProgress(80, "Removing application files...");
                if (Directory.Exists(installDir))
                    try { Directory.Delete(installDir, true); } catch { }

                SetProgress(100, "Uninstall complete!");
                Thread.Sleep(250);
                BeginInvoke((Action)(() => ShowStep(3)));
            }
            catch (Exception ex)
            {
                BeginInvoke((Action)(() =>
                {
                    MessageBox.Show(this, ex.Message, "Uninstall Error", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    cancelBtn.Enabled = true;
                    ShowStep(0);
                }));
            }
        }

        private static ExistingInstallInfo DetectExistingInstallation()
        {
            try
            {
                using (RegistryKey key = Registry.CurrentUser.OpenSubKey(Program.UNINSTALL_REG_KEY))
                {
                    if (key != null)
                    {
                        string loc = Convert.ToString(key.GetValue("InstallLocation"));
                        string ver = Convert.ToString(key.GetValue("DisplayVersion"));
                        if (!string.IsNullOrEmpty(loc) && File.Exists(Path.Combine(loc, Program.EXE_NAME)))
                            return new ExistingInstallInfo { PathDir = loc, Version = string.IsNullOrEmpty(ver) ? "Installed" : ver };
                    }
                }
            }
            catch { }

            if (File.Exists(Path.Combine(DefaultProgramsDir, Program.EXE_NAME)))
                return new ExistingInstallInfo { PathDir = DefaultProgramsDir, Version = "Installed" };
            return null;
        }

        private static List<string> DetectInstalledBrowsers()
        {
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            var map = new Dictionary<string, string[]>
            {
                { "Google Chrome", new[] {
                    @"C:\Program Files\Google\Chrome\Application\chrome.exe",
                    @"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                    Path.Combine(local, @"Google\Chrome\Application\chrome.exe") } },
                { "Microsoft Edge", new[] {
                    @"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                    @"C:\Program Files\Microsoft\Edge\Application\msedge.exe" } },
                { "Brave", new[] {
                    @"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
                    Path.Combine(local, @"BraveSoftware\Brave-Browser\Application\brave.exe") } },
                { "Opera", new[] { Path.Combine(local, @"Programs\Opera\opera.exe") } },
                { "Mozilla Firefox", new[] {
                    @"C:\Program Files\Mozilla Firefox\firefox.exe",
                    @"C:\Program Files (x86)\Mozilla Firefox\firefox.exe" } },
            };
            var found = new List<string>();
            foreach (var kv in map)
            {
                foreach (string p in kv.Value)
                {
                    if (File.Exists(p)) { found.Add(kv.Key); break; }
                }
            }
            return found;
        }

        private static ExtScanResult ScanInstalledExtensionIds()
        {
            var res = new ExtScanResult();
            res.Ids.Add(Program.FIXED_EXT_ID);
            res.Ids.Add(Program.EDGE_STORE_EXT_ID);
            if (!string.IsNullOrEmpty(Program.CHROME_STORE_EXT_ID))
                res.Ids.Add(Program.CHROME_STORE_EXT_ID);
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            var roots = new[]
            {
                new[] { "Google Chrome", Path.Combine(local, @"Google\Chrome\User Data") },
                new[] { "Microsoft Edge", Path.Combine(local, @"Microsoft\Edge\User Data") },
                new[] { "Brave", Path.Combine(local, @"BraveSoftware\Brave-Browser\User Data") }
            };
            foreach (var r in roots)
            {
                string bname = r[0], udata = r[1];
                if (!Directory.Exists(udata)) continue;
                bool matched = false;
                foreach (string prof in new[] { "Default", "Profile 1", "Profile 2" })
                {
                    string pref = Path.Combine(udata, prof, "Preferences");
                    if (!File.Exists(pref)) continue;
                    try
                    {
                        string text = File.ReadAllText(pref, Encoding.UTF8);
                        if (text.IndexOf(Program.FIXED_EXT_ID, StringComparison.OrdinalIgnoreCase) >= 0
                            || text.IndexOf(Program.EDGE_STORE_EXT_ID, StringComparison.OrdinalIgnoreCase) >= 0
                            || text.IndexOf("polly it download manager", StringComparison.OrdinalIgnoreCase) >= 0)
                        {
                            matched = true;
                            var m = Regex.Matches(text, "\"([a-p]{32})\"\\s*:\\s*\\{[^}]*polly it download manager", RegexOptions.IgnoreCase);
                            foreach (Match match in m)
                            {
                                string eid = match.Groups[1].Value;
                                if (!res.Ids.Contains(eid)) res.Ids.Add(eid);
                            }
                        }
                    }
                    catch { }
                }
                if (matched && !res.Browsers.Contains(bname)) res.Browsers.Add(bname);
            }
            return res;
        }

        private static void RegisterNativeMessaging(string dir, string exePath, List<string> ids)
        {
            string escapedExe = exePath.Replace("\\", "\\\\").Replace("\"", "\\\"");
            var origins = new List<string>();
            foreach (string id in ids)
                origins.Add("    \"chrome-extension://" + id + "/\"");

            string crManifest = Path.Combine(dir, "native_host_chromium.json");
            Encoding utf8NoBom = new UTF8Encoding(false);
            File.WriteAllText(crManifest,
                "{\n" +
                "  \"name\": \"" + Program.NATIVE_HOST_NAME + "\",\n" +
                "  \"description\": \"" + Program.APP_NAME + " Native Host\",\n" +
                "  \"path\": \"" + escapedExe + "\",\n" +
                "  \"type\": \"stdio\",\n" +
                "  \"allowed_origins\": [\n" + string.Join(",\n", origins.ToArray()) + "\n  ]\n" +
                "}\n",
                utf8NoBom);

            string ffManifest = Path.Combine(dir, "native_host_firefox.json");
            File.WriteAllText(ffManifest,
                "{\n" +
                "  \"name\": \"" + Program.NATIVE_HOST_NAME + "\",\n" +
                "  \"description\": \"" + Program.APP_NAME + " Native Host\",\n" +
                "  \"path\": \"" + escapedExe + "\",\n" +
                "  \"type\": \"stdio\",\n" +
                "  \"allowed_extensions\": [\n    \"" + Program.FIREFOX_EXT_ID + "\",\n    \"" + Program.FIREFOX_SELF_EXT_ID + "\"\n  ]\n" +
                "}\n",
                utf8NoBom);

            foreach (string root in new[]
            {
                @"Software\Google\Chrome\NativeMessagingHosts\" + Program.NATIVE_HOST_NAME,
                @"Software\Microsoft\Edge\NativeMessagingHosts\" + Program.NATIVE_HOST_NAME,
                @"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\" + Program.NATIVE_HOST_NAME,
            })
            {
                try
                {
                    using (RegistryKey k = Registry.CurrentUser.CreateSubKey(root))
                        if (k != null) k.SetValue("", crManifest, RegistryValueKind.String);
                }
                catch { }
            }
            try
            {
                using (RegistryKey k = Registry.CurrentUser.CreateSubKey(@"Software\Mozilla\NativeMessagingHosts\" + Program.NATIVE_HOST_NAME))
                    if (k != null) k.SetValue("", ffManifest, RegistryValueKind.String);
            }
            catch { }

            RegisterStoreAutoInstallExtensions();
        }

        private static void RegisterStoreAutoInstallExtensions()
        {
            if (!string.IsNullOrEmpty(Program.EDGE_STORE_EXT_ID))
            {
                try
                {
                    using (RegistryKey k = Registry.CurrentUser.CreateSubKey(@"Software\Microsoft\Edge\Extensions\" + Program.EDGE_STORE_EXT_ID))
                        if (k != null) k.SetValue("update_url", "https://edge.microsoft.com/extensionwebstorebase/v1/crx", RegistryValueKind.String);
                }
                catch { }
            }
            if (!string.IsNullOrEmpty(Program.CHROME_STORE_EXT_ID))
            {
                try
                {
                    using (RegistryKey k = Registry.CurrentUser.CreateSubKey(@"Software\Google\Chrome\Extensions\" + Program.CHROME_STORE_EXT_ID))
                        if (k != null) k.SetValue("update_url", "https://clients2.google.com/service/update2/crx", RegistryValueKind.String);
                }
                catch { }
            }
        }

        private static void UnregisterNativeMessaging()
        {
            foreach (string root in new[]
            {
                @"Software\Google\Chrome\NativeMessagingHosts\" + Program.NATIVE_HOST_NAME,
                @"Software\Microsoft\Edge\NativeMessagingHosts\" + Program.NATIVE_HOST_NAME,
                @"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\" + Program.NATIVE_HOST_NAME,
                @"Software\Mozilla\NativeMessagingHosts\" + Program.NATIVE_HOST_NAME,
                @"Software\Microsoft\Edge\Extensions\" + Program.EDGE_STORE_EXT_ID,
            })
            {
                try { Registry.CurrentUser.DeleteSubKeyTree(root, false); } catch { }
            }
            if (!string.IsNullOrEmpty(Program.CHROME_STORE_EXT_ID))
            {
                try { Registry.CurrentUser.DeleteSubKeyTree(@"Software\Google\Chrome\Extensions\" + Program.CHROME_STORE_EXT_ID, false); } catch { }
            }
        }

        private static void RegisterUninstaller(string dir, string iconPath, int sizeKb)
        {
            string vbsPath = Path.Combine(dir, "uninstall.vbs");
            string batPath = Path.Combine(dir, "uninstall.bat");
            string deskLnk = GetDesktopShortcutPath();
            string startLnk = GetStartMenuShortcutPath();

            string instEsc = dir.Replace("\"", "\"\"");
            string deskEsc = deskLnk.Replace("\"", "\"\"");
            string startEsc = startLnk.Replace("\"", "\"\"");

            string vbs = string.Join("\r\n", new[]
            {
                "Option Explicit",
                "Dim sh, fso, tempDir, tempScript, ans",
                "Set sh = CreateObject(\"WScript.Shell\")",
                "Set fso = CreateObject(\"Scripting.FileSystemObject\")",
                "tempDir = sh.ExpandEnvironmentStrings(\"%TEMP%\")",
                "sh.CurrentDirectory = tempDir",
                "tempScript = fso.BuildPath(tempDir, \"polly_uninstall.vbs\")",
                "If LCase(WScript.ScriptFullName) <> LCase(tempScript) Then",
                "    fso.CopyFile WScript.ScriptFullName, tempScript, True",
                "    sh.Run \"wscript.exe \"\"\" & tempScript & \"\"\"\", 1, False",
                "    WScript.Quit",
                "End If",
                "ans = MsgBox(\"Are you sure you want to uninstall " + Program.APP_NAME + "?\", vbYesNo + vbQuestion, \"Uninstall " + Program.APP_NAME + "\")",
                "If ans <> vbYes Then",
                "    On Error Resume Next",
                "    fso.DeleteFile WScript.ScriptFullName, True",
                "    WScript.Quit",
                "End If",
                "On Error Resume Next",
                "Dim http",
                "Set http = CreateObject(\"MSXML2.XMLHTTP\")",
                "http.Open \"POST\", \"http://127.0.0.1:45920/api/uninstall_notify\", False",
                "http.Send \"{}\"",
                "WScript.Sleep 350",
                "sh.Run \"taskkill /F /IM " + Program.EXE_NAME + "\", 0, True",
                "WScript.Sleep 500",
                "If fso.FileExists(\"" + deskEsc + "\") Then fso.DeleteFile \"" + deskEsc + "\", True",
                "If fso.FileExists(\"" + startEsc + "\") Then fso.DeleteFile \"" + startEsc + "\", True",
                "sh.Run \"reg delete \"\"HKCU\\" + Program.UNINSTALL_REG_KEY + "\"\" /f\", 0, True",
                "sh.Run \"reg delete \"\"HKCU\\" + Program.RUN_REG_KEY + "\"\" /v \"\"" + Program.APP_NAME + "\"\" /f\", 0, True",
                "sh.Run \"reg delete \"\"HKCU\\Software\\Google\\Chrome\\NativeMessagingHosts\\" + Program.NATIVE_HOST_NAME + "\"\" /f\", 0, True",
                "sh.Run \"reg delete \"\"HKCU\\Software\\Microsoft\\Edge\\NativeMessagingHosts\\" + Program.NATIVE_HOST_NAME + "\"\" /f\", 0, True",
                "sh.Run \"reg delete \"\"HKCU\\Software\\BraveSoftware\\Brave-Browser\\NativeMessagingHosts\\" + Program.NATIVE_HOST_NAME + "\"\" /f\", 0, True",
                "sh.Run \"reg delete \"\"HKCU\\Software\\Mozilla\\NativeMessagingHosts\\" + Program.NATIVE_HOST_NAME + "\"\" /f\", 0, True",
                "sh.Run \"reg delete \"\"HKCU\\Software\\Microsoft\\Edge\\Extensions\\" + Program.EDGE_STORE_EXT_ID + "\"\" /f\", 0, True",
                !string.IsNullOrEmpty(Program.CHROME_STORE_EXT_ID)
                    ? "sh.Run \"reg delete \"\"HKCU\\Software\\Google\\Chrome\\Extensions\\" + Program.CHROME_STORE_EXT_ID + "\"\" /f\", 0, True"
                    : "'",
                "If fso.FolderExists(\"" + instEsc + "\") Then fso.DeleteFolder \"" + instEsc + "\", True",
                "If fso.FolderExists(\"" + instEsc + "\") Then sh.Run \"cmd /c rmdir /S /Q \"\"" + instEsc + "\"\"\", 0, True",
                "MsgBox \"" + Program.APP_NAME + " has been successfully uninstalled.\", vbInformation, \"Uninstall Complete\"",
                "fso.DeleteFile WScript.ScriptFullName, True"
            });
            File.WriteAllText(vbsPath, vbs, Encoding.Default);

            File.WriteAllText(batPath,
                "@echo off\r\ncd /d \"%TEMP%\"\r\ncopy /Y \"%~dp0uninstall.vbs\" \"%TEMP%\\polly_uninstall.vbs\" >nul 2>&1\r\nstart \"\" wscript.exe \"%TEMP%\\polly_uninstall.vbs\"\r\nexit /b 0\r\n",
                Encoding.UTF8);

            try
            {
                using (RegistryKey key = Registry.CurrentUser.CreateSubKey(Program.UNINSTALL_REG_KEY))
                {
                    if (key != null)
                    {
                        key.SetValue("DisplayName", Program.APP_NAME, RegistryValueKind.String);
                        key.SetValue("DisplayVersion", Program.APP_VERSION, RegistryValueKind.String);
                        key.SetValue("Publisher", "Polly IT", RegistryValueKind.String);
                        key.SetValue("InstallLocation", dir, RegistryValueKind.String);
                        key.SetValue("DisplayIcon", iconPath, RegistryValueKind.String);
                        key.SetValue("UninstallString", "wscript.exe \"" + vbsPath + "\"", RegistryValueKind.String);
                        key.SetValue("EstimatedSize", sizeKb, RegistryValueKind.DWord);
                    }
                }
            }
            catch { }
        }

        private static void OpenBrowserExtensionsPage()
        {
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            var list = new[]
            {
                new[] { @"C:\Program Files\Google\Chrome\Application\chrome.exe", "chrome://extensions" },
                new[] { @"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe", "chrome://extensions" },
                new[] { Path.Combine(local, @"Google\Chrome\Application\chrome.exe"), "chrome://extensions" },
                new[] { @"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "edge://extensions" },
                new[] { @"C:\Program Files\Microsoft\Edge\Application\msedge.exe", "edge://extensions" },
                new[] { @"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe", "brave://extensions" },
            };
            foreach (var item in list)
            {
                if (File.Exists(item[0]))
                {
                    try { Process.Start(item[0], item[1]); return; } catch { }
                }
            }
        }

        private static string GetDesktopShortcutPath()
        {
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), Program.APP_NAME + ".lnk");
        }

        private static string GetStartMenuShortcutPath()
        {
            return Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
                @"Microsoft\Windows\Start Menu\Programs",
                Program.APP_NAME + ".lnk");
        }

        private static bool IsStartupRegistered()
        {
            try
            {
                using (RegistryKey k = Registry.CurrentUser.OpenSubKey(Program.RUN_REG_KEY))
                    return k != null && k.GetValue(Program.APP_NAME) != null;
            }
            catch { return false; }
        }

        private static void RegisterStartup(string exePath, bool enabled)
        {
            try
            {
                using (RegistryKey k = Registry.CurrentUser.CreateSubKey(Program.RUN_REG_KEY))
                {
                    if (k == null) return;
                    if (enabled && !string.IsNullOrEmpty(exePath))
                        k.SetValue(Program.APP_NAME, "\"" + exePath + "\" --minimized", RegistryValueKind.String);
                    else
                        try { k.DeleteValue(Program.APP_NAME, false); } catch { }
                }
            }
            catch { }
        }

        private static void CreateShortcut(string target, string lnkPath, string iconPath, string workDir)
        {
            try
            {
                Type t = Type.GetTypeFromProgID("WScript.Shell");
                if (t == null) return;
                object shell = Activator.CreateInstance(t);
                object sc = t.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { lnkPath });
                Type st = sc.GetType();
                st.InvokeMember("TargetPath", BindingFlags.SetProperty, null, sc, new object[] { target });
                st.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, sc, new object[] { workDir });
                if (File.Exists(iconPath))
                    st.InvokeMember("IconLocation", BindingFlags.SetProperty, null, sc, new object[] { iconPath });
                st.InvokeMember("Save", BindingFlags.InvokeMethod, null, sc, null);
                Marshal.ReleaseComObject(sc);
                Marshal.ReleaseComObject(shell);
            }
            catch { }
        }

        private static void CopyDirectory(string src, string dst)
        {
            Directory.CreateDirectory(dst);
            foreach (string f in Directory.GetFiles(src))
                File.Copy(f, Path.Combine(dst, Path.GetFileName(f)), true);
            foreach (string d in Directory.GetDirectories(src))
                CopyDirectory(d, Path.Combine(dst, Path.GetFileName(d)));
        }

        private static long GetDirectorySizeKb(string dir)
        {
            long bytes = 0;
            try
            {
                foreach (string f in Directory.GetFiles(dir, "*", SearchOption.AllDirectories))
                    bytes += new FileInfo(f).Length;
            }
            catch { }
            return bytes / 1024;
        }

        private static void RunHidden(string file, string args)
        {
            try
            {
                using (Process p = Process.Start(new ProcessStartInfo
                {
                    FileName = file,
                    Arguments = args,
                    UseShellExecute = false,
                    CreateNoWindow = true
                }))
                {
                    if (p != null) p.WaitForExit(3000);
                }
            }
            catch { }
        }

        private static void TryDeleteFile(string path)
        {
            try { if (File.Exists(path)) File.Delete(path); } catch { }
        }
    }
}
