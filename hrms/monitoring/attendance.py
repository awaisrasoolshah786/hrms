"""Attendance from the desktop app's Check In / Check Out buttons.

Each press becomes an HRMS Employee Checkin, and the work day's Attendance is kept in step with
them straight away: "Present" (a draft) from the first Check In, with its in time; on Check Out
the out time and working hours are filled in and the Attendance is submitted. Checking in again
later that day reopens nothing: the submitted Attendance's out time and hours are updated.

The desktop queues presses made without internet and sends them later with the press time.
That time is not taken from the laptop's clock as is (it could be set back): the app sends the
seconds that passed since the press, measured on a clock the user cannot change, or failing that
(the laptop restarted) its own clock at sending, and HRMS measures from its own clock.

A work day whose last press is a Check In gets an automatic check-out (close_forgotten_checkouts),
at the last time the laptop recorded activity that day; a real Check Out arriving later replaces it.
Approved leave is respected by HRMS's own Attendance rules ("On Leave" / "Half Day").
"""

import datetime as dt

import frappe
from frappe import _

from hrms.hr.doctype.employee_checkin.employee_checkin import calculate_working_hours
from hrms.monitoring.errors import InvalidData
from hrms.monitoring.utils import UTC, day_offset_minutes, from_db, to_db, utcnow

AUTO_CHECKOUT = "Auto check-out (Check Out not pressed)"
SENT_LATER = " (sent later)"
MAX_DELAY = dt.timedelta(days=7)
LATE_AFTER = dt.timedelta(minutes=2)
LOG_TYPES = ("IN", "OUT")


def work_day(at: dt.datetime) -> dt.date:
	"""The work day an instant belongs to (days start at Monitoring Settings' start hour)."""
	local = at.astimezone(UTC) + dt.timedelta(minutes=day_offset_minutes(at.date()))
	return local.date()


def day_bounds_db(day: dt.date) -> tuple[dt.datetime, dt.datetime]:
	tz = dt.timezone(dt.timedelta(minutes=day_offset_minutes(day)))
	start = dt.datetime.combine(day, dt.time.min, tz)
	return to_db(start), to_db(start + dt.timedelta(days=1))


def press_time(occurred_at: dt.datetime, sent_at: dt.datetime | None, elapsed_seconds) -> dt.datetime:
	"""When the button was really pressed, on HRMS's clock."""
	now = utcnow()
	if elapsed_seconds is not None:
		at = now - dt.timedelta(seconds=max(0.0, float(elapsed_seconds)))
	elif sent_at is not None:
		at = now - max(dt.timedelta(0), sent_at - occurred_at)
	else:
		at = now
	return min(at, now).replace(microsecond=0)


def record_press(device, log_type: str, at: dt.datetime, sent_later: bool) -> dict:
	"""Saves one Check In / Check Out and brings that day's Attendance up to date."""
	if log_type not in LOG_TYPES:
		raise InvalidData(_("log_type must be IN or OUT."))
	if utcnow() - at > MAX_DELAY:
		# 400: the desktop drops it instead of retrying forever
		raise InvalidData(_("This check-in is more than 7 days old; ask HR to add it."))
	day = work_day(at)
	_remove_auto_checkouts(device.employee, day)

	time = to_db(at)
	name = frappe.db.get_value("Employee Checkin", {"employee": device.employee, "time": time, "log_type": log_type})
	if not name:
		checkin = frappe.get_doc(
			{
				"doctype": "Employee Checkin",
				"employee": device.employee,
				"log_type": log_type,
				"time": time,
				"device_id": ((device.machine_name or "Desktop App")[:120] + (SENT_LATER if sent_later else "")),
				"skip_auto_attendance": 1,  # this module keeps the Attendance itself
			}
		)
		checkin.flags.ignore_permissions = True
		checkin.insert()
		name = checkin.name
	attendance = sync_attendance(device.employee, day)
	return {"name": name, "attendance": attendance}


def _remove_auto_checkouts(employee: str, day: dt.date):
	start, end = day_bounds_db(day)
	for name in frappe.get_all(
		"Employee Checkin",
		filters={"employee": employee, "device_id": AUTO_CHECKOUT, "time": ["between", [start, end]]},
		pluck="name",
	):
		frappe.delete_doc("Employee Checkin", name, ignore_permissions=True, force=True)


