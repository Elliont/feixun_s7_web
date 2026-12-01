"""操作结果与重定向回归；离线时从源码提取函数体，不模拟 HTTP 中间件。"""

import ast
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from s7 import config, db
from support import DatabaseTestCase


class Response:
    def __init__(self, url, status_code=303):
        self.headers = {"location": url}
        self.status_code = status_code


def functions(filename, names, namespace):
    path = Path(db.__file__).parent / filename
    tree = ast.parse(path.read_text())
    definitions = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names:
            node.decorator_list = []
            definitions.append(node)
    assert {n.name for n in definitions} == set(names)
    module = ast.Module(body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0)]
                            + definitions, type_ignores=[])
    ast.fix_missing_locations(module)
    exec(compile(module, str(path), "exec"), namespace)


class FeedbackTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        self.mid = self.add_member()
        self.add_measurement(None, "2026-11-25T08:00:00")
        self.rid = db.one("SELECT id FROM measurements")["id"]
        self.ns = {"db": db, "config": config, "RedirectResponse": Response, "Form": lambda value: value}
        functions("pages.py", ["_safe_back", "_redirect_notice", "measure_assign", "measure_exclude", "measure_delete"], self.ns)

    def code(self, response):
        return parse_qs(urlsplit(response.headers["location"]).query)["notice"][0]

    def test_result_redirect_preserves_filters_repeated_columns_and_anchor(self):
        response = self.ns["_redirect_notice"]("/records?rc=weight&rc=bmi&page=2&notice=old#pending", "assigned")
        parts = urlsplit(response.headers["location"])
        self.assertEqual(parts.fragment, "pending")
        self.assertEqual(parse_qs(parts.query), {"rc": ["weight", "bmi"], "page": ["2"], "notice": ["assigned"]})

    def test_assignment_reports_actual_saved_state(self):
        response = self.ns["measure_assign"](self.rid, member_id=str(self.mid), back="/records")
        self.assertEqual(self.code(response), "assigned")
        self.assertEqual(db.one("SELECT member_id FROM measurements")["member_id"], self.mid)
        response = self.ns["measure_assign"](self.rid, member_id="", back="/records")
        self.assertEqual(self.code(response), "unassigned")
        self.assertIsNone(db.one("SELECT member_id FROM measurements")["member_id"])

    def test_missing_member_does_not_change_assignment(self):
        response = self.ns["measure_assign"](self.rid, member_id="9999", back="/records")
        self.assertEqual(self.code(response), "member-missing")
        self.assertIsNone(db.one("SELECT member_id FROM measurements")["member_id"])

    def test_missing_record_is_not_reported_as_success(self):
        response = self.ns["measure_assign"](9999, member_id=str(self.mid), back="/records")
        self.assertEqual(self.code(response), "record-missing")

    def test_ignore_and_include_report_distinct_actions(self):
        self.assertEqual(self.code(self.ns["measure_exclude"](self.rid, value=1, back="/records")), "ignored")
        self.assertEqual(db.one("SELECT excluded FROM measurements")["excluded"], 1)
        self.assertEqual(self.code(self.ns["measure_exclude"](self.rid, value=0, back="/records")), "included")
        self.assertEqual(db.one("SELECT excluded FROM measurements")["excluded"], 0)

    def test_delete_feedback_matches_recoverable_trash_and_safe_return(self):
        response = self.ns["measure_delete"](self.rid, back="https://example.invalid/")
        self.assertEqual(self.code(response), "trashed")
        self.assertEqual(urlsplit(response.headers["location"]).path, "/records")
        self.assertEqual(db.trash_count(), 1)
        self.assertIsNone(db.one("SELECT id FROM measurements"))
        self.assertEqual(self.code(self.ns["measure_delete"](self.rid, back="/records")), "record-missing")

    def test_notice_text_is_allowlisted(self):
        namespace = {"config": config, "__version__": "test", "_asset_ver": lambda: "test", "csrf_token": lambda request: "test"}
        functions("ui.py", ["ctx"], namespace)
        request = SimpleNamespace(query_params={"notice": "<script>untrusted</script>"}, state=SimpleNamespace(user="test"))
        self.assertEqual(namespace["ctx"](request)["notice"], "")
        request.query_params["notice"] = "trashed"
        self.assertIn("14 天", namespace["ctx"](request)["notice"])
