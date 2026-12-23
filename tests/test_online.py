"""Selected-egress safety checks, without changing host routing."""
import ipaddress
import json
import subprocess
import unittest
from unittest.mock import patch

from appsbx import network_helper as helper
from appsbx.network import NetworkError, resource_names, subnet_for_id


class RoutingTests(unittest.TestCase):
    def test_all_policy_tables_are_private(self):
        tables = {resource_names(i).route_table for i in range(254)}
        self.assertEqual(len(tables), 254)
        self.assertFalse(tables.intersection({0, 253, 254, 255}))

    def test_fail_closed_on_foreign_route_or_rule(self):
        names = resource_names(54)
        for routes, rules in [
            ([{"dst": "default", "table": names.route_table}], []),
            ([{"dst": "10.200.0.0/16"}], []),
            ([], [{"priority": names.rule_priority + 1}]),
            ([], [{"table": names.route_table}]),
        ]:
            with self.subTest(routes=routes, rules=rules), self.assertRaises(NetworkError):
                helper._check_policy_space(names, subnet_for_id(54), routes, rules)
        helper._check_policy_space(names, subnet_for_id(54), [{"dst": "default"}], [])

    def test_gateway_must_still_be_selected(self):
        link = [{"scope": "link", "dst": "192.0.2.0/24"},
                {"dst": "default", "gateway": "192.0.2.2"}]
        result = subprocess.CompletedProcess([], 0, stdout=json.dumps(link))
        with patch.object(helper, "_run", return_value=result):
            self.assertIsNone(helper._connected_route("test0", ipaddress.ip_address("192.0.2.1")))
            self.assertEqual(helper._connected_route("test0", ipaddress.ip_address("192.0.2.2")),
                             ("192.0.2.0/24", None))

    def test_cleanup_never_deletes_by_priority_or_table_alone(self):
        with patch.object(helper, "_run") as run:
            helper._remove_policy(resource_names(54), subnet_for_id(54))
        self.assertEqual(run.call_count, 3)
        for call in run.call_args_list:
            command = call.args[0]
            if "rule" in command:
                self.assertIn("10.200.54.0/30", command)
            else:
                self.assertEqual(command[-4:], ["table", "10254", "proto", "199"])

    def test_controller_rejects_legacy_protocol(self):
        from types import SimpleNamespace
        with patch.object(helper, "_require_root"), patch.object(helper, "_pdeathsig"), \
             patch.object(helper, "_run") as run, self.assertRaises(NetworkError):
            helper.run(SimpleNamespace(profile_id=54, route_table=254))
        run.assert_not_called()


class OnlineDiagnosticTests(unittest.TestCase):
    def test_combined_check_runs_in_one_guest(self):
        from appsbx import diagnostic
        with patch.object(diagnostic, "check_online") as online, \
             patch.object(diagnostic, "check_graphics") as offline:
            self.assertEqual(diagnostic.main(["--online","wifi","--graphics","glx"]), 0)
            online.assert_called_once()
            self.assertEqual(online.call_args.args[1:], ("wifi", True))
            offline.assert_not_called()

    def test_preflight_fails_before_authorization(self):
        from appsbx import diagnostic
        with patch.object(diagnostic, "helper_issues", return_value=["outdated"]), \
             patch.object(diagnostic, "execute") as launch:
            self.assertEqual(diagnostic.main(["--online","wifi"]), 1)
            self.assertEqual(diagnostic.main(["--online","wifi","--graphics","egl"]), 1)
            launch.assert_not_called()
