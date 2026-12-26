"""What the HRMS monitoring screens call. Only HR Manager and System Manager may use them; every
method checks that here, on the server, and checks read access to the employee as well.
"""

import datetime as dt

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, getdate

from hrms.monitoring import report
from hrms.monitoring.errors import StorageUnavailable
from hrms.monitoring.storage import read_screenshot
from hrms.monitoring.utils import (
	day_offset_minutes,
	from_db,
	is_enabled,
	is_hr_user,
	require_hr,
	to_db,
	to_user,
	utcnow,
)

SCREENSHOT_PAGE = 60


def _for_user(value):
	"""Aware datetimes -> site-timezone text, as Frappe sends datetimes to the browser."""
	if isinstance(value, dt.datetime):
		return to_user(value)
	if isinstance(value, dt.date):
		return value.isoformat()
	if isinstance(value, dict):
		return {key: _for_user(item) for key, item in value.items()}
	if isinstance(value, list):
		return [_for_user(item) for item in value]
	return value


def _employee(employee: str):
	doc = frappe.get_doc("Employee", employee)
	doc.check_permission("read")
	return doc


def _work_day(date: str | None) -> dt.date:
	"""The given day, or the current work day (which starts at the configured hour)."""
	if date:
		return getdate(date)
	today = getdate()
	offset = day_offset_minutes(today)
	return (utcnow() + dt.timedelta(minutes=offset)).date()


def _day_bounds(day: dt.date) -> tuple[dt.datetime, dt.datetime]:
	tz = dt.timezone(dt.timedelta(minutes=day_offset_minutes(day)))
	start = dt.datetime.combine(day, dt.time.min, tz)
	return start, start + dt.timedelta(days=1)


def _approved_leaves(start, end, employees: list[str] | None = None) -> list[dict]:
	filters = {"docstatus": 1, "status": "Approved", "from_date": ["<=", end], "to_date": [">=", start]}
	if employees is not None:
		filters["employee"] = ["in", employees]
	return frappe.get_all(
		"Leave Application",
		filters=filters,
		fields=["name", "employee", "leave_type", "from_date", "to_date", "half_day", "half_day_date"],
		order_by="from_date asc",
	)


def _status_row(employee: frappe._dict, device, now) -> dict:
	return {
		"employee_code": employee.name,
		"display_name": employee.employee_name,
		"email": employee.user_id or employee.company_email or employee.personal_email,
		"is_active": employee.status == "Active",
		"status": report.live_status(device, now),
		"last_seen_at": from_db(device.last_seen_at) if device else None,
		"machine_name": device.machine_name if device else None,
	}


@frappe.whitelist()
def get_status() -> dict:
	"""Whether the monitoring buttons should show for this user."""
	allowed = is_hr_user()
	return {"enabled": allowed and is_enabled(), "allowed": allowed}


@frappe.whitelist()
def get_dashboard(date: str | None = None) -> dict:
	"""Every active employee this user may see, with the work day's monitoring and leave."""
	require_hr()
	day = _work_day(date)
	now = utcnow()
	employees = frappe.get_list(
		"Employee",
		filters={"status": "Active"},
		fields=["name", "employee_name", "department", "designation", "image", "user_id", "status"],
		order_by="employee_name asc",
		limit_page_length=0,
	)
	names = [e.name for e in employees]
	devices = report.latest_devices(names)
	tracked = [name for name in names if name in devices]
	reports = report.build_many(tracked, "day", day, day_offset_minutes(day), include_timeline=False, now=now)
	leaves = {row.employee: row for row in _approved_leaves(day, day, names)}

	rows = []
	for e in employees:
		monitoring = None
		if e.name in devices:
			r = reports[e.name]
			monitoring = {
				**_status_row(e, devices[e.name], now),
				"work_seconds": r["active_seconds"] + r["idle_seconds"],
				"active_seconds": r["active_seconds"],
				"break_seconds": r["break_seconds"],
				"top_application": r["applications"][0]["application_name"] if r["applications"] else None,
				"first_activity_at": r["first_activity_at"],
			}
		rows.append(
			{
				"employee": e.name,
				"employee_name": e.employee_name,
				"department": e.department,
				"designation": e.designation,
				"image": e.image,
				"monitoring": monitoring,
				"leave": leaves.get(e.name),
			}
		)
	return _for_user({"date": day, "server_time": now, "rows": rows})


