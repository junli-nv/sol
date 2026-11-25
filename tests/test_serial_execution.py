"""Exercise automatic input loss and recovery against a real interactive Bash."""
import argparse
import contextlib
import io
import os
import unittest
from unittest.mock import patch

from sol_tools.session import Console, execute, synchronize_shell


class SerialExecutionTest(unittest.TestCase):
    def console(self):
        con = Console(['/bin/bash', '--noprofile', '--norc', '-i'],
                      dict(os.environ, PS1='serial# ', PS2='more> ', PROMPT_COMMAND=''))
        self.addCleanup(con.close)
        con.expect(['serial# '], 3)
        return con

    def run_command(self, con, command="printf 'payload\\n'; exit 7"):
        with contextlib.redirect_stderr(io.StringIO()):
            return execute(con, command, argparse.Namespace(connect_timeout=.3, timeout=3))

    def test_automatic_input_is_paced_but_raw_input_is_unchanged(self):
        con = Console.__new__(Console)
        with patch.object(con, 'send_bytes') as send, patch('sol_tools.session.time.sleep') as sleep:
            con.send('a' * 35)
            self.assertEqual([call.args[0] for call in send.call_args_list],
                             [b'a' * 16, b'a' * 16, b'a' * 3])
            self.assertEqual(sleep.call_count, 2)

    def test_truncated_quote_recovers_from_continuation_prompt(self):
        con = self.console()
        send = con.send
        damaged = False

        def truncate(text):
            nonlocal damaged
            if not damaged and "='' ;" in text:
                damaged = True
                text = text[:-2] + '\r'  # Lose closing quote: Bash waits at PS2.
            send(text)

        with patch.object(con, 'send', side_effect=truncate):
            self.assertEqual(self.run_command(con), (7, 'payload\n'))
        self.assertTrue(damaged)

    def test_lost_data_byte_is_detected_before_execution(self):
        con = self.console()
        send = con.send
        damaged = False

        def drop_byte(text):
            nonlocal damaged
            if not damaged and '}"\'' in text:
                damaged = True
                index = text.index('}"\'') + 3
                text = text[:index] + text[index + 1:]
            send(text)

        with patch.object(con, 'send', side_effect=drop_byte):
            self.assertEqual(self.run_command(con), (7, 'payload\n'))
        self.assertTrue(damaged)

    def test_lost_append_ack_restarts_without_duplicating_payload(self):
        con = self.console()
        expect = con.expect
        count = 0

        def lose_ack(patterns, timeout):
            nonlocal count
            result = expect(patterns, timeout)
            count += 1
            if count == 2:
                raise TimeoutError('simulated lost acknowledgement after append')
            return result

        with patch.object(con, 'expect', side_effect=lose_ack):
            # Multiple chunks ensure that recovery also handles staged prefixes.
            self.assertEqual(self.run_command(con, '#' + 'x' * 400 + '\n'
                                             + "printf 'payload\\n'; exit 7"), (7, 'payload\n'))

    def test_repeated_staging_failure_cancels_ps2_and_never_executes(self):
        con = self.console()
        send = con.send
        submitted = []

        def truncate(text):
            submitted.append(text)
            if "='' ;" in text:
                text = text[:-2] + '\r'
            send(text)

        with patch.object(con, 'send', side_effect=truncate):
            with self.assertRaisesRegex(TimeoutError, 'user command was not started'):
                self.run_command(con)
        self.assertFalse(any('bash -c' in text for text in submitted))
        con.expect(['serial# '], 3)

    def test_execution_timeout_does_not_retry_or_interrupt_user_command(self):
        con = self.console()
        expect, send = con.expect, con.send

        def timeout_after_start(patterns, timeout):
            if '_END' in patterns[0]:
                raise TimeoutError('simulated command timeout')
            return expect(patterns, timeout)

        with patch.object(con, 'expect', side_effect=timeout_after_start), \
                patch.object(con, 'send', wraps=send) as sent:
            with self.assertRaises(TimeoutError):
                self.run_command(con)
            lines = [call.args[0] for call in sent.call_args_list]
        self.assertEqual(sum('bash -c' in line for line in lines), 1)
        self.assertNotIn('\x03', lines)

    def test_initial_probe_recovers_from_a_truncated_quote(self):
        con = self.console()
        send = con.send
        damaged = False

        def truncate(text):
            nonlocal damaged
            if not damaged:
                damaged = True
                text = text[:-2] + '\r'
            send(text)

        with patch.object(con, 'send', side_effect=truncate):
            synchronize_shell(con, .3)
        self.assertTrue(damaged)


if __name__ == '__main__':
    unittest.main()
