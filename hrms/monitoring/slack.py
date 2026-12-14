"""Day, week and month work reports posted to Slack through an Incoming Webhook.

Automatic reports (Monitoring Settings > Slack Reports) are checked by the scheduler every few
minutes: once the daily time has passed, yesterday's work day is posted; on Monday the week before
and on the 1st the month before. Each is claimed in one conditional UPDATE first, so two scheduler
workers never post the same report.
"""

import datetime as dt
import re
import time

import requests

import frappe
from frappe import _
from frappe.utils import get_datetime, get_time, getdate

from hrms.monitoring import report
from hrms.monitoring.utils import day_offset_minutes, settings, system_zone, utcnow

_WEBHOOK = re.compile(r"^https://hooks\.slack\.com/services/[A-Za-z0-9_\-]+/[A-Za-z0-9_\-]+/[A-Za-z0-9_\-]+$")
POST_PAUSE_SECONDS = 1.1  # Slack webhooks accept about one message per second.
WORK_DAYS = range(5)  # Monday to Friday
_TITLES = {"day": "Daily", "week": "Weekly", "month": "Monthly"}
_LAST = {"day": "slack_daily_last_date", "week": "slack_weekly_last_start", "month": "slack_monthly_last_start"}
_ENABLED = {"day": "slack_daily_enabled", "week": "slack_weekly_enabled", "month": "slack_monthly_enabled"}


def escape(text: str) -> str:
	return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _webhook() -> str:
	url = settings().get_password("slack_webhook_url", raise_exception=False) or ""
	if not _WEBHOOK.match(url):
		frappe.throw(_("Enter a Slack Incoming Webhook URL in Monitoring Settings > Slack Reports."))
	return url


# Slack's answers for a webhook that no longer works (deleted, app removed, channel gone).
_DEAD_WEBHOOK = {
	"invalid_token",
	"no_service",
	"no_service_id",
	"no_team",
	"team_disabled",
	"no_active_hooks",
	"channel_not_found",
	"channel_is_archived",
	"action_prohibited",
}


def check_webhook(url: str | None = None) -> dict:
	"""Whether the Slack webhook works (the saved one when `url` is None):
	{"state": "ok" | "error" | "not_set", "message": ...}. Nothing is posted to the channel:
	an empty message is sent, which a working webhook refuses with "no_text" (HTTP 400) while a
	removed one answers "invalid_token" / "no_service" (403, 404, 410)."""
	if url is None:
		url = settings().get_password("slack_webhook_url", raise_exception=False) or ""
	url = url.strip()
	if not url:
		return {"state": "not_set", "message": _("Not set up. No reports are sent to Slack.")}
	if not _WEBHOOK.match(url):
		return {
			"state": "error",
			"message": _("This is not a Slack Incoming Webhook URL (https://hooks.slack.com/services/...)."),
		}
	try:
		response = requests.post(url, json={}, timeout=10)
	except requests.RequestException:
		return {"state": "error", "message": _("Cannot reach Slack. Check the server's internet connection.")}
	answer = (response.text or "").strip()
	if response.status_code in (403, 404, 410) or answer in _DEAD_WEBHOOK:
		return {
			"state": "error",
			"message": _("Slack does not accept this webhook (removed, or its app uninstalled). Make a new one."),
		}
	if response.status_code == 400:
		channel = (settings().slack_channel_name or "").strip()
		return {
			"state": "ok",
			"message": _("Connected. Reports go to {0}.").format(channel) if channel else _("Connected."),
		}
	return {"state": "error", "message": _("Slack answered with an error (HTTP {0}).").format(response.status_code)}


def post_message(url: str, text: str, blocks: list[dict]):
	try:
		response = requests.post(url, json={"text": escape(text), "blocks": blocks}, timeout=10)
	except requests.RequestException:
		frappe.throw(_("Cannot reach Slack. Check the server's internet connection."))
	if response.status_code in (403, 404, 410):
		frappe.throw(_("Slack rejected the webhook. It may have been removed; make a new one."))
	if response.status_code != 200:
		frappe.throw(_("Slack rejected the message ({0}).").format(response.status_code))


# --- message text --------------------------------------------------------------------------