@frappe.whitelist()
def get_employee_report(
	employee: str, period: str = "week", date: str | None = None, end_date: str | None = None
) -> dict:
	require_hr()
	doc = _employee(employee)
	if period not in report.PERIODS:
		frappe.throw(_("Choose day, week, month or custom."))
	day = _work_day(date)
	last = None
	if period == "custom":
		last = getdate(end_date or add_days(day, 6))
		if last < day or date_diff(last, day) >= report.MAX_CUSTOM_RANGE_DAYS:
			frappe.throw(_("Choose an end date on or after the start, at most a year later."))
	now = utcnow()
	result = None
	if period == "month":
		# Details older than the retention period are deleted; the month's saved totals remain.
		from hrms.monitoring.retention import summary_report

		result = summary_report(doc.name, report.period_days("month", day)[0])
	if result is None:
		result = report.build_many([doc.name], period, day, day_offset_minutes(day), end_date=last, now=now)[
			doc.name
		]
	device = report.latest_devices([doc.name]).get(doc.name)
	result["employee"] = _status_row(frappe._dict(doc.as_dict()), device, now)
	result["leaves"] = _approved_leaves(result["start_date"], result["end_date"], [doc.name])
	return _for_user(result)


@frappe.whitelist()
def get_screenshots(employee: str, date: str | None = None, offset: int = 0) -> dict:
	require_hr()
	_employee(employee)
	start, end = _day_bounds(_work_day(date))
	filters = [
		["employee", "=", employee],
		["upload_status", "=", "uploaded"],
		["captured_at", ">=", to_db(start)],
		["captured_at", "<", to_db(end)],
	]
	rows = frappe.get_all(
		"Monitoring Screenshot",
		filters=filters,
		fields=["name", "captured_at", "application_name", "activity_state", "width", "height"],
		order_by="captured_at desc",
		start=max(0, cint(offset)),
		page_length=SCREENSHOT_PAGE,
	)
	return {
		"screenshots": [{**row, "id": row.name} for row in rows],
		"total": frappe.db.count("Monitoring Screenshot", filters),
	}


# Seeing a saved secret and changing Monitoring Settings need the Monitoring admin password:
# MONITORING_ADMIN_PASSWORD in docker/.env (site_config "monitoring_admin_password"), which can be
# given to someone without sharing an account. When it is not set, the Administrator account's
# login password is asked instead.
ADMIN_PASSWORD_TRIES = 5  # per user, per ADMIN_PASSWORD_WINDOW seconds
ADMIN_PASSWORD_WINDOW = 300
SAVE_CONFIRM_SECONDS = 120  # how long a confirmation allows one save


def _check_admin_password(password: str):
	"""Throws unless `password` is the Monitoring admin password (or, when none is set, the
	Administrator account's). A few tries per user only, so it cannot be guessed through this."""
	import hmac

	from frappe.utils.password import check_password

	require_hr()
	frappe.has_permission("Monitoring Settings", "write", throw=True)

	user = frappe.session.user
	key = frappe.cache.make_key(f"rl:hrms.monitoring.admin_password:{user}")
	frappe.cache.set(key, 0, ex=ADMIN_PASSWORD_WINDOW, nx=True)  # nosemgrep: frappe-cache-breaks-multitenancy
	if frappe.cache.incrby(key, 1) > ADMIN_PASSWORD_TRIES:
		raise frappe.TooManyRequestsError(_("Too many attempts. Please wait 5 minutes and try again."))

	expected = frappe.conf.get("monitoring_admin_password")
	if expected:
		if not hmac.compare_digest(str(password or "").encode(), str(expected).encode()):
			frappe.throw(_("That is not the admin password."), title=_("Wrong Password"))
		return
	try:
		check_password("Administrator", password or "")
	except frappe.AuthenticationError:
		# a plain validation error: a 401 would make the browser treat it as an expired session
		frappe.throw(_("That is not the admin password."), title=_("Wrong Password"))


