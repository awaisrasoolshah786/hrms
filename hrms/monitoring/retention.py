"""How long monitoring data is kept.

Every night (run_nightly):
1. Each finished month gets a Monitoring Monthly Summary per employee: worked / active / idle /
   break time, the time per day and the applications. A month's summary is made again every
   night while all of its detailed data is still there (late uploads from a laptop that was
   offline are counted), and is never changed after its first days start being deleted.
2. Detailed data older than "Keep Detailed Data For" (default 60 days) is deleted: activity,
   application usage, work sessions, events and screenshots. Screenshots in Google Drive go with
   their whole day folders. If Drive cannot be reached, those screenshot records stay and are
   tried again the next night, so nothing is left behind in Drive.
3. Monthly summaries older than "Keep Monthly Summaries For" (default 365 days) are deleted.

A month report whose detailed data is partly gone is shown from its summary (summary_report).
"""

import datetime as dt
import json
import re

import frappe
from frappe.utils import add_days, add_months, cint, get_first_day, get_last_day, getdate

from hrms.monitoring import report
from hrms.monitoring.errors import StorageUnavailable
from hrms.monitoring.storage import CACHE_PREFIX, GoogleDrive, drive_configured
from hrms.monitoring.utils import day_offset_minutes, from_db, settings, to_db, utcnow

DEFAULT_DETAIL_DAYS = 60
DEFAULT_SUMMARY_DAYS = 365
MIN_DETAIL_DAYS = 35  # a month must end, and be summarised, before its first day is deleted
MAX_SUMMARY_APPS = 50
DELETE_CHUNK = 1000
DAY_FOLDER = re.compile(r"\d{4}-\d{2}-\d{2}")


def detail_days() -> int:
	return max(MIN_DETAIL_DAYS, cint(settings().keep_detail_days) or DEFAULT_DETAIL_DAYS)


def summary_days() -> int:
	return max(31, cint(settings().keep_summary_days) or DEFAULT_SUMMARY_DAYS)


def detail_cutoff() -> dt.datetime:
	"""Detailed data before this (a midnight, stored-time like the database) is deleted."""
	return dt.datetime.combine(to_db(utcnow()).date() - dt.timedelta(days=detail_days()), dt.time.min)


def run_nightly():
	summarize_months()
	delete_old_details()
	delete_old_summaries()


# --- 1. monthly summaries --------------------------------------------------------------------


def summarize_months():
	today = getdate()
	last_month = get_first_day(add_months(today, -1))
	first_complete = detail_cutoff().date()  # months starting on/after this still have every day

	oldest = frappe.db.sql("select min(started_at) from `tabMonitoring Work Session`")[0][0]
	if not oldest:
		return
	# Months already past "Keep Monthly Summaries For" would be deleted again tonight.
	month = max(get_first_day(getdate(oldest)), get_first_day(add_days(today, -summary_days())))
	while month <= last_month:
		complete = month >= first_complete
		if complete or not frappe.db.exists("Monitoring Monthly Summary", {"month_start": month}):
			summarize_month(month)
			frappe.db.commit()
		month = add_months(month, 1)


def summarize_month(month_start: dt.date):
	month_end = get_last_day(month_start)
	offset = day_offset_minutes(month_start)
	tz = dt.timezone(dt.timedelta(minutes=offset))
	start = dt.datetime.combine(month_start, dt.time.min, tz)
	end = dt.datetime.combine(add_days(month_end, 1), dt.time.min, tz)
	employees = frappe.get_all(
		"Monitoring Work Session",
		filters=[["started_at", "<", to_db(end)]],
		or_filters=[["ended_at", "is", "not set"], ["ended_at", ">", to_db(start)]],
		pluck="employee",
		distinct=True,
	)
	if not employees:
		return
	reports = report.build_many(employees, "month", month_start, offset, include_timeline=False)
	for employee, result in reports.items():
		worked = result["active_seconds"] + result["idle_seconds"]
		if worked + result["break_seconds"] == 0:
			continue
		values = {
			"month_start": month_start,
			"month_end": month_end,
			"worked_seconds": worked,
			"active_seconds": result["active_seconds"],
			"idle_seconds": result["idle_seconds"],
			"break_seconds": result["break_seconds"],
			"first_activity_at": to_db(result["first_activity_at"]),
			"last_activity_at": to_db(result["last_activity_at"]),
			"days": json.dumps(
				[
					{
						"date": day["date"].isoformat(),
						"active_seconds": day["active_seconds"],
						"idle_seconds": day["idle_seconds"],
						"break_seconds": day["break_seconds"],
					}
					for day in result["days"]
				]
			),
			"applications": json.dumps(result["applications"][:MAX_SUMMARY_APPS]),
		}
		name = frappe.db.get_value("Monitoring Monthly Summary", {"employee": employee, "month_start": month_start})
		if name:
			frappe.db.set_value("Monitoring Monthly Summary", name, values)
		else:
			frappe.get_doc(
				{
					"doctype": "Monitoring Monthly Summary",
					"employee": employee,
					"month": month_start.strftime("%Y-%m"),
					**values,
				}
			).insert(ignore_permissions=True)