def sync_attendance(employee: str, day: dt.date) -> str | None:
	"""Creates or updates the day's Attendance from its desktop check-ins; returns its name."""
	start, end = day_bounds_db(day)
	logs = frappe.get_all(
		"Employee Checkin",
		filters=[
			["employee", "=", employee],
			["time", ">=", start],
			["time", "<", end],
			["skip_auto_attendance", "=", 1],
		],
		fields=["name", "log_type", "time", "attendance"],
		order_by="time asc",
	)
	if not logs:
		return None
	hours, in_time, _out = calculate_working_hours(
		logs, "Strictly based on Log Type in Employee Checkin", "Every Valid Check-in and Check-out"
	)
	in_time = next((log.time for log in logs if log.log_type == "IN"), None)
	closed = logs[-1].log_type == "OUT"
	out_time = logs[-1].time if closed else None
	values = {"in_time": in_time, "out_time": out_time, "working_hours": hours}

	existing = frappe.db.get_value(
		"Attendance",
		{"employee": employee, "attendance_date": day, "docstatus": ["<", 2]},
		["name", "docstatus", "status"],
		as_dict=True,
	)
	previous_mute = frappe.flags.mute_messages
	frappe.flags.mute_messages = True  # HRMS's Attendance notes ("on leave", ...) are for desk users
	try:
		if existing and existing.docstatus == 1:
			name = existing.name
			if existing.status in ("Present", "Half Day", "Work From Home"):
				frappe.db.set_value("Attendance", name, values)
		else:
			if existing:
				doc = frappe.get_doc("Attendance", existing.name)
				doc.update(values)
			else:
				doc = frappe.get_doc(
					{
						"doctype": "Attendance",
						"employee": employee,
						"attendance_date": day,
						"status": "Present",
						"company": frappe.db.get_value("Employee", employee, "company"),
						**values,
					}
				)
			doc.flags.ignore_permissions = True
			doc.save()
			if closed:
				doc.submit()
			name = doc.name
	finally:
		frappe.flags.mute_messages = previous_mute

	unlinked = [log.name for log in logs if log.attendance != name]
	if unlinked:
		frappe.db.set_value("Employee Checkin", {"name": ["in", unlinked]}, "attendance", name)
	return name


def close_forgotten_checkouts():
	"""Hourly: a finished work day whose last press was Check In gets an automatic check-out at
	the laptop's last recorded activity that day (or the check-in itself if there is none)."""
	today = work_day(utcnow())
	for row in frappe.get_all(
		"Attendance",
		filters={"docstatus": 0, "attendance_date": ["<", today]},
		fields=["name", "employee", "attendance_date"],
	):
		day = row.attendance_date
		start, end = day_bounds_db(day)
		last = frappe.get_all(
			"Employee Checkin",
			filters={"attendance": row.name, "skip_auto_attendance": 1},
			fields=["log_type", "time"],
			order_by="time desc",
			limit=1,
		)
		if not last:
			continue  # not made from desktop check-ins: HR's own draft
		if last[0].log_type == "IN":
			out = _last_activity(row.employee, last[0].time, end) or last[0].time
			frappe.get_doc(
				{
					"doctype": "Employee Checkin",
					"employee": row.employee,
					"log_type": "OUT",
					"time": out,
					"device_id": AUTO_CHECKOUT,
					"skip_auto_attendance": 1,
				}
			).insert(ignore_permissions=True)
			frappe.get_doc("Attendance", row.name).add_comment(
				"Comment", _("Check Out was not pressed; HRMS checked out at the last activity on the laptop.")
			)
		try:
			sync_attendance(row.employee, day)
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Monitoring: could not close attendance {row.name}")


def _last_activity(employee: str, after: dt.datetime, before: dt.datetime) -> dt.datetime | None:
	"""Latest recorded activity / session end of the employee in [after, before), stored time."""
	candidates = []
	for doctype, field in (("Monitoring Activity", "captured_at"), ("Monitoring Work Session", "ended_at")):
		candidates += frappe.get_all(
			doctype,
			filters=[["employee", "=", employee], [field, ">=", after], [field, "<", before]],
			pluck=field,
			order_by=f"{field} desc",
			limit=1,
		)
	found = [from_db(value) for value in candidates if value]
	return to_db(max(found)) if found else None
