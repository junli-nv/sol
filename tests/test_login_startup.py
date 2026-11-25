"""Regressions for residual serial login state and safe detach."""
import contextlib
import io
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from sol_tools import runtime
from sol_tools.session import Console

class LoginStartupTest(unittest.TestCase):
    def login(self, events):
        args = SimpleNamespace(ipmitool="ipmitool", host="test", bmc_user="admin",
            cipher=17, session_log=None, console=False, interactive=False,
            os_user="root", connect_timeout=1, prompt=r"shell# ",
            download=None, upload=None, command="hostname", output=None)
        con = Mock()
        con.expect.side_effect = [(i, None, "") for i in events]
        with patch.object(runtime, "Console", return_value=con), \
             patch.object(runtime, "activate"), \
             patch.object(runtime, "synchronize_shell"), \
             patch.object(runtime, "execute", return_value=(0, "ok\n")), \
             contextlib.redirect_stdout(io.StringIO()):
            result = runtime.run(args, "bmc-secret", "os-secret")
        return con, result

    def test_stale_failure_before_credentials_recovers(self):
        con, result = self.login([2, 0, 1, 3])
        self.assertEqual(result, 0)
        con.send_password.assert_called_once_with("os-secret")
        con.close.assert_called_once()

    def test_stale_password_prompt_is_cancelled_before_login(self):
        con, result = self.login([1, 0, 1, 3])
        self.assertEqual(result, 0)
        self.assertEqual([c.args[0] for c in con.send.call_args_list],
                         ["\r", "\x03", "root\r"])
        con.send_password.assert_called_once_with("os-secret")

    def test_real_password_failure_is_not_retried(self):
        with self.assertRaisesRegex(RuntimeError, "Linux authentication failed"):
            self.login([0, 1, 2])

    def test_repeated_startup_failure_stops(self):
        with self.assertRaisesRegex(RuntimeError, "Linux authentication failed"):
            self.login([2, 2])

    def test_repeated_unknown_password_prompt_stops(self):
        with self.assertRaisesRegex(RuntimeError, "Unexpected password prompt"):
            self.login([1, 1])

    def test_expect_uses_first_output_position(self):
        con = object.__new__(Console)
        con.buffer = "Login incorrect\nubuntu login: "
        result, match, before = con.expect([r"login:", r"Login incorrect"], 1)
        self.assertEqual((result, before), (1, ""))
        self.assertEqual(match.group(), "Login incorrect")

    def test_expect_ties_preserve_pattern_order(self):
        con = object.__new__(Console)
        con.buffer = "login:"
        self.assertEqual(con.expect([r"login:", r"login"], 1)[0], 0)

    def test_close_never_injects_newline(self):
        for boundary in (True, False):
            with self.subTest(boundary=boundary):
                con = object.__new__(Console)
                con.pid, con.fd = 123, 99
                con.input_sent = True
                con._at_line_start = boundary
                con.send = Mock()
                with patch("sol_tools.session.os.waitpid", return_value=(123, 0)), \
                     patch("sol_tools.session.os.close"):
                    con.close()
                if boundary:
                    con.send.assert_called_once_with("~.")
                else:
                    con.send.assert_not_called()
