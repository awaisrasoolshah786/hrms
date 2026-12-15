"""Shared helpers for Employee Monitoring.

Times: the desktop app sends timezone-aware UTC. Frappe stores Datetime fields without a zone,
in the site's system timezone, so every stored value is converted on the way in (to_db) and
out (from_db). Report code works in aware UTC only.
"""

import datetime as dt
from functools import lru_cache
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.utils import get_system_timezone

UTC = dt.timezone.utc
HR_ROLES = ("HR Manager", "System Manager")
# A device that has not checked in for this long counts as offline.
ONLINE_WINDOW = dt.timedelta(minutes=3)


@lru_cache(maxsize=8)
def _zone(name: str) -> ZoneInfo:
	return ZoneInfo(name)


def system_zone() -> ZoneInfo:
	return _zone(get_system_timezone())


def utcnow() -> dt.datetime:
	return dt.datetime.now(UTC)


def to_db(value: dt.datetime | None) -> dt.datetime | None:
	"""Aware datetime -> naive system-timezone datetime, as Frappe stores it."""
	if value is None:
		return None
	return value.astimezone(system_zone()).replace(tzinfo=None)


def from_db(value) -> dt.datetime | None:
	"""Stored (naive, system timezone) datetime or string -> aware UTC."""
	if value in (None, ""):
		return None
	if isinstance(value, str):
		value = dt.datetime.fromisoformat(value)
	if isinstance(value, dt.date) and not isinstance(value, dt.datetime):
		value = dt.datetime.combine(value, dt.time())
	# An empty Datetime of a Single doctype can come back as 0001-01-01: that is "never set".
	if value.year < 1900:
		return None
	if value.tzinfo is None:
		value = value.replace(tzinfo=system_zone())
	return value.astimezone(UTC)


def to_iso(value: dt.datetime | None) -> str | None:
	"""Aware datetime for the desktop app: ISO 8601 in UTC."""
	return value.astimezone(UTC).isoformat() if value is not None else None


def to_user(value: dt.datetime | None) -> str | None:
	"""Aware datetime for the HRMS screens: system-timezone text, as Frappe sends datetimes."""
	if value is None:
		return None
	return value.astimezone(system_zone()).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")


def parse_time(value, field: str, required: bool = True) -> dt.datetime | None:
	"""An ISO 8601 timestamp with a timezone, from the desktop app, as aware UTC."""
	from hrms.monitoring.errors import InvalidData

	if value in (None, ""):
		if required:
			raise InvalidData(_("{0} is required.").format(field))
		return None
	try:
		parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
	except ValueError:
		raise InvalidData(_("{0} is not a valid timestamp.").format(field)) from None
	if parsed.tzinfo is None or parsed.utcoffset() is None:
		raise InvalidData(_("{0} must include a timezone.").format(field))
	return parsed.astimezone(UTC)


def settings():
	return frappe.get_cached_doc("Monitoring Settings")


def is_enabled() -> bool:
	return bool(frappe.db.get_single_value("Monitoring Settings", "enabled"))


def is_hr_user() -> bool:
	return bool(set(HR_ROLES) & set(frappe.get_roles()))


def require_hr():
	frappe.only_for(HR_ROLES)


def day_offset_minutes(day: dt.date) -> int:
	"""Offset that makes a report "day" run from the configured start hour in the site's timezone.

	The report engine counts days from midnight at a fixed UTC offset; moving that offset back by
	the start hour makes a day run from, say, noon to noon (a night shift's work day).
	"""
	moment = dt.datetime.combine(day, dt.time(12), system_zone())
	offset = int(moment.utcoffset().total_seconds() // 60)
	return offset - (settings().day_start_hour or 0) * 60


def upload_mode() -> str:
	"""Laptop Data Upload uses either "Upload Times" (the default) or "Upload Every"."""
	return "Upload Every" if settings().upload_mode == "Upload Every" else "Upload Times"


def upload_interval_seconds() -> int:
	"""Upload Every (seconds) when that mode is chosen; otherwise 0 (off)."""
	return int(settings().upload_interval_seconds or 0) if upload_mode() == "Upload Every" else 0


def last_upload_request(now: dt.datetime | None = None) -> dt.datetime | None:
	"""When laptops were last asked to send everything they saved, as aware UTC; None when never.

	That is the latest past moment of the Upload Times (each a time of day, site time zone) or of
	the last "Upload Now" click. A laptop uploads once for each moment it has not uploaded for yet,
	also after being switched off over it.
	"""
	from frappe.utils import get_time

	config = settings()
	zone = system_zone()
	now = now or utcnow()
	local_now = now.astimezone(zone)
	moments = []
	for row in config.upload_times if upload_mode() == "Upload Times" else []:
		if not row.upload_time:
			continue
		at = get_time(row.upload_time)
		moment = dt.datetime.combine(local_now.date(), at, zone)
		if moment > local_now:
			moment = dt.datetime.combine(local_now.date() - dt.timedelta(days=1), at, zone)
		moments.append(moment.astimezone(UTC))
	clicked = from_db(config.upload_now_requested_at)
	if clicked is not None and clicked <= now:
		moments.append(clicked)
	return max(moments) if moments else None


def drive_schedule_set() -> bool:
	"""Whether Monitoring Settings > Google Drive Upload holds screenshots on the server for a
	schedule (else each screenshot goes straight to Drive)."""
	config = settings()
	if config.drive_upload_mode == "Upload Every":
		return bool(config.drive_upload_interval_seconds)
	return any(row.upload_time for row in config.drive_upload_times)


def drive_upload_due(now: dt.datetime | None = None) -> dt.datetime | None:
	"""The moment up to which screenshots held on the server should be moved to Drive now (aware
	UTC), or None when nothing is due: an Upload Time or "Upload Now" passed since the last move,
	or "Upload Every" seconds went by since it."""
	from frappe.utils import get_time

	config = settings()
	now = now or utcnow()
	last = from_db(config.drive_upload_last_at)
	moments = []
	clicked = from_db(config.drive_upload_now_requested_at)
	if clicked is not None and clicked <= now:
		moments.append(clicked)
	if config.drive_upload_mode == "Upload Every":
		seconds = int(config.drive_upload_interval_seconds or 0)
		if seconds and (last is None or now - last >= dt.timedelta(seconds=seconds)):
			moments.append(now)
	else:
		zone = system_zone()
		local_now = now.astimezone(zone)
		for row in config.drive_upload_times:
			if not row.upload_time:
				continue
			at = get_time(row.upload_time)
			moment = dt.datetime.combine(local_now.date(), at, zone)
			if moment > local_now:
				moment = dt.datetime.combine(local_now.date() - dt.timedelta(days=1), at, zone)
			moments.append(moment.astimezone(UTC))
	due = max(moments) if moments else None
	if due is None or (last is not None and due <= last):
		return None
	return due


def screenshot_rule(employee: str) -> tuple[bool, int]:
	"""(screenshots on, interval seconds) for the employee: their own row, else the defaults."""
	config = settings()
	for rule in config.employee_rules:
		if rule.employee == employee:
			return bool(rule.screenshots_enabled), int(rule.screenshot_interval_seconds or 60)
	return bool(config.screenshots_enabled), int(config.screenshot_interval_seconds or 60)