def save_confirmation_key(user: str) -> str:
	return f"hrms:monitoring-settings-save-confirmed:{user}"


# The secret (Password) fields of Monitoring Settings. The browser only ever gets "*****" for them.
SECRET_FIELDS = (
	"signout_password",
	"drive_client_secret",
	"drive_refresh_token",
	"slack_webhook_url",
	"slack_bot_token",
	"slack_signing_secret",
)


@frappe.whitelist(methods=["POST"])
def reveal_secret(fieldname: str, password: str) -> str:
	"""One saved secret of Monitoring Settings, after the Administrator password is entered."""
	if fieldname not in SECRET_FIELDS:
		frappe.throw(_("This field cannot be shown."))
	_check_admin_password(password)
	settings = frappe.get_single("Monitoring Settings")
	return settings.get_password(fieldname, raise_exception=False) or ""


@frappe.whitelist(methods=["POST"])
def confirm_settings_save(password: str) -> bool:
	"""Allows this user's next save of Monitoring Settings (within SAVE_CONFIRM_SECONDS), after
	the Administrator password is entered. MonitoringSettings.validate checks and uses it up."""
	_check_admin_password(password)
	frappe.cache.set_value(
		save_confirmation_key(frappe.session.user), 1, expires_in_sec=SAVE_CONFIRM_SECONDS
	)
	return True


@frappe.whitelist(methods=["POST"])
def save_retention(keep_detail_days, keep_summary_days, password: str) -> dict:
	"""Data Retention's own Save button: saves only the two "Keep ... For (days)" values, after the
	Administrator password, without saving the rest of the form."""
	require_hr()
	frappe.has_permission("Monitoring Settings", "write", throw=True)
	_check_admin_password(password)
	detail, summary = cint(keep_detail_days), cint(keep_summary_days)
	if detail < 35:
		# A month must end and be summarised before its first day's details are deleted.
		frappe.throw(_("Keep Detailed Data For must be at least 35 days."))
	if summary < 31:
		frappe.throw(_("Keep Monthly Summaries For must be at least 31 days."))
	# no new "modified": a form open with other unsaved changes can still be saved after this
	for field, value in (("keep_detail_days", detail), ("keep_summary_days", summary)):
		frappe.db.set_single_value("Monitoring Settings", field, value, update_modified=False)
	frappe.clear_document_cache("Monitoring Settings", "Monitoring Settings")
	return {"keep_detail_days": detail, "keep_summary_days": summary}


def _screenshot_rule_info(employee: str) -> dict:
	"""This employee's screenshot setting: their own row in Monitoring Settings > Per Employee,
	else the defaults."""
	config = frappe.get_single("Monitoring Settings")
	row = next((rule for rule in config.employee_rules if rule.employee == employee), None)
	return {
		"custom": bool(row),
		"enabled": bool(row.screenshots_enabled if row else config.screenshots_enabled),
		"interval": cint((row.screenshot_interval_seconds if row else config.screenshot_interval_seconds) or 60),
		"default_enabled": bool(config.screenshots_enabled),
		"default_interval": cint(config.screenshot_interval_seconds or 60),
	}


@frappe.whitelist()
def get_screenshot_rule(employee: str) -> dict:
	require_hr()
	_employee(employee)
	return _screenshot_rule_info(employee)


@frappe.whitelist(methods=["POST"])
def set_screenshot_rule(
	employee: str, password: str, use_default: int = 0, enabled: int = 1, interval: int = 60
) -> dict:
	"""Sets this employee's screenshot setting (on/off and how often) or puts them back on the
	defaults; needs the Administrator password. The laptop picks it up on its next heartbeat."""
	_employee(employee)
	_check_admin_password(password)
	config = frappe.get_doc("Monitoring Settings")
	row = next((rule for rule in config.employee_rules if rule.employee == employee), None)
	if cint(use_default):
		if row:
			config.remove(row)
	else:
		if not row:
			row = config.append("employee_rules", {"employee": employee})
		row.screenshots_enabled = 1 if cint(enabled) else 0
		row.screenshot_interval_seconds = cint(interval)
	config.flags.admin_confirmed = True  # the Administrator password was just checked
	config.save()
	return _screenshot_rule_info(employee)


