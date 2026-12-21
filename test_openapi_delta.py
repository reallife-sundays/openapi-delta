import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import openapi_delta as delta

ROOT = Path(__file__).resolve().parent


def parameter(name, *, required=False, where="query"):
    return {"name": name, "in": where, "required": required, "schema": {"type": "string"}}


def doc(get=None, *, common=(), path="/sample", method="get"):
    op = {"responses": {"200": {"description": "OK"}}} if get is None else get
    return {"openapi": "3.1.1", "paths": {path: {"parameters": list(common), method: op}}}


def codes(before, after):
    return [f.code for f in delta.compare(before, after)]


class CompareTest(unittest.TestCase):
    def test_removed_method_with_same_path_kept(self):
        old = doc()
        new = doc()
        new["paths"]["/sample"]["post"] = new["paths"]["/sample"].pop("get")
        self.assertEqual(codes(old, new), ["operation-removed"])

    def test_path_removed_and_new_path_does_not_break_on_its_own(self):
        self.assertEqual(codes(doc(), doc(path="/new")), ["operation-removed"])
        self.assertEqual(codes({"paths": {}}, doc()), [])

    def test_changed_placeholder_name_needs_review(self):
        self.assertEqual(codes(doc(path="/users/{id}"), doc(path="/users/{slug}")),
                         ["path-template-renamed"])

    def test_operation_level_parameter_overrides_path_requirement(self):
        before = doc({"parameters": [parameter("q")]}, common=[parameter("q", required=True)])
        after = doc(common=[parameter("q", required=True)])
        self.assertEqual(codes(before, after), ["parameter-now-required"])

    def test_optional_changes_remain_clear(self):
        before = doc({"parameters": [parameter("existing", required=True)]})
        after = doc({"parameters": [parameter("existing"), parameter("new")]})
        self.assertEqual(codes(before, after), [])

    def test_new_required_param_uses_location_and_name(self):
        before = doc({"parameters": [parameter("X-Ref", where="header", required=True)]})
        after = doc({"parameters": [parameter("x-ref", where="header", required=True),
                                    parameter("x-ref", where="query", required=True)]})
        self.assertEqual(codes(before, after), ["required-parameter-added"])

    def test_headers_ignored_by_openapi_do_not_flag(self):
        for name in ("ACCEPT", "Content-Type", "authorization"):
            after = doc({"parameters": [parameter(name, required=True, where="header")]})
            self.assertEqual(codes(doc(), after), [])

    def test_body_requirement_outside_supported_methods_needs_review(self):
        self.assertEqual(codes(doc(), doc({"requestBody": {"required": True}})),
                         ["request-body-method"])

    def test_query_case_is_not_folded(self):
        before = doc({"parameters": [parameter("Q", required=True)]})
        after = doc({"parameters": [parameter("q", required=True)]})
        self.assertEqual(codes(before, after), ["required-parameter-added"])

    def test_multiple_local_refs_resolve_without_network(self):
        new = doc({"parameters": [{"$ref": "#/components/parameters/A%7E1B"}],
                   "requestBody": {"$ref": "#/components/requestBodies/Body"}}, method="post")
        new["components"] = {
            "parameters": {"A/B": {"$ref": "#/components/parameters/Real"},
                           "Real": parameter("a", required=True)},
            "requestBodies": {"Body": {"required": True}},
        }
        self.assertEqual(codes(doc(method="post"), new), ["required-parameter-added", "request-body-now-required"])

    def test_unknown_parameters_do_not_hide_a_proven_body_break(self):
        old = doc({"parameters": [{"$ref": "https://example.invalid/scope.json"}]}, method="post")
        new = doc({"parameters": [parameter("a", required=True)], "requestBody": {"required": True}}, method="post")
        result = delta.compare(old, new)
        self.assertEqual([(i.level, i.code) for i in result],
                         [("REVIEW", "parameters"), ("BREAK", "request-body-now-required")])
        self.assertNotIn("example.invalid", result[0].detail)

    def test_unknown_path_item_never_implies_removed_operations(self):
        new = doc()
        new["paths"]["/sample"] = {"$ref": "#/components/pathItems/P"}
        self.assertEqual(codes(doc(), new), ["path-item"])

    def test_cycles_and_incorrect_component_kind_need_review(self):
        for ref in ("#/components/parameters/A", "#/components/requestBodies/A"):
            new = doc({"parameters": [{"$ref": ref}]})
            new["components"] = {"parameters": {"A": {"$ref": "#/components/parameters/A"}}}
            self.assertEqual(codes(doc(), new), ["parameters"])

    def test_malformed_declaration_needs_review(self):
        bad = doc({"parameters": [parameter("x"), parameter("x")], "requestBody": None}, method="post")
        self.assertEqual(codes(doc(method="post"), bad), ["parameters", "request-body"])

    def test_empty_body_or_optional_body_is_not_a_break(self):
        self.assertEqual(codes(doc(method="post"), doc({"requestBody": {"required": False}}, method="post")), [])

    def test_input_objects_not_modified_and_results_ordered(self):
        before, after = doc(), doc({"parameters": [parameter("z", required=True),
                                                    parameter("a", required=True)]})
        prior = copy.deepcopy(after)
        findings = delta.compare(before, after)
        self.assertEqual(after, prior)
        self.assertEqual([x.detail for x in findings],
                         ['query parameter "a"', 'query parameter "z"'])


class CLITest(unittest.TestCase):
    def invoke(self, before, after, *flags):
        return subprocess.run(
            [sys.executable, str(ROOT / "openapi_delta.py"), str(before), str(after), *flags],
            capture_output=True, text=True, timeout=10,
        )

    def test_demo_has_three_concrete_breaks(self):
        cmd = self.invoke(ROOT / "before.json", ROOT / "after.json", "--json")
        self.assertEqual(cmd.returncode, 1, cmd.stderr)
        result = json.loads(cmd.stdout)
        self.assertEqual(result["status"], "breaking")
        self.assertEqual({x["code"] for x in result["findings"]},
                         {"operation-removed", "parameter-now-required", "request-body-now-required"})

    def test_clear_exit_and_plain_version(self):
        cmd = self.invoke(ROOT / "before.json", ROOT / "before.json")
        self.assertEqual(cmd.returncode, 0)
        self.assertIn("0 breaking change(s), 0 uncomparable declaration(s)", cmd.stdout)

    def test_review_and_input_error_have_distinct_statuses(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "candidate.json"
            value = doc({"parameters": [{"$ref": "param.json"}]}, path="/items")
            p.write_text(json.dumps(value), encoding="utf-8")
            cmd = self.invoke(p, p, "--json")
            self.assertEqual(cmd.returncode, 3)
            self.assertEqual(json.loads(cmd.stdout)["status"], "review")
            for invalid in (
                '{"openapi":"3.1.1","paths":{"/sample":{},"/sample":{}}}',
                '{"openapi":"3.1.1","paths":[]}',
                '{"openapi":"3.1.1","paths":{},"x":NaN}',
                '{"swagger":"2.0","paths":{}}',
                '{"openapi":"3.0.4"}',
            ):
                p.write_text(invalid, encoding="utf-8")
                cmd = self.invoke(ROOT / "before.json", p, "--json")
                self.assertEqual(cmd.returncode, 2, invalid)
                self.assertEqual(cmd.stdout, "")
                self.assertIn("openapi-delta", cmd.stderr)


if __name__ == "__main__":
    unittest.main()
