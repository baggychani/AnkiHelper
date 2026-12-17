"""Launcher safety checks using mocked sockets and processes only."""

import unittest
from pathlib import Path
from unittest.mock import call, patch

import app


TAURI = app.FRONTEND / "src-tauri"


class LauncherTests(unittest.TestCase):
    def setUp(self):
        sockets = patch("app.socket.socket")
        processes = patch("app.subprocess")
        self.bind = sockets.start().return_value.__enter__.return_value.bind
        self.addCleanup(sockets.stop)
        self.processes = processes.start()
        self.addCleanup(processes.stop)

    def test_busy_backend_preserves_existing_session(self):
        self.bind.side_effect = OSError("address already in use")
        with self.assertRaisesRegex(SystemExit, "8765"):
            app.launch_release(Path("anki-helper.exe"))
        self.assertEqual([], self.processes.mock_calls)

    def test_busy_dev_server_does_not_trigger_cleanup_or_spawn(self):
        self.bind.side_effect = [None, OSError("address already in use")]
        with patch("app.dev_toolchain_ready", return_value=(True, "")):
            with self.assertRaisesRegex(SystemExit, "1420"):
                app.launch_dev()
        self.assertEqual([], self.processes.mock_calls)

    def test_release_uses_only_backend_port(self):
        app.launch_release(app.DESKTOP_APP)
        self.bind.assert_called_once_with(("127.0.0.1", 8765))
        self.assertEqual([call.Popen([str(app.DESKTOP_APP)], cwd=app.DESKTOP_APP.parent)], self.processes.mock_calls)

    def test_native_startup_does_not_terminate_processes(self):
        rust = (TAURI / "src/main.rs").read_text(encoding="utf-8")
        startup = rust.split("if let RunEvent::Exit", 1)[0]
        self.assertNotRegex(startup.lower(), r"stop-process|taskkill|\.kill\(")
        start = startup.split("fn start_backend(", 1)[1]
        self.assertLess(start.index("TcpListener::bind"), start.index("bundled_backend()"))

    def test_setup_checks_for_unsaved_sessions_before_all_replacement_paths(self):
        installer = (TAURI / "windows/installer.nsi").read_text(encoding="utf-8")
        self.assertNotIn("::KillProcess", installer)
        self.assertNotIn("!insertmacro CheckIfAppIsRunning", installer)
        for name in ("${MAINBINARYNAME}.exe", "Anki-Helper.exe", "Anki Helper.exe", "anki-helper-backend.exe"):
            self.assertIn(f'!insertmacro RequireProcessClosed "{name}"', installer)
        for marker, action in [
            ("reinst_uninstall:", "ExecWait"),
            ("Section Install\n", 'File "/oname='),
            ("Section Uninstall\n", 'Delete "$INSTDIR'),
        ]:
            with self.subTest(marker=marker):
                before_action = installer.split(marker, 1)[1].split(action, 1)[0]
                self.assertIn("!insertmacro RequireAnkiHelperClosed", before_action)
        guard = installer.split("!macro RequireProcessClosed ", 1)[1].split("!macroend", 1)[0]
        self.assertIn("::FindProcessCurrentUser", guard)
        self.assertIn("::FindProcess ", guard)
        self.assertIn("Quit", guard)