SCREENSHOT_FOLDER_DAYS = 7


@frappe.whitelist()
def get_screenshot_days(employee: str, date: str | None = None) -> dict:
	"""The screenshot "folders" of the employee page: the given day (default: the current work day)
	and the 6 days before it, newest first. Only days that have screenshots are listed, each with
	its count and latest screenshot (the folder's cover)."""
	require_hr()
	_employee(employee)
	last = _work_day(date)
	folders = []
	for back in range(SCREENSHOT_FOLDER_DAYS):
		day = last - dt.timedelta(days=back)
		start, end = _day_bounds(day)
		filters = [
			["employee", "=", employee],
			["upload_status", "=", "uploaded"],
			["captured_at", ">=", to_db(start)],
			["captured_at", "<", to_db(end)],
		]
		count = frappe.db.count("Monitoring Screenshot", filters)
		if not count:
			continue
		cover = frappe.get_all(
			"Monitoring Screenshot", filters=filters, pluck="name", order_by="captured_at desc", limit=1
		)
		folders.append({"date": day.isoformat(), "count": count, "cover": cover[0] if cover else None})
	return {
		"start_date": (last - dt.timedelta(days=SCREENSHOT_FOLDER_DAYS - 1)).isoformat(),
		"end_date": last.isoformat(),
		"days": folders,
	}


@frappe.whitelist(methods=["GET"])
def screenshot_image(employee: str, screenshot: str):
	"""One screenshot image, read through HRMS so Drive stays private."""
	require_hr()
	_employee(employee)
	shot = frappe.get_doc("Monitoring Screenshot", screenshot)
	if shot.employee != employee:
		raise frappe.PermissionError
	try:
		content = read_screenshot(shot)
	except StorageUnavailable as error:
		frappe.throw(str(error), title=_("Screenshot"))
	frappe.local.response.update(
		{
			"type": "download",
			"filename": f"{shot.name}.jpg",
			"filecontent": content,
			"content_type": "image/jpeg",
			"display_content_as": "inline",
		}
	)


CONNECTION_STATUS_KEY = "hrms:monitoring:connection-status"
CONNECTION_STATUS_SECONDS = 300  # a checked status is shown again for this long without asking Google/Slack


def clear_connection_status():
	frappe.cache.delete_value(CONNECTION_STATUS_KEY)


@frappe.whitelist()
def connection_status(refresh: int = 0) -> dict:
	"""Whether Google Drive, the Slack webhook and the Slack AI Bot work, for the green / red badges in
	Monitoring Settings: {"drive": {"state", "message"}, "slack": {...}, "slack_bot": {...}}.
	`refresh` checks again now. slack_bot also has "keys", the status of each AI key, always as it is now."""
	from hrms.monitoring.slack import check_webhook
	from hrms.monitoring.slack_bot import check_bot, key_statuses
	from hrms.monitoring.storage import check_drive

	require_hr()
	frappe.has_permission("Monitoring Settings", "read", throw=True)
	result = None if cint(refresh) else frappe.cache.get_value(CONNECTION_STATUS_KEY)
	if not result or "slack_bot" not in result:
		result = {"drive": check_drive(), "slack": check_webhook(), "slack_bot": check_bot()}
		frappe.cache.set_value(CONNECTION_STATUS_KEY, result, expires_in_sec=CONNECTION_STATUS_SECONDS)
	return {**result, "slack_bot": {**result["slack_bot"], "keys": key_statuses()}}


@frappe.whitelist()
def slack_bot_setup() -> dict:
	"""For the Slack AI Bot section: the manifest that creates the Slack app, and its event address."""
	from hrms.monitoring.slack_bot import app_manifest, events_url

	require_hr()
	return {"manifest": frappe.as_json(app_manifest()), "events_url": events_url()}