def summary_report(employee: str, month_start: dt.date) -> dict | None:
	"""A month report from its saved summary, in the shape report.build_many returns, when the
	month's detailed data has started being deleted; else None (the live report is complete)."""
	if month_start >= detail_cutoff().date():
		return None
	row = frappe.db.get_value(
		"Monitoring Monthly Summary",
		{"employee": employee, "month_start": month_start},
		["month_start", "month_end", "active_seconds", "idle_seconds", "break_seconds", "first_activity_at",
		 "last_activity_at", "days", "applications"],
		as_dict=True,
	)
	if not row:
		return None
	return {
		"period": "month",
		"start_date": getdate(row.month_start),
		"end_date": getdate(row.month_end),
		"active_seconds": cint(row.active_seconds),
		"idle_seconds": cint(row.idle_seconds),
		"break_seconds": cint(row.break_seconds),
		"first_activity_at": from_db(row.first_activity_at),
		"last_activity_at": from_db(row.last_activity_at),
		"days": [{**day, "date": getdate(day["date"])} for day in json.loads(row.days or "[]")],
		"intervals": [],
		"applications": json.loads(row.applications or "[]"),
		"sessions": [],
		"timeline": [],
		"from_summary": True,
	}


# --- 2. detailed data ------------------------------------------------------------------------


def delete_old_details():
	cutoff = detail_cutoff()
	_delete_screenshots(cutoff)

	while True:
		sessions = frappe.db.sql(
			"""select name from `tabMonitoring Work Session`
			where coalesce(ended_at, started_at) < %s limit %s""",
			(cutoff, DELETE_CHUNK),
			pluck=True,
		)
		if not sessions:
			break
		for doctype in ("Monitoring Activity", "Monitoring App Usage"):
			frappe.db.delete(doctype, {"work_session": ["in", sessions]})
		frappe.db.delete("Monitoring Work Session", {"name": ["in", sessions]})
		frappe.db.commit()

	frappe.db.delete("Monitoring Activity", {"captured_at": ["<", cutoff]})
	frappe.db.delete("Monitoring Event", {"occurred_at": ["<", cutoff]})
	frappe.db.commit()


def _delete_screenshots(cutoff: dt.datetime):
	old = {"captured_at": ["<", cutoff]}
	in_drive = frappe.db.exists("Monitoring Screenshot", {**old, "drive_file_id": ["is", "set"]})
	drive_done = True
	if in_drive and drive_configured():
		try:
			_delete_drive_day_folders(cutoff.date())
		except StorageUnavailable:
			drive_done = False  # keep these records; try again tomorrow
			frappe.logger("monitoring").warning("Old screenshots could not be deleted from Google Drive.")

	# Images still kept on the server (from before Drive was set up).
	for row in frappe.get_all(
		"Monitoring Screenshot", filters={**old, "file_url": ["is", "set"]}, fields=["name"]
	):
		for name in frappe.get_all(
			"File", {"attached_to_doctype": "Monitoring Screenshot", "attached_to_name": row.name}, pluck="name"
		):
			frappe.delete_doc("File", name, ignore_permissions=True, force=True)

	filters = old if drive_done else {**old, "drive_file_id": ["is", "not set"]}
	frappe.db.delete("Monitoring Screenshot", filters)
	frappe.db.commit()


def _delete_drive_day_folders(before: dt.date):
	"""Deletes <employee>/<YYYY-MM-DD> folders (with their screenshots) for days before `before`."""
	drive = GoogleDrive()
	limit = before.isoformat()
	for employee_folder in drive.list_folders(drive.root):
		for day in drive.list_folders(employee_folder["id"]):
			if DAY_FOLDER.fullmatch(day["name"]) and day["name"] < limit:
				drive.delete(day["id"])
				drive.cache.delete_value(f"{CACHE_PREFIX}folder:{employee_folder['id']}:{day['name']}")


# --- 3. monthly summaries past their time ----------------------------------------------------


def delete_old_summaries():
	frappe.db.delete(
		"Monitoring Monthly Summary", {"month_end": ["<", add_days(getdate(), -summary_days())]}
	)
	frappe.db.commit()
