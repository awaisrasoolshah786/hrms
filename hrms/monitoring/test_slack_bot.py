"""Slack AI Bot: each employee gets only their own data. Slack and Claude are faked, and nothing is
kept in the database (every test is rolled back, commits are switched off)."""

import datetime as dt
import hashlib
import hmac
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import frappe

from hrms.monitoring import slack_bot
from hrms.monitoring.utils import to_db, utcnow

TEAM = "T_OURS"
SECRET = "test-signing-secret"


def block(**values):
	return SimpleNamespace(**values)


class TestSlackBot(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.config = frappe.get_doc("Monitoring Settings")
		self.config.update(
			{"enabled": 1, "slack_bot_enabled": 1, "slack_bot_task_messages": 1}
		)
		self.use_keys(("claude-opus-5-6", "test-claude-key-0001"))
		self.sent, self.queued, self.members, self.members_by_email = [], [], {}, {}
		keys = {"slack_signing_secret": SECRET, "slack_bot_token": "xoxb-test"}
		for target, value in (
			("frappe.db.commit", lambda *a, **k: None),
			("frappe.enqueue", lambda method, **k: self.queued.append((method, k))),
			("hrms.monitoring.slack_bot.settings", lambda: self.config),
			("hrms.monitoring.slack_bot._secret", lambda doc, field: keys.get(field) or self.password(doc, field)),
			("hrms.monitoring.slack_bot.slack_call", self.fake_slack),
			("hrms.monitoring.slack_bot.time.sleep", lambda seconds: None),
		):
			patcher = patch(target, value)
			patcher.start()
			self.addCleanup(patcher.stop)
		self.addCleanup(frappe.clear_document_cache, "Monitoring Settings", "Monitoring Settings")
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.db.rollback)
		self.ali = self.make_employee("ali", "U_ALI", hours=5)
		self.sara = self.make_employee("sara", "U_SARA", hours=7)
		for slack_user, employee in (("U_ALI", self.ali), ("U_SARA", self.sara)):
			frappe.cache.delete_value(slack_bot._history_key(employee.name, slack_user))
			frappe.cache.delete(frappe.cache.make_key(f"rl:hrms.slack_bot:{employee.name}"))

	def password(self, doc, field):
		return doc.get_password(field, raise_exception=False) or ""

	def use_keys(self, *keys):
		"""The AI Keys table: (model, key) or (model, key, enabled) per row."""
		self.config.set("ai_keys", [])
		for model, key, *enabled in keys:
			enabled = enabled[0] if enabled else 1
			self.config.append("ai_keys", {"ai_model": model, "api_key": key, "enabled": enabled})
			frappe.cache.delete_value(slack_bot._key_cache(key, model))
			self.addCleanup(frappe.cache.delete_value, slack_bot._key_cache(key, model))

	def statuses(self):
		return [slack_bot.key_status(row) for row in self.config.ai_keys]

	def make_employee(self, name, slack_user, hours):
		email, code = f"{name}@slack-bot.test", f"TEST-BOT-{name.upper()}"
		frappe.get_doc(
			{
				"doctype": "User",
				"name": email,
				"email": email,
				"first_name": name.title(),
				"full_name": name.title(),
				"enabled": 1,
				"user_type": "System User",
			}
		).db_insert()
		frappe.get_doc(
			{
				"doctype": "Has Role",
				"name": f"role-{name}",
				"parent": email,
				"parenttype": "User",
				"parentfield": "roles",
				"role": "Employee",
			}
		).db_insert()
		frappe.get_doc(
			{
				"doctype": "Employee",
				"name": code,
				"employee": code,
				"employee_name": name.title(),
				"first_name": name.title(),
				"status": "Active",
				"user_id": email,
				"company": frappe.db.get_value("Company", {}),
				"date_of_joining": "2020-01-01",
			}
		).db_insert()
		# yesterday noon, `hours` of active work in a session of its own
		start = (utcnow() - dt.timedelta(days=1)).replace(hour=8, minute=0, second=0, microsecond=0)
		device, session = f"device-{name}", f"session-{name}"
		self.work_day = start.date()
		common = {"employee": code, "employee_name": name.title()}
		frappe.get_doc(
			{"doctype": "Monitoring Device", "name": device, "device_uid": device, "machine_name": name, **common}
		).db_insert()
		frappe.get_doc(
			{
				"doctype": "Monitoring Work Session",
				"name": session,
				"session_uid": session,
				"device": device,
				"started_at": to_db(start),
				"ended_at": to_db(start + dt.timedelta(hours=hours)),
				**common,
			}
		).db_insert()
		frappe.get_doc(
			{
				"doctype": "Monitoring Activity",
				"name": f"activity-{name}",
				"event_uid": f"activity-{name}",
				"work_session": session,
				"captured_at": to_db(start),
				"state": "active",
				**common,
			}
		).db_insert()
		self.members[slack_user] = {"id": slack_user, "team_id": TEAM, "profile": {"email": email}}
		self.members_by_email[email] = self.members[slack_user]
		return slack_bot._employee_by_user(email)

	def fake_slack(self, method, token=None, **params):
		if method == "auth.test":
			return {"ok": True, "team_id": TEAM, "team": "Ours"}
		if method == "users.info":
			return {"ok": True, "user": self.members[params["user"]]}
		if method == "users.lookupByEmail":
			if params["email"] not in self.members_by_email:
				raise slack_bot.SlackError("users_not_found")
			return {"ok": True, "user": self.members_by_email[params["email"]]}
		self.sent.append((method, params))
		return {"ok": True, "channel": params["channel"], "ts": "1.1"}

	def tool(self, employee, name, **values):
		tool = next(t for t in slack_bot._tools(employee) if t.name == name)
		return json.loads(tool.call(values))

	def add_todo(self, employee, description, **values):
		todo = frappe.get_doc(
			{
				"doctype": "ToDo",
				"allocated_to": employee.user_id,
				"assigned_by": "Administrator",
				"description": description,
				"priority": "High",
				"status": "Open",
				**values,
			}
		)
		return todo.insert(ignore_permissions=True)

	# --- only their own data ---

	def test_work_time_is_the_employees_own(self):
		day = str(self.work_day)
		week = [str(self.work_day - dt.timedelta(days=2)), str(self.work_day + dt.timedelta(days=1))]
		for employee, worked in ((self.ali, "5h 0m"), (self.sara, "7h 0m")):
			data = self.tool(employee, "get_work_time", start_date=week[0], end_date=week[1])
			self.assertEqual(data["worked"], worked, day)

	def test_tools_cannot_be_pointed_at_someone_else(self):
		for tool in slack_bot._tools(self.ali):
			allowed = {"start_date", "end_date", "month", "include_closed"}
			self.assertLessEqual(set(tool.input_schema.get("properties", {})), allowed)
		result = slack_bot._run_tool(
			{t.name: t for t in slack_bot._tools(self.ali)},
			block(id="1", name="get_profile", input={"employee": self.sara.name}),
		)
		self.assertNotIn(self.sara.name, result["content"])

	def test_tasks_attendance_leave_and_profile(self):
		self.add_todo(self.ali, "<b>Ali's</b> task")
		self.add_todo(self.sara, "Sara's task")
		self.assertEqual([t["task"] for t in self.tool(self.ali, "get_tasks")], ["Ali's task"])
		self.assertEqual(self.tool(self.ali, "get_profile")["name"], self.ali.name)
		frappe.set_user(self.ali.user_id)  # as in answer_message
		self.assertEqual(self.tool(self.ali, "get_leave")["applications"], [])
		days = {"start_date": str(self.work_day), "end_date": str(self.work_day)}
		self.assertEqual(self.tool(self.ali, "get_attendance", **days), [])

	def test_deleted_days_are_not_reported_as_no_work(self):
		old, recent = str(self.work_day - dt.timedelta(days=800)), str(self.work_day)
		data = self.tool(self.ali, "get_work_time", start_date=old, end_date=old)
		self.assertIn("no longer kept", data["note"])
		data = self.tool(self.ali, "get_work_time", start_date=recent, end_date=recent)
		self.assertNotIn("note", data)

	def test_wrong_dates_go_back_to_claude_as_errors(self):
		tools = {t.name: t for t in slack_bot._tools(self.ali)}
		for days in (("yesterday", "today"), ("2026-02-02", "2026-02-01"), ("2020-01-01", "2026-01-01")):
			call = block(id="1", name="get_work_time", input={"start_date": days[0], "end_date": days[1]})
			self.assertTrue(slack_bot._run_tool(tools, call)["is_error"])

	# --- who is asking ---

	def test_only_own_confirmed_workspace_members_are_matched(self):
		self.assertEqual(slack_bot.employee_of_slack_user("U_ALI").name, self.ali.name)
		for change in (
			{"team_id": "T_OTHER"},
			{"is_stranger": True},
			{"deleted": True},
			{"is_bot": True},
			{"is_email_confirmed": False},
			{"profile": {"email": "nobody@slack-bot.test"}},
			{"profile": {}},
		):
			self.members["U_X"] = {**self.members["U_ALI"], **change}
			self.assertIsNone(slack_bot.employee_of_slack_user("U_X"), change)

	def test_employee_who_left_is_not_matched(self):
		frappe.db.set_value("Employee", self.ali.name, "status", "Left")
		self.assertIsNone(slack_bot.employee_of_slack_user("U_ALI"))

	# --- answering ---

	def answer(self, responses, text="How much did I work?", slack_user="U_ALI"):
		self.requests = []
		replies = iter(responses)

		def create(**kwargs):
			self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
			return next(replies)

		client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
		with patch("anthropic.Anthropic", lambda **kwargs: client):
			slack_bot.answer_message(slack_user, "D1", text)
		return self.sent[-1][1]["text"]

	def text_reply(self, text):
		return block(stop_reason="end_turn", content=[block(type="text", text=text)])

	def test_answer_runs_tools_and_remembers_the_chat(self):
		days = {
			"start_date": str(self.work_day - dt.timedelta(days=2)),
			"end_date": str(self.work_day + dt.timedelta(days=1)),
		}
		call = block(type="tool_use", id="t1", name="get_work_time", input=days)
		reply = self.answer([block(stop_reason="tool_use", content=[call]), self.text_reply("You worked *5h* <!channel>")])
		self.assertEqual(reply, "You worked *5h* &lt;!channel&gt;")
		result = self.requests[1]["messages"][-1]["content"][0]
		self.assertIn("5h 0m", result["content"])
		self.assertIn("language and script of the employee's latest message", self.requests[0]["system"])
		self.assertNotIn("7h 0m", result["content"])
		self.assertEqual(frappe.session.user, "Administrator")

		self.answer([self.text_reply("Yes.")], text="Sure?")
		self.assertEqual([m["role"] for m in self.requests[0]["messages"]], ["user", "assistant", "user"])
		first, _reply, last = (m["content"] for m in self.requests[0]["messages"])
		self.assertEqual(first, "How much did I work?")  # kept as it was asked
		self.assertEqual(last, "Sure?" + slack_bot.LANGUAGE_NOTE)
		self.answer([self.text_reply("Hi Sara.")], slack_user="U_SARA")
		self.assertEqual(len(self.requests[0]["messages"]), 1)  # nothing of Ali's chat

	def gemini(self, replies, text="How much did I work?", keys=(("gemini-3.8-flash", "test-gemini-key-000A"),)):
		"""Like answer(), with Gemini: `replies` are (HTTP status, body) of generateContent. `keys`
		None keeps the AI Keys table, and what is known about the keys, as it is."""
		if keys:
			self.use_keys(*keys)
		self.requests = []
		replies = iter(replies)

		def request(method, url, json=None, headers=None, timeout=None):
			self.requests.append(frappe.parse_json(frappe.as_json({"url": url, "body": json, "key": headers["x-goog-api-key"]})))
			status, body = next(replies)
			return SimpleNamespace(status_code=status, ok=status < 400, json=lambda: body)

		with patch("hrms.monitoring.slack_bot.requests.request", request):
			slack_bot.answer_message("U_ALI", "D1", text)
		return self.sent[-1][1]["text"]

	def gemini_text(self, text, finish="STOP"):
		return 200, {"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": finish}]}

	def test_gemini_answers_with_the_employees_own_data(self):
		days = {
			"start_date": str(self.work_day - dt.timedelta(days=2)),
			"end_date": str(self.work_day + dt.timedelta(days=1)),
		}
		turn = {
			"role": "model",
			"parts": [
				{"functionCall": {"id": "a", "name": "get_work_time", "args": days}, "thoughtSignature": "sig"},
				{"functionCall": {"id": "b", "name": "get_work_time", "args": {"start_date": "x", "end_date": "y"}}},
			],
		}
		call = (200, {"candidates": [{"content": turn, "finishReason": "STOP"}]})
		overloaded = (503, {"error": {"message": "overloaded"}})
		self.assertEqual(self.gemini([overloaded, call, self.gemini_text("You worked 5h.")]), "You worked 5h.")
		contents = self.requests[-1]["body"]["contents"]
		self.assertEqual(contents[1], turn)  # unchanged, with its signature
		good, bad = (part["functionResponse"] for part in contents[2]["parts"])
		self.assertEqual((good["id"], bad["id"]), ("a", "b"))
		self.assertIn("5h 0m", good["response"]["output"])
		self.assertNotIn("7h 0m", good["response"]["output"])
		self.assertIn("YYYY-MM-DD", bad["response"]["error"])

		self.gemini([self.gemini_text("Yes.")], text="Sure?")
		self.assertEqual([c["role"] for c in self.requests[0]["body"]["contents"]], ["user", "model", "user"])

	def test_gemini_limits_and_blocks(self):
		with patch.object(slack_bot, "_log"):
			self.assertIn("limit is reached", self.gemini([(429, {"error": {"message": "quota"}})]))
		self.assertIn("cannot help", self.gemini([(200, {"promptFeedback": {"blockReason": "SAFETY"}})]))
		self.assertIn("cannot help", self.gemini([self.gemini_text("", "SAFETY")]))
		self.assertIn("could not finish", self.gemini([self.gemini_text("Half an", "MAX_TOKENS")]))
		with patch.object(slack_bot, "_log"):  # last: a failure rolls back, the test employees too
			self.assertIn("could not answer", self.gemini([(400, {"error": {"message": "bad"}})]))

	def limit(self, quota, delay="17.5s"):
		details = [
			{"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": quota}]},
			{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay},
		]
		return 429, {"error": {"message": "quota", "details": details}}

	TWO_KEYS = (("gemini-3.8-flash", "test-gemini-key-000A"), ("gemini-3.8-flash", "test-gemini-key-000B"))

	def test_next_key_answers_when_the_daily_limit_is_reached(self):
		daily = self.limit("GenerateRequestsPerDayPerProjectPerModel-FreeTier")
		with patch.object(slack_bot, "_log"):
			self.assertEqual(self.gemini([daily, self.gemini_text("5h.")], keys=self.TWO_KEYS), "5h.")
		self.assertEqual([r["key"][-1] for r in self.requests], ["A", "B"])
		self.assertEqual(self.statuses(), ["Inactive: Daily limit reached", "Active"])
		# the next question does not try the first key again
		self.assertEqual(self.gemini([self.gemini_text("Yes.")], keys=None), "Yes.")
		self.assertEqual([r["key"][-1] for r in self.requests], ["B"])

	def test_all_keys_at_their_limit(self):
		minute = self.limit("GenerateRequestsPerMinutePerProjectPerModel-FreeTier")
		with patch.object(slack_bot, "_log"):
			self.assertIn("limit is reached", self.gemini([minute, minute], keys=self.TWO_KEYS))
		self.assertEqual(self.statuses(), ["Inactive: Minute limit reached"] * 2)
		self.assertIn("limit is reached", self.gemini([], keys=None))
		# the first key comes back by itself when its limit is over
		frappe.cache.delete_value(slack_bot._key_cache("test-gemini-key-000A", "gemini-3.8-flash"))
		self.assertEqual(self.gemini([self.gemini_text("Back.")], keys=None), "Back.")

	def test_how_long_a_limit_lasts(self):
		def seconds(reply):
			error = slack_bot.GeminiError(reply[0], "", reply[1]["error"]["details"]).unavailable()
			return error.seconds

		self.assertEqual(seconds(self.limit("PerMinute", "45.2s")), 45)
		self.assertEqual(seconds(self.limit("PerMinute", "3s")), 30)
		self.assertTrue(0 < seconds(self.limit("RequestsPerDay")) <= 25 * 3600)

	def test_refused_or_failing_key_is_skipped(self):
		refused = (400, {"error": {"message": "no", "details": [{"reason": "API_KEY_INVALID"}]}})
		down = (503, {"error": {"message": "overloaded"}})
		with patch.object(slack_bot, "_log"):
			self.assertEqual(self.gemini([refused, self.gemini_text("Ok.")], keys=self.TWO_KEYS), "Ok.")
			self.assertEqual(self.statuses(), ["Inactive: Key not accepted", "Active"])
			self.assertEqual(self.gemini([down] * 3 + [self.gemini_text("Up.")], keys=self.TWO_KEYS), "Up.")
			self.assertEqual(self.statuses(), ["Active", "Active"])  # a short outage is not the key's fault

	def test_gemini_to_claude_and_switched_off_keys(self):
		self.use_keys(("gemini-3.8-flash", "test-gemini-key-000A", 0), ("claude-opus-5-6", "test-claude-key-0001"))
		self.assertEqual(self.answer([self.text_reply("From Claude.")]), "From Claude.")
		self.assertEqual(self.statuses(), ["Inactive: Turned off", "Active"])

	def test_saved_keys_stay_hidden_and_bad_ones_are_not_saved(self):
		self.use_keys(*self.TWO_KEYS)
		self.config.flags.admin_confirmed = True
		opened = self.config.modified
		with patch.object(slack_bot, "check_slack", lambda config: ("Ours", None)):
			with patch.object(slack_bot, "key_problem", lambda row: "Bad key." if row.idx == 2 else None):
				with self.assertRaisesRegex(frappe.ValidationError, "row 2: Bad key. Nothing was saved"):
					self.config.save()
			self.config.modified = opened  # as in the browser, whose form is not touched by a failed save
			with patch.object(slack_bot, "key_problem", lambda row: None):
				self.config.save()
		saved = frappe.get_doc("Monitoring Settings")
		sent = frappe.as_json(saved.as_dict())  # what the browser gets
		self.assertNotIn("test-gemini-key", sent)
		self.assertEqual([row.key_hint for row in saved.ai_keys], ["000A", "000B"])
		self.assertEqual(saved.as_dict().ai_keys[0].status, "Active")
		self.assertEqual(saved.ai_keys[1].get_password("api_key"), "test-gemini-key-000B")
		saved.flags.admin_confirmed = True
		with patch.object(slack_bot, "key_problem", side_effect=AssertionError("not changed: not asked")):
			saved.save()  # also when the browser sends the stars and the status back
		self.assertEqual(saved.ai_keys[1].get_password("api_key"), "test-gemini-key-000B")

	def test_today_is_the_work_day(self):
		# 03:00 in the site's timezone, with a work day from noon to noon: still yesterday's work day
		night = dt.datetime(2026, 12, 27, 3, tzinfo=slack_bot.system_zone())
		self.config.day_start_hour = 12
		with (
			patch("hrms.monitoring.utils.settings", lambda: self.config),
			patch.object(slack_bot, "utcnow", lambda: night.astimezone(dt.timezone.utc)),
			patch.object(slack_bot, "getdate", lambda: night.date()),
		):
			self.assertEqual(slack_bot.current_work_day(), dt.date(2026, 12, 26))
			self.answer([self.text_reply("Ok.")])
		self.assertIn("Saturday, 2026-12-26", self.requests[0]["system"])
		self.assertIn('"16 December" is 2026-12-16', self.requests[0]["system"])

	def test_unknown_person_gets_no_data(self):
		self.members["U_X"] = {**self.members["U_ALI"], "team_id": "T_OTHER"}
		self.assertIn("not linked", self.answer([], slack_user="U_X"))
		self.assertEqual(self.requests, [])

	def test_question_limit(self):
		with patch.object(slack_bot, "MAX_QUESTIONS_PER_HOUR", 1):
			self.answer([self.text_reply("One.")])
			self.assertIn("a lot of questions", self.answer([]))

	def test_refusal_and_failure_still_answer(self):
		self.assertIn("cannot help", self.answer([block(stop_reason="refusal", content=[])]))
		with patch.object(slack_bot, "ask_ai", side_effect=RuntimeError), patch.object(slack_bot, "_log"):
			self.assertIn("could not answer", self.answer([]))

	def test_long_answers_are_split(self):
		text = "\n".join(["x" * 99] * 100)
		parts = slack_bot._split(text)
		self.assertTrue(all(len(p) <= slack_bot.SLACK_TEXT_LIMIT for p in parts))
		self.assertEqual("\n".join(parts), text)

	# --- requests from Slack ---

	def post_event(self, payload, secret=SECRET, age=0):
		body, stamp = json.dumps(payload).encode(), str(int(time.time()) - age)
		digest = hmac.new(secret.encode(), f"v0:{stamp}:".encode() + body, hashlib.sha256).hexdigest()
		headers = {"X-Slack-Request-Timestamp": stamp, "X-Slack-Signature": f"v0={digest}"}
		frappe.local.response = frappe._dict()
		with (
			patch.object(frappe.local, "request", SimpleNamespace(get_data=lambda: body), create=True),
			patch("frappe.get_request_header", lambda key, default=None: headers.get(key, default)),
		):
			slack_bot.events()
		return frappe.local.response

	def message(self, **values):
		event = {"type": "message", "channel_type": "im", "user": "U_ALI", "channel": "D1", "text": "hi", **values}
		return {"type": "event_callback", "event_id": frappe.generate_hash(length=12), "event": event}

	def test_only_signed_recent_requests(self):
		challenge = {"type": "url_verification", "challenge": "abc"}
		self.assertEqual(self.post_event(challenge).get("challenge"), "abc")
		for wrong in ({"secret": "other"}, {"age": 3600}):
			with self.assertRaises(frappe.PermissionError):
				self.post_event(challenge, **wrong)
		self.assertFalse(slack_bot.signature_ok("", str(int(time.time())), b"", ""))

	def test_each_private_message_is_queued_once(self):
		payload = self.message()
		self.post_event(payload)
		self.post_event(payload)  # Slack sends it again
		self.assertEqual(len(self.queued), 1)
		for ignored in ({"channel_type": "channel"}, {"bot_id": "B1"}, {"subtype": "message_changed"}, {"text": " "}):
			self.post_event(self.message(**ignored))
		self.config.slack_bot_enabled = 0
		self.post_event(self.message())
		self.assertEqual(len(self.queued), 1)

	# --- tasks and reports ---

	def task_jobs(self):
		return [k["todo"] for method, k in self.queued if method is slack_bot.send_task_message]

	def test_assigned_task_is_messaged_to_that_employee_only(self):
		todo = self.add_todo(self.ali, "Fix <the> page", date="2026-12-31")
		self.assertEqual(self.task_jobs(), [todo.name])
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = "de"  # whoever assigned it may use HRMS in another language
		slack_bot.send_task_message(todo.name)
		self.assertIn("Priority: High", self.sent[0][1]["text"])
		self.assertEqual([p["channel"] for _m, p in self.sent], ["U_ALI"])
		self.assertIn("2026-12-31", self.sent[0][1]["text"])

		todo.priority = "Low"
		todo.save(ignore_permissions=True)  # an edit is not a new assignment
		self.add_todo(self.ali, "my own note", assigned_by=self.ali.user_id)
		self.config.slack_bot_task_messages = 0
		self.add_todo(self.ali, "messages are off")
		self.assertEqual(self.task_jobs(), [todo.name])

	def test_a_bot_problem_never_stops_an_assignment(self):
		with patch.object(slack_bot, "bot_enabled", side_effect=RuntimeError), patch.object(slack_bot, "_log"):
			self.assertTrue(self.add_todo(self.ali, "still saved").name)

	def test_private_reports_hold_one_employee_each(self):
		with patch.object(slack_bot, "_log") as log:
			for name in ("U_ALI", "U_SARA"):
				self.assertIn(name, self.members)
			slack_bot.send_private_reports("month", str(self.work_day))
			log.assert_not_called()
		sent = {p["channel"]: p["blocks"] for _m, p in self.sent}
		self.assertIn("Ali", sent["U_ALI"])
		self.assertNotIn("Sara", sent["U_ALI"])
		self.assertIn("Sara", sent["U_SARA"])
		self.assertNotIn("TEST-BOT-ALI", sent["U_SARA"])

	def test_turning_a_report_on_does_not_send_the_past(self):
		first, second = dt.date(2099, 1, 5), dt.date(2099, 1, 6)
		frappe.db.set_single_value("Monitoring Settings", "slack_bot_daily_last_date", None)
		self.assertFalse(slack_bot._claim("day", first))
		self.assertTrue(slack_bot._claim("day", second))