@frappe.whitelist(methods=["POST"])
def send_slack_report(period: str = "day", employee: str | None = None, date: str | None = None) -> dict:
	"""Posts a report to the Slack channel now: the employees chosen under Slack Reports
	(every employee when "All Employees"), or only `employee`."""
	from hrms.monitoring.slack import post_reports

	require_hr()
	if period not in ("day", "week", "month"):
		frappe.throw(_("Choose day, week or month."))
	if employee:
		_employee(employee)
	return {"messages": post_reports(period, _work_day(date), [employee] if employee else None)}


@frappe.whitelist(methods=["POST"])
def request_upload_now() -> dict:
	""""Upload Now" in Monitoring Settings: every laptop sends all the data it has saved.

	Laptops are never called: each one sees the request in its next heartbeat (about every
	30 seconds) and uploads; one that is off uploads when it is next switched on.
	"""
	from hrms.monitoring.utils import ONLINE_WINDOW

	require_hr()
	frappe.has_permission("Monitoring Settings", "write", throw=True)
	now = utcnow()
	# not a settings change: no new "modified", so a form open elsewhere still saves
	frappe.db.set_single_value("Monitoring Settings", "upload_now_requested_at", to_db(now), update_modified=False)
	frappe.clear_document_cache("Monitoring Settings", "Monitoring Settings")
	online = frappe.db.count(
		"Monitoring Device", {"is_active": 1, "last_seen_at": [">", to_db(now - ONLINE_WINDOW)]}
	)
	return {"online": online}


def _last_data_received(employees: list[str]) -> dict:
	"""When HRMS last received work data (a screenshot or activity) from each employee's laptop."""
	if not employees:
		return {}
	latest = {}
	for table in ("tabMonitoring Screenshot", "tabMonitoring Activity"):
		rows = frappe.db.sql(
			f"select employee, max(creation) from `{table}` where employee in %(employees)s group by employee",
			{"employees": employees},
		)
		for employee, last in rows:
			if last and (employee not in latest or last > latest[employee]):
				latest[employee] = last
	# creation is in the site's time zone already, as the browser shows it
	return {employee: str(last) for employee, last in latest.items()}


@frappe.whitelist()
def employee_upload_list() -> list[dict]:
	"""Monitoring Settings > Data Retention > Employee Data Upload: one card per active employee,
	with their laptop's state, so HR can ask one employee's laptop to send its data now."""
	from hrms.monitoring.utils import ONLINE_WINDOW

	require_hr()
	now = utcnow()
	employees = frappe.get_all(
		"Employee",
		filters={"status": "Active"},
		fields=["name", "employee_name", "image", "department", "designation"],
		order_by="employee_name asc",
	)
	names = [e.name for e in employees]
	devices = {}
	for device in frappe.get_all(
		"Monitoring Device",
		filters={"employee": ["in", names or [""]], "is_active": 1},
		fields=["employee", "machine_name", "app_version", "last_seen_at", "last_activity_state", "upload_requested_at"],
		order_by="last_seen_at desc",
	):
		devices.setdefault(device.employee, device)  # the laptop seen most recently
	received = _last_data_received(names)
	cards = []
	for e in employees:
		device = devices.get(e.name)
		seen = from_db(device.last_seen_at) if device else None
		requested = from_db(device.upload_requested_at) if device else None
		cards.append(
			{
				"employee": e.name,
				"employee_name": e.employee_name,
				"image": e.image,
				"department": e.department,
				"designation": e.designation,
				"has_laptop": device is not None,
				"machine_name": device.machine_name if device else None,
				"app_version": device.app_version if device else None,
				"online": seen is not None and now - seen <= ONLINE_WINDOW,
				"state": device.last_activity_state if device else None,
				"last_seen_at": _for_user(seen) if seen else None,
				"upload_requested_at": _for_user(requested) if requested else None,
				"last_data_at": received.get(e.name),
			}
		)
	return cards