def duration(seconds) -> str:
	hours, minutes = divmod(int(seconds) // 60, 60)
	return f"{hours}h {minutes}m" if hours else f"{minutes}m"


def period_label(period: str, day: dt.date) -> str:
	start, end = report.period_days(period, day)
	if period == "day":
		return f"{start:%a}, {start:%b} {start.day}, {start.year}"
	if period == "month":
		return f"{start:%B} {start.year}"
	return f"{start:%b} {start.day} – {end:%b} {end.day}, {end.year}"


def _percent(part, total) -> str:
	return f"{round(part / total * 100)}%" if total else "0%"


def _at(value: dt.datetime | None, day: dt.date) -> str:
	if value is None:
		return "—"
	local = value.astimezone(system_zone())
	text = f"{local.hour % 12 or 12}:{local.minute:02d} {'AM' if local.hour < 12 else 'PM'}"
	return text if local.date() == day else f"{text} ({local:%b} {local.day})"


def _worked(r) -> int:
	return r["active_seconds"] + r["idle_seconds"]


def _has_work(r) -> bool:
	return r["first_activity_at"] is not None and _worked(r) + r["break_seconds"] > 0


def _mrkdwn(text: str) -> dict:
	return {"type": "mrkdwn", "text": text}


def _header(text: str) -> dict:
	return {"type": "header", "text": {"type": "plain_text", "text": text[:150]}}


def _extra_days(r) -> list:
	return [d for d in r["days"] if d["date"].weekday() not in WORK_DAYS and d["active_seconds"] + d["idle_seconds"] > 0]


def _extra(r) -> str:
	days = _extra_days(r)
	if not days:
		return "None"
	seconds = sum(d["active_seconds"] + d["idle_seconds"] for d in days)
	labels = ", ".join(d["date"].strftime("%a %b ") + str(d["date"].day) for d in days)
	return f"{duration(seconds)} ({labels})"


def _fields(r, day: dt.date, still_working: bool) -> list:
	worked = _worked(r)
	ended = "still working" if still_working else _at(r["last_activity_at"], day)
	return [
		_mrkdwn(text)
		for text in (
			f"*Working time*\n{duration(worked)}",
			f"*Break time*\n{duration(r['break_seconds'])}",
			f"*Active*\n{duration(r['active_seconds'])} ({_percent(r['active_seconds'], worked)})",
			f"*Inactive*\n{duration(r['idle_seconds'])} ({_percent(r['idle_seconds'], worked)})",
			f"*Started*\n{_at(r['first_activity_at'], day)}",
			f"*Ended*\n{ended}",
		)
	]


def _period_fields(r) -> list:
	worked = _worked(r)
	days = sum(1 for d in r["days"] if d["active_seconds"] + d["idle_seconds"] + d["break_seconds"] > 0)
	return [
		_mrkdwn(text)
		for text in (
			f"*Working time*\n{duration(worked)}",
			f"*Break time*\n{duration(r['break_seconds'])}",
			f"*Active*\n{duration(r['active_seconds'])} ({_percent(r['active_seconds'], worked)})",
			f"*Inactive*\n{duration(r['idle_seconds'])} ({_percent(r['idle_seconds'], worked)})",
			f"*Days worked*\n{days}",
			f"*Average per day worked*\n{duration(worked // days) if days else '—'}",
			f"*Extra work (Sat/Sun)*\n{_extra(r)}",
		)
	]


def _messages(period: str, day: dt.date, employees: list, reports: dict, statuses: dict, skip_if_nobody: bool):
	title = f"{_TITLES[period]} work report · {period_label(period, day)}"
	worked = [e for e in employees if _has_work(reports[e.name])]
	if not worked:
		if skip_if_nobody:
			return []
		text = f"No work was recorded {'on' if period == 'day' else 'in'} {period_label(period, day)}."
		return [(text, [_header(title), {"type": "section", "text": _mrkdwn(text)}])]
	messages = []
	for e in worked:
		r = reports[e.name]
		still = statuses.get(e.name) in ("active", "idle", "break") and any(
			s["ended_at"] is None for s in r["sessions"]
		)
		blocks = [
			_header(title),
			{"type": "section", "text": _mrkdwn(f"*{escape(e.employee_name)}* ({escape(e.name)})")},
			{"type": "section", "fields": _fields(r, day, still) if period == "day" else _period_fields(r)},
		]
		on = "on" if period == "day" else "in"
		messages.append((f"{e.employee_name}: {duration(_worked(r))} worked {on} {period_label(period, day)}", blocks))
	extra = [e for e in worked if period != "day" and _extra_days(reports[e.name])]
	if extra:
		lines = "\n".join(f"• *{escape(e.employee_name)}* ({escape(e.name)}): {_extra(reports[e.name])}" for e in extra)
		messages.append(
			(
				f"Extra work (Saturday/Sunday) in {period_label(period, day)}: {len(extra)} employee(s)",
				[
					_header(f"Extra work · {period_label(period, day)}"),
					{"type": "section", "text": _mrkdwn(lines)},
				],
			)
		)
	return messages


def report_employees() -> list[str] | None:
	"""The employees Slack reports are for: None for every active employee (new ones included),
	else the ones chosen under Slack Reports > Selected Employees."""
	config = settings()
	if config.slack_employees_mode != "Selected Employees":
		return None
	return [row.employee for row in config.slack_employees if row.employee]


def post_reports(period: str, day: dt.date, employees: list[str] | None = None, skip_if_nobody=False) -> int:
	"""Posts the day / week / month containing `day`; returns how many messages were posted.
	With no `employees`, it is for the employees chosen in Monitoring Settings > Slack Reports."""
	url = _webhook()
	filters = {"status": "Active"}
	if not employees:
		employees = report_employees()
		if employees is not None and not employees:
			return 0
	if employees:
		filters["name"] = ["in", employees]
	rows = frappe.get_all("Employee", filters=filters, fields=["name", "employee_name"], order_by="name asc")
	names = [e.name for e in rows]
	now = utcnow()
	reports = report.build_many(names, period, day, day_offset_minutes(day), include_timeline=False, now=now)
	devices = report.latest_devices(names)
	statuses = {name: report.live_status(device, now) for name, device in devices.items()}
	messages = _messages(period, day, rows, reports, statuses, skip_if_nobody)
	for n, (text, blocks) in enumerate(messages):
		if n:
			time.sleep(POST_PAUSE_SECONDS)
		post_message(url, text, blocks)
	return len(messages)


# --- schedule ------------------------------------------------------------------------------


def _report_day_due(now_local: dt.datetime, send_at: dt.time) -> dt.date | None:
	"""Yesterday's work day once today's send time has passed, else None."""
	if now_local.time() < send_at:
		return None
	return now_local.date() - dt.timedelta(days=1)


def _period_start_due(period: str, now_local: dt.datetime, send_at: dt.time) -> dt.date:
	last_day = _report_day_due(now_local, send_at) or now_local.date() - dt.timedelta(days=2)
	start, end = report.period_days(period, last_day)
	return start if end == last_day else report.period_days(period, start - dt.timedelta(days=1))[0]


def _claim(period: str, due: dt.date) -> bool:
	"""Marks `due` posted under a row lock, so two scheduler workers never both post it."""
	field = _LAST[period]
	current = frappe.db.sql(
		"select value from `tabSingles` where doctype='Monitoring Settings' and field=%s for update", field
	)
	if current and current[0][0] and getdate(current[0][0]) >= due:
		frappe.db.rollback()
		return False
	frappe.db.set_single_value("Monitoring Settings", field, due)
	frappe.db.commit()
	return True


def _post_due(period: str, due: dt.date, skip_if_nobody: bool):
	try:
		posted = post_reports(period, due, skip_if_nobody=skip_if_nobody)
	except frappe.ValidationError:
		# Not retried, so a removed webhook cannot post every few minutes; HR can send it by hand.
		frappe.log_error(f"Automatic Slack {period} report for {due} was not posted", reference_doctype="Monitoring Settings")
		frappe.clear_messages()
		return
	if posted:
		frappe.logger("monitoring").info(f"Automatic Slack {period} report for {due} posted.")


def send_scheduled_reports():
	"""Scheduler (every few minutes): posts whichever automatic Slack report is due."""
	config = settings()
	if not config.enabled or not (
		config.slack_daily_enabled or config.slack_weekly_enabled or config.slack_monthly_enabled
	):
		return
	now_local = get_datetime(utcnow().astimezone(system_zone()).replace(tzinfo=None))
	send_at = get_time(config.slack_daily_time or "12:00:00")

	if config.slack_daily_enabled:
		day = _report_day_due(now_local, send_at)
		last = config.get(_LAST["day"])
		if day and (not last or getdate(last) < day) and _claim("day", day):
			# A weekend day nobody worked gets no message at all.
			_post_due("day", day, skip_if_nobody=day.weekday() not in WORK_DAYS)
	for period in ("week", "month"):
		if not config.get(_ENABLED[period]):
			continue
		start = _period_start_due(period, now_local, send_at)
		last = config.get(_LAST[period])
		if (not last or getdate(last) < start) and _claim(period, start):
			_post_due(period, start, skip_if_nobody=True)