@frappe.whitelist(methods=["POST"])
def request_employee_upload(employee: str) -> dict:
	"""The button on an employee's card: that employee's laptop sends all the data it saved, at
	once (on its next heartbeat, within about 30 seconds); a laptop that is off sends it when it is
	next switched on. Other employees' laptops are not asked."""
	from hrms.monitoring.utils import ONLINE_WINDOW

	require_hr()
	frappe.has_permission("Monitoring Settings", "write", throw=True)
	_employee(employee)
	devices = frappe.get_all(
		"Monitoring Device", filters={"employee": employee, "is_active": 1}, fields=["name", "last_seen_at"]
	)
	if not devices:
		frappe.throw(
			_("This employee has not signed in to the desktop app on any laptop."), title=_("No Laptop")
		)
	now = utcnow()
	online = [d for d in devices if (seen := from_db(d.last_seen_at)) is not None and now - seen <= ONLINE_WINDOW]
	if not online:
		# Not queued: HR asked for the data now, and an offline laptop cannot send it now.
		last = max((from_db(d.last_seen_at) for d in devices if d.last_seen_at), default=None)
		frappe.throw(
			_(
				"This employee's laptop is offline (switched off, or no internet), so its data cannot be sent now. Last online: {0}. Try again when the laptop is online."
			).format(frappe.format(to_db(last), "Datetime") if last else _("never")),
			title=_("Laptop Offline"),
		)
	for device in online:
		frappe.db.set_value(
			"Monitoring Device", device.name, "upload_requested_at", to_db(now), update_modified=False
		)
	return {"laptops": len(online), "requested_at": _for_user(now)}


@frappe.whitelist(methods=["POST"])
def request_drive_upload_now() -> dict:
	"""Google Drive Upload > "Upload Now": every screenshot the server holds moves to Drive now
	(in the background)."""
	from hrms.monitoring.storage import drive_configured, run_drive_schedule, screenshots_on_server

	require_hr()
	frappe.has_permission("Monitoring Settings", "write", throw=True)
	if not drive_configured():
		frappe.throw(_("Set up Google Drive first (Monitoring Settings > Google Drive)."), title=_("Google Drive Not Set Up"))
	waiting = screenshots_on_server()
	# not a settings change: no new "modified", so a form open elsewhere still saves
	frappe.db.set_single_value("Monitoring Settings", "drive_upload_now_requested_at", to_db(utcnow()), update_modified=False)
	frappe.clear_document_cache("Monitoring Settings", "Monitoring Settings")
	run_drive_schedule()
	return {"waiting": waiting}


@frappe.whitelist()
def drive_upload_status() -> dict:
	"""For the Google Drive Upload section: screenshots waiting on the server, and the last move."""
	from hrms.monitoring.storage import drive_configured, screenshots_on_server

	require_hr()
	last = from_db(frappe.db.get_single_value("Monitoring Settings", "drive_upload_last_at"))
	return {
		"drive_configured": drive_configured(),
		"waiting": screenshots_on_server(),
		"last_at": _for_user(last) if last else None,
	}


# --- desktop app download, for every employee -------------------------------------------------


def desktop_app_info() -> dict:
	"""What /desktop-app shows the signed-in user."""
	from hrms.monitoring.storage import installer_published
	from hrms.monitoring.utils import settings

	user = frappe.session.user
	employee = frappe.db.get_value(
		"Employee", {"user_id": user, "status": "Active"}, ["name", "employee_name"], as_dict=True
	)
	config = settings()
	return {
		"user": user,
		"employee": employee,
		"allowed": bool(employee) or is_hr_user(),
		"enabled": bool(config.enabled),
		"published": installer_published(),
		"version": config.desktop_app_version,
		"size_mb": round(cint(config.desktop_installer_size) / 1024 / 1024, 1),
	}


@frappe.whitelist(methods=["GET"])
def download_desktop_app():
	"""The desktop app installer, for a signed-in user linked to an active employee (or HR)."""
	from hrms.monitoring.device_api import send_installer

	if frappe.session.user == "Guest":
		raise frappe.PermissionError
	if not desktop_app_info()["allowed"]:
		frappe.throw(
			_("Your account is not linked to an active employee. Ask HR to link it."), frappe.PermissionError
		)
	try:
		send_installer()
	except StorageUnavailable as error:
		frappe.throw(str(error), title=_("Desktop App"))
