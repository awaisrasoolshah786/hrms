"""The desktop app's API, inside HRMS.

Employees sign in to the desktop app with their own HRMS user (email and password); the user must
be linked to an active Employee. Sign-in gives the laptop a device token, sent afterwards in the
X-Device-Token header (not Authorization: Frappe reads a bearer token as OAuth). Only the token's
SHA-256 is stored. Identity always comes from the token, never from the request body.

Every method is reached as /api/method/hrms.monitoring.device_api.<name>; Frappe wraps answers in
{"message": ...}. Errors use the HTTP status codes in hrms.monitoring.errors.
"""

import datetime as dt
import hashlib
import hmac
import io
import secrets
import uuid

import frappe
from frappe import _
from PIL import Image
from frappe.rate_limiter import rate_limit
from frappe.utils import cint, get_url
from frappe.utils.password import check_password, get_encryption_key

from hrms.monitoring.errors import (
	AlreadyUploaded,
	Conflict,
	Forbidden,
	InvalidData,
	NotFound,
	StorageUnavailable,
	Unauthorized,
)
from hrms.monitoring.storage import installer_published, read_installer, save_screenshot
from hrms.monitoring.utils import (
	ONLINE_WINDOW,
	from_db,
	last_upload_request,
	parse_time,
	screenshot_rule,
	settings,
	to_db,
	to_iso,
	upload_interval_seconds,
	utcnow,
)

TOKEN_PREFIX = "dvk_"
STATES = ("active", "idle", "break")
MAX_BATCH = 500
UPLOAD_TTL_SECONDS = 600
# Laptops spread an upload asked of all of them over this many seconds.
REQUEST_SPREAD_SECONDS = 60

DEVICE_FIELDS = [
	"name",
	"employee",
	"user",
	"machine_name",
	"is_active",
	"token_expires_at",
	"last_seen_at",
	"upload_requested_at",
]


# --- helpers -------------------------------------------------------------------------------


def _hash(token: str) -> str:
	return hashlib.sha256(token.encode()).hexdigest()


def _uuid(value, field: str) -> str:
	try:
		return str(uuid.UUID(str(value)))
	except (TypeError, ValueError):
		raise InvalidData(_("{0} must be a UUID.").format(field)) from None


def _employee_uuid(employee: str) -> str:
	"""The desktop app keeps ids as UUIDs; an HRMS Employee ID becomes a stable one."""
	return str(uuid.uuid5(uuid.NAMESPACE_URL, f"hrms-employee:{employee}"))


def _text(value, field: str, limit: int, required: bool = True) -> str | None:
	value = (str(value) if value is not None else "").strip()
	if not value:
		if required:
			raise InvalidData(_("{0} is required.").format(field))
		return None
	return value[:limit]


def _int(value, field: str, low: int = 0, high: int = 2_147_483_647) -> int:
	if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
		raise InvalidData(_("{0} must be a whole number from {1} to {2}.").format(field, low, high))
	return value


def _app_name(value) -> str:
	name = _text(value, "application_name", 255)
	if any(ord(c) < 32 for c in name) or any(c in name for c in ("/", "\\", ":")):
		raise InvalidData(_("Application display name required; paths and URLs are forbidden."))
	return name


def _employee_allowed(employee: str | None, user: str | None) -> bool:
	if not employee or frappe.db.get_value("Employee", employee, "status") != "Active":
		return False
	return not user or bool(frappe.db.get_value("User", user, "enabled"))


def _record_event(employee: str, event_type: str, at: dt.datetime, device: str | None, detail: str | None):
	frappe.get_doc(
		{
			"doctype": "Monitoring Event",
			"employee": employee,
			"device": device,
			"event_type": event_type,
			"occurred_at": to_db(at),
			"detail": (detail or "")[:140] or None,
		}
	).insert(ignore_permissions=True)


def _device(for_update: bool = False) -> frappe._dict:
	"""The signed-in device of this request, from the X-Device-Token header."""
	token = frappe.get_request_header("X-Device-Token") or ""
	if not token.startswith(TOKEN_PREFIX) or len(token) > 200:
		raise Unauthorized(_("Sign in to the desktop app again."))
	device = frappe.db.get_value(
		"Monitoring Device", {"token_hash": _hash(token)}, DEVICE_FIELDS, as_dict=True, for_update=for_update
	)
	if device is None or not device.is_active:
		raise Unauthorized(_("Sign in to the desktop app again."))
	expires = from_db(device.token_expires_at)
	if expires is not None and expires <= utcnow():
		raise Unauthorized(_("Sign in to the desktop app again."))
	if not settings().enabled or not _employee_allowed(device.employee, device.user):
		raise Forbidden(_("Monitoring is turned off for this account."))
	return device


def _owned_session(device, session_uid, for_update: bool = True) -> frappe._dict:
	session_uid = _uuid(session_uid, "session_uid")
	row = frappe.db.get_value(
		"Monitoring Work Session",
		session_uid,
		["name", "employee", "device", "started_at", "ended_at", "active_seconds", "idle_seconds"],
		as_dict=True,
		for_update=for_update,
	)
	if row is None:
		raise NotFound(_("Unknown work session."))
	if row.device != device.name or row.employee != device.employee:
		raise Conflict(_("This work session belongs to another device."))
	return row


def _inside(session, value: dt.datetime):
	if value < from_db(session.started_at) or (session.ended_at and value > from_db(session.ended_at)):
		raise InvalidData(_("Timestamp outside work session boundaries."))


def _session_body(row) -> dict:
	return {
		"id": row.name,
		"session_uid": row.name,
		"started_at": to_iso(from_db(row.started_at)),
		"ended_at": to_iso(from_db(row.ended_at)),
		"active_seconds": cint(row.active_seconds),
		"idle_seconds": cint(row.idle_seconds),
		"status": "ended" if row.ended_at else "active",
	}


def _company() -> str | None:
	return frappe.defaults.get_global_default("company")


# --- request limits ------------------------------------------------------------------------
# A whole office reaches HRMS from one public address (and through ngrok / Docker everyone can
# look like the same address), so limits counted per IP address would be shared by every
# employee: at 9 o'clock half the office would get "too many requests". Limits are therefore
# counted per account (sign-in) or per laptop (everything else), with only a wide per-address
# guard left against a flood.

OFFICE_WIDE_LIMIT = 1000  # requests per 5 minutes from one address, for the whole office


def _limit(action: str, identity: str, limit: int, seconds: int = 300):
	"""Counts one request of `action` for `identity` (a laptop or an email address)."""
	key = frappe.cache.make_key(f"rl:hrms.monitoring.{action}:{identity}:{seconds}")
	frappe.cache.set(key, 0, ex=seconds, nx=True)  # nosemgrep: frappe-cache-breaks-multitenancy
	if frappe.cache.incrby(key, 1) > limit:
		raise frappe.TooManyRequestsError(_("Too many attempts. Please wait a few minutes and try again."))


# --- sign-in -------------------------------------------------------------------------------


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=OFFICE_WIDE_LIMIT, seconds=300)
@rate_limit(key="email", limit=10, seconds=300, ip_based=False)  # wrong passwords, per account
def login(
	email: str | None = None,
	password: str | None = None,
	device_uid: str | None = None,
	machine_name: str | None = None,
	operating_system: str | None = None,
	app_version: str | None = None,
):
	"""Sign in with the employee's HRMS user; returns the device token once."""
	email = _text(email, "email", 140)
	password = str(password or "")
	device_uid = _uuid(device_uid, "device_uid")
	machine_name = _text(machine_name, "machine_name", 140)
	operating_system = _text(operating_system, "operating_system", 140, required=False)
	app_version = _text(app_version, "app_version", 50, required=False)

	user = frappe.db.get_value("User", {"email": email}, "name") or (
		email if frappe.db.exists("User", email) else None
	)
	if not user or user in ("Guest", "Administrator") or not password:
		raise Unauthorized(_("Incorrect email or password."))
	try:
		check_password(user, password)
	except frappe.AuthenticationError:
		raise Unauthorized(_("Incorrect email or password.")) from None
	frappe.clear_messages()

	if not settings().enabled:
		raise Forbidden(_("Employee Monitoring is turned off in HRMS."))
	employee = frappe.db.get_value(
		"Employee", {"user_id": user, "status": "Active"}, ["name", "employee_name"], as_dict=True
	)
	if employee is None:
		raise Forbidden(_("This account is not linked to an active employee in HRMS."))

	now = utcnow()
	device = frappe.db.get_value("Monitoring Device", device_uid, DEVICE_FIELDS, as_dict=True, for_update=True)
	if device is not None and device.employee != employee.name and device.is_active:
		expires = from_db(device.token_expires_at)
		if expires is None or expires > now:
			# Never silently move a laptop to another account: its owner signs out first.
			raise Conflict(_("This computer is signed in to another account."))

	token = TOKEN_PREFIX + secrets.token_urlsafe(32)
	days = cint(settings().device_token_days)
	values = {
		"employee": employee.name,
		"employee_name": employee.employee_name,
		"user": user,
		"machine_name": machine_name,
		"operating_system": operating_system,
		"app_version": app_version,
		"is_active": 1,
		"last_seen_at": to_db(now),
		"token_hash": _hash(token),
		"token_expires_at": to_db(now + dt.timedelta(days=days)) if days > 0 else None,
	}
	if device is None:
		frappe.get_doc(
			{"doctype": "Monitoring Device", "device_uid": device_uid, "first_seen_at": to_db(now), **values}
		).insert(ignore_permissions=True)
	else:
		frappe.db.set_value("Monitoring Device", device_uid, values, update_modified=False)
	_record_event(employee.name, "signed_in", now, device_uid, machine_name)

	return {
		"device_id": device_uid,
		"device_uid": device_uid,
		"employee_id": _employee_uuid(employee.name),
		"device_token": token,
		"status": "active",
		"company_name": _company(),
		"company_host": frappe.local.site,
	}


@frappe.whitelist(allow_guest=True, methods=["GET"])
def me():
	device = _device()
	return {
		"device_id": device.name,
		"device_uid": device.name,
		"employee_id": _employee_uuid(device.employee),
		"employee_code": device.employee,
		"employee_display_name": frappe.db.get_value("Employee", device.employee, "employee_name"),
		"device_active": bool(device.is_active),
		"company_name": _company(),
		"company_domain": frappe.local.site,
	}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=OFFICE_WIDE_LIMIT, seconds=300)
def logout(admin_password: str | None = None):
	"""Signs this laptop out; needs the Desktop Sign-out Password from Monitoring Settings."""
	device = _device(for_update=True)
	_limit("logout", device.name, 10)  # password guesses, per laptop
	expected = settings().get_password("signout_password", raise_exception=False) or ""
	given = str(admin_password or "")
	if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
		raise Forbidden(_("Invalid administrator password."))
	frappe.db.set_value(
		"Monitoring Device",
		device.name,
		{"is_active": 0, "token_hash": None, "token_expires_at": None},
		update_modified=False,
	)
	_record_event(device.employee, "signed_out", utcnow(), device.name, device.machine_name)
	return {"status": "signed_out"}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def heartbeat(app_version: str | None = None, monitoring_state: str | None = None, session_uid: str | None = None, client_timestamp: str | None = None):
	device = _device(for_update=True)
	now = utcnow()
	state = monitoring_state if monitoring_state in STATES else None

	# Silent longer than the online window: it was offline in between.
	previous = from_db(device.last_seen_at)
	if previous is not None and now - previous > ONLINE_WINDOW:
		_record_event(device.employee, "went_offline", previous, device.name, device.machine_name)
		_record_event(device.employee, "came_online", now, device.name, device.machine_name)

	values = {"last_seen_at": to_db(now), "last_activity_state": state}
	if app_version:
		values["app_version"] = _text(app_version, "app_version", 50)
	frappe.db.set_value("Monitoring Device", device.name, values, update_modified=False)

	from hrms.monitoring.attendance import current_attendance

	screenshots_enabled, interval = screenshot_rule(device.employee)
	# The latest upload moment: for every laptop (Upload Times, "Upload Now"), spread over a minute
	# so they do not all arrive at once; or for this employee only (HR's per-employee button),
	# sent at once.
	requested, spread = last_upload_request(now), REQUEST_SPREAD_SECONDS
	own = from_db(device.upload_requested_at)
	if own is not None and own <= now and (requested is None or own > requested):
		requested, spread = own, 0
	return {
		# Check In / Check Out from anywhere (website, HR, this app): the app follows it.
		**current_attendance(device.employee),
		"status": "ok",
		"server_time": to_iso(now),
		"device_active": True,
		"work_session_active": bool(
			frappe.db.exists("Monitoring Work Session", {"device": device.name, "ended_at": ["is", "not set"]})
		),
		"screenshot_interval_seconds": interval,
		"screenshots_enabled": screenshots_enabled,
		# When the laptop sends the data it saved (Monitoring Settings > Laptop Data Upload):
		# once for each Upload Time / "Upload Now" moment, and every N seconds while working.
		"upload_requested_at": to_iso(requested),
		"upload_request_spread_seconds": spread,
		"upload_interval_seconds": upload_interval_seconds(),
	}


# --- attendance ----------------------------------------------------------------------------


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=OFFICE_WIDE_LIMIT, seconds=300)
def attendance_event(
	event_uid: str | None = None,
	log_type: str | None = None,
	occurred_at: str | None = None,
	sent_at: str | None = None,
	elapsed_seconds: float | None = None,
	employee: str | None = None,
):
	"""One Check In / Check Out press, sent at once or later from the desktop's offline queue.

	The press time is worked out on HRMS's clock (hrms.monitoring.attendance.press_time). The same
	event_uid sent again returns the first answer, so the desktop may resend freely.
	"""
	from hrms.monitoring.attendance import press_time, record_press

	device = _device(for_update=True)
	_limit("attendance_event", device.name, 60)
	event_uid = _uuid(event_uid, "event_uid")
	done = frappe.db.get_value("Monitoring Event", event_uid, ["event_type", "detail"], as_dict=True)
	if done:
		return {"event_uid": event_uid, "checkin": done.detail, "duplicate": True}
	if employee and employee != device.employee:
		# Pressed under another account on this laptop, sent after the sign-in changed.
		raise Conflict(_("This check-in belongs to another employee."))
	if log_type not in ("IN", "OUT"):
		raise InvalidData(_("log_type must be IN or OUT."))
	occurred = parse_time(occurred_at, "occurred_at")
	sent = parse_time(sent_at, "sent_at", required=False)
	if sent is not None and occurred > sent + dt.timedelta(seconds=5):
		raise InvalidData(_("occurred_at cannot be after sent_at."))
	if elapsed_seconds is not None:
		try:
			elapsed_seconds = float(elapsed_seconds)
		except (TypeError, ValueError):
			raise InvalidData(_("elapsed_seconds must be a number.")) from None
		if elapsed_seconds < 0:
			raise InvalidData(_("elapsed_seconds cannot be negative."))

	at = press_time(occurred, sent, elapsed_seconds)
	sent_later = utcnow() - at > dt.timedelta(minutes=2)
	result = record_press(device, log_type, at, sent_later)
	frappe.get_doc(
		{
			"doctype": "Monitoring Event",
			"employee": device.employee,
			"device": device.name,
			"event_type": "checked_in" if log_type == "IN" else "checked_out",
			"occurred_at": to_db(at),
			"detail": result["name"],
		}
	).insert(ignore_permissions=True, set_name=event_uid)
	return {"event_uid": event_uid, "checkin": result["name"], "attendance": result["attendance"], "time": to_iso(at)}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=OFFICE_WIDE_LIMIT, seconds=300)
def check_in(log_type: str | None = None):
	"""Check In / Check Out at HRMS's time, from desktop app versions without the offline queue."""
	from hrms.monitoring.attendance import record_press

	device = _device(for_update=True)
	_limit("check_in", device.name, 30)
	if log_type not in ("IN", "OUT"):
		raise InvalidData(_("log_type must be IN or OUT."))
	at = utcnow().replace(microsecond=0)
	result = record_press(device, log_type, at, sent_later=False)
	return {"name": result["name"], "log_type": log_type, "time": to_iso(at)}


# --- work sessions -------------------------------------------------------------------------


@frappe.whitelist(allow_guest=True, methods=["POST"])
def start_session(session_uid: str | None = None, started_at: str | None = None):
	"""Idempotent: the same session_uid resumes; a new one ends any other open session here."""
	device = _device(for_update=True)
	session_uid = _uuid(session_uid, "session_uid")
	started = parse_time(started_at, "started_at")
	if frappe.db.exists("Monitoring Work Session", session_uid):
		return _session_body(_owned_session(device, session_uid))

	for stale in frappe.get_all(
		"Monitoring Work Session",
		filters={"device": device.name, "ended_at": ["is", "not set"]},
		pluck="name",
	):  # the device row is locked by _device(for_update=True): starts on it are serialized
		frappe.db.set_value("Monitoring Work Session", stale, "ended_at", to_db(started), update_modified=False)

	doc = frappe.get_doc(
		{
			"doctype": "Monitoring Work Session",
			"session_uid": session_uid,
			"employee": device.employee,
			"device": device.name,
			"started_at": to_db(started),
		}
	).insert(ignore_permissions=True)
	return _session_body(doc)


@frappe.whitelist(allow_guest=True, methods=["GET"])
def current_session():
	device = _device()
	rows = frappe.get_all(
		"Monitoring Work Session",
		filters={"device": device.name, "ended_at": ["is", "not set"]},
		fields=["name", "started_at", "ended_at", "active_seconds", "idle_seconds"],
		order_by="started_at desc",
		limit=1,
	)
	return {"active": bool(rows), "session": _session_body(rows[0]) if rows else None}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def end_session(session_uid: str | None = None, ended_at: str | None = None, active_seconds: int | None = None, idle_seconds: int | None = None):
	device = _device()
	row = _owned_session(device, session_uid)
	if row.ended_at:
		return _session_body(row)
	ended = parse_time(ended_at, "ended_at", required=False) or utcnow()
	if ended < from_db(row.started_at):
		raise InvalidData(_("ended_at cannot be before started_at."))
	values = {"ended_at": to_db(ended)}
	if active_seconds is not None:
		values["active_seconds"] = _int(active_seconds, "active_seconds")
	if idle_seconds is not None:
		values["idle_seconds"] = _int(idle_seconds, "idle_seconds")
	frappe.db.set_value("Monitoring Work Session", row.name, values, update_modified=False)
	row.update(values)
	return _session_body(row)


# --- monitoring batches --------------------------------------------------------------------


def _batch(items, field: str) -> list:
	if not isinstance(items, list) or not 1 <= len(items) <= MAX_BATCH:
		raise InvalidData(_("{0} must list 1 to {1} items.").format(field, MAX_BATCH))
	if not all(isinstance(item, dict) for item in items):
		raise InvalidData(_("{0} must list objects.").format(field))
	return items


def _new_row_values(doctype_fields: list, values: dict) -> tuple:
	now = frappe.utils.now_datetime()
	base = {"creation": now, "modified": now, "owner": "Guest", "modified_by": "Guest", "docstatus": 0}
	return tuple({**base, **values}[field] for field in doctype_fields)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def activity_batch(session_uid: str | None = None, events: list | None = None):
	"""Active / idle / break changes; the whole batch is accepted or rejected."""
	device = _device()
	session = _owned_session(device, session_uid)
	parsed = []
	for item in _batch(events, "events"):
		captured = parse_time(item.get("captured_at"), "captured_at")
		_inside(session, captured)
		state = item.get("state")
		if state not in STATES:
			raise InvalidData(_("state must be active, idle or break."))
		parsed.append(
			(_uuid(item.get("event_uid"), "event_uid"), captured, state, _int(item.get("idle_seconds"), "idle_seconds"))
		)

	existing = {
		row.name: row
		for row in frappe.get_all(
			"Monitoring Activity",
			filters={"name": ["in", [p[0] for p in parsed]]},
			fields=["name", "work_session", "captured_at", "state", "idle_seconds"],
		)
	}
	accepted = duplicates = 0
	fields = [
		"name",
		"event_uid",
		"work_session",
		"employee",
		"employee_name",
		"captured_at",
		"state",
		"idle_seconds",
		"creation",
		"modified",
		"owner",
		"modified_by",
		"docstatus",
	]
	employee_name = frappe.db.get_value("Employee", device.employee, "employee_name")
	new_rows, seen = [], {}
	for event_uid, captured, state, idle in parsed:
		row = existing.get(event_uid)
		if row is not None:
			if (row.work_session, from_db(row.captured_at), row.state, cint(row.idle_seconds)) != (
				session.name,
				captured,
				state,
				idle,
			):
				raise Conflict(_("Conflicting event_uid; batch rejected."))
			duplicates += 1
			continue
		if event_uid in seen:
			if seen[event_uid] != (captured, state, idle):
				raise Conflict(_("Conflicting event_uid; batch rejected."))
			duplicates += 1
			continue
		seen[event_uid] = (captured, state, idle)
		new_rows.append(
			_new_row_values(
				fields,
				{
					"name": event_uid,
					"event_uid": event_uid,
					"work_session": session.name,
					"employee": device.employee,
					"employee_name": employee_name,
					"captured_at": to_db(captured),
					"state": state,
					"idle_seconds": idle,
				},
			)
		)
		accepted += 1
	if new_rows:
		frappe.db.bulk_insert("Monitoring Activity", fields, new_rows)
	return {"accepted": accepted, "duplicates": duplicates, "rejected": 0}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def applications_batch(session_uid: str | None = None, applications: list | None = None):
	"""Per-session application totals; the desktop resends growing totals, kept as the maximum."""
	device = _device()
	session = _owned_session(device, session_uid)
	merged: dict[str, list] = {}
	for item in _batch(applications, "applications"):
		name = _app_name(item.get("application_name"))
		first = parse_time(item.get("first_seen_at"), "first_seen_at")
		last = parse_time(item.get("last_seen_at"), "last_seen_at")
		if last < first:
			raise InvalidData(_("last_seen_at must not precede first_seen_at."))
		_inside(session, first)
		_inside(session, last)
		seconds = _int(item.get("duration_seconds"), "duration_seconds")
		if name in merged:
			old = merged[name]
			merged[name] = [min(old[0], first), max(old[1], last), max(old[2], seconds), old[3] + 1]
		else:
			merged[name] = [first, last, seconds, 1]

	existing = {
		row.application_name: row
		for row in frappe.get_all(
			"Monitoring App Usage",
			filters={"work_session": session.name, "application_name": ["in", list(merged)]},
			fields=["name", "application_name", "first_seen_at", "last_seen_at", "duration_seconds"],
		)  # the session row is locked by _owned_session: batches on it are serialized
	}
	accepted = duplicates = 0
	employee_name = frappe.db.get_value("Employee", device.employee, "employee_name")
	for name, (first, last, seconds, count) in merged.items():
		duplicates += count - 1
		row = existing.get(name)
		if row is None:
			frappe.get_doc(
				{
					"doctype": "Monitoring App Usage",
					"work_session": session.name,
					"employee": device.employee,
					"employee_name": employee_name,
					"application_name": name,
					"first_seen_at": to_db(first),
					"last_seen_at": to_db(last),
					"duration_seconds": seconds,
				}
			).insert(ignore_permissions=True)
			accepted += 1
			continue
		old = (from_db(row.first_seen_at), from_db(row.last_seen_at), cint(row.duration_seconds))
		new = (min(old[0], first), max(old[1], last), max(old[2], seconds))
		if new == old:
			duplicates += 1
		else:
			frappe.db.set_value(
				"Monitoring App Usage",
				row.name,
				{"first_seen_at": to_db(new[0]), "last_seen_at": to_db(new[1]), "duration_seconds": new[2]},
				update_modified=False,
			)
			accepted += 1
	return {"accepted": accepted, "duplicates": duplicates, "rejected": 0}


# --- screenshots ---------------------------------------------------------------------------


def _upload_signature(screenshot_uid: str, expires: int) -> str:
	key = (get_encryption_key() or frappe.local.site).encode()
	return hmac.new(key, f"monitoring-upload:{screenshot_uid}:{expires}".encode(), hashlib.sha256).hexdigest()


def _upload_instructions(row) -> dict:
	expires = int(utcnow().timestamp()) + UPLOAD_TTL_SECONDS
	url = get_url(
		f"/api/method/hrms.monitoring.device_api.upload_screenshot?screenshot_uid={row.name}"
	)
	return {
		"screenshot_uid": row.name,
		"upload_status": "pending",
		"upload_url": url,
		"required_headers": {
			"Content-Type": "image/jpeg",
			"Content-Length": str(cint(row.file_size_bytes)),
			"If-None-Match": "*",
			"X-Upload-Token": f"{expires}.{_upload_signature(row.name, expires)}",
		},
		"expires_at": to_iso(dt.datetime.fromtimestamp(expires, dt.timezone.utc)),
	}


SHOT_FIELDS = [
	"name",
	"employee",
	"device",
	"work_session",
	"captured_at",
	"activity_state",
	"application_name",
	"file_size_bytes",
	"width",
	"height",
	"upload_status",
	"uploaded_at",
	"drive_file_id",
	"file_url",
]


@frappe.whitelist(allow_guest=True, methods=["POST"])
def prepare_screenshot(
	screenshot_uid: str | None = None,
	session_uid: str | None = None,
	captured_at: str | None = None,
	activity_state: str | None = None,
	application_name: str | None = None,
	file_size_bytes: int | None = None,
	width: int | None = None,
	height: int | None = None,
	content_type: str | None = None,
):
	device = _device()
	screenshot_uid = _uuid(screenshot_uid, "screenshot_uid")
	captured = parse_time(captured_at, "captured_at")
	if activity_state not in STATES:
		raise InvalidData(_("activity_state must be active, idle or break."))
	if content_type != "image/jpeg":
		raise InvalidData(_("Only image/jpeg screenshots are accepted."))
	size = _int(file_size_bytes, "file_size_bytes", 1, 100 * 1024 * 1024)
	if size > cint(settings().screenshot_max_mb or 10) * 1024 * 1024:
		raise InvalidData(_("Screenshot exceeds maximum size."))
	values = {
		"captured_at": captured,
		"activity_state": activity_state,
		"application_name": _app_name(application_name),
		"file_size_bytes": size,
		"width": _int(width, "width", 1, 32768),
		"height": _int(height, "height", 1, 32768),
	}
	session = None
	if session_uid:
		session = _owned_session(device, session_uid)
		_inside(session, captured)

	row = frappe.db.get_value("Monitoring Screenshot", screenshot_uid, SHOT_FIELDS, as_dict=True, for_update=True)
	if row is not None:
		if row.employee != device.employee or row.device != device.name:
			raise Conflict(_("Screenshot ownership conflict."))
		stored = {**{k: row[k] for k in values}, "captured_at": from_db(row.captured_at)}
		if row.work_session != (session.name if session else None) or stored != values:
			raise Conflict(_("Conflicting screenshot metadata."))
		if row.upload_status == "uploaded":
			return {"screenshot_uid": row.name, "upload_status": "uploaded", "required_headers": {}}
		return _upload_instructions(row)

	doc = frappe.get_doc(
		{
			"doctype": "Monitoring Screenshot",
			"screenshot_uid": screenshot_uid,
			"employee": device.employee,
			"device": device.name,
			"work_session": session.name if session else None,
			**values,
			"captured_at": to_db(captured),
			"upload_status": "pending",
		}
	).insert(ignore_permissions=True)
	return _upload_instructions(doc)


def _is_jpeg(content: bytes) -> bool:
	if not content.startswith(b"\xff\xd8\xff"):
		return False
	try:
		with Image.open(io.BytesIO(content)) as image:
			image.verify()
			return image.format == "JPEG"
	except Exception:
		return False


@frappe.whitelist(allow_guest=True, methods=["PUT"])
def upload_screenshot(screenshot_uid: str | None = None):
	"""The JPEG itself, authorized by the short-lived X-Upload-Token from prepare_screenshot."""
	screenshot_uid = _uuid(screenshot_uid, "screenshot_uid")
	token = frappe.get_request_header("X-Upload-Token") or ""
	expires, _sep, signature = token.partition(".")
	if (
		not expires.isdigit()
		or int(expires) < utcnow().timestamp()
		or not hmac.compare_digest(signature, _upload_signature(screenshot_uid, int(expires)))
	):
		raise Forbidden(_("The upload link has expired."))

	shot = frappe.get_doc("Monitoring Screenshot", screenshot_uid)
	if not _employee_allowed(shot.employee, None):
		raise Forbidden(_("Screenshot account is unavailable."))
	if shot.drive_file_id or shot.file_url:
		raise AlreadyUploaded(_("This screenshot was already uploaded."))
	content = frappe.request.get_data()
	if len(content) != cint(shot.file_size_bytes) or not _is_jpeg(content):
		raise InvalidData(_("The upload is not the announced JPEG."))
	stored = save_screenshot(shot, content)
	frappe.db.set_value("Monitoring Screenshot", shot.name, stored, update_modified=False)
	return {"screenshot_uid": shot.name}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def confirm_screenshot(screenshot_uid: str | None = None):
	device = _device()
	screenshot_uid = _uuid(screenshot_uid, "screenshot_uid")
	row = frappe.db.get_value("Monitoring Screenshot", screenshot_uid, SHOT_FIELDS, as_dict=True, for_update=True)
	if row is None:
		raise NotFound(_("Unknown screenshot."))
	if row.employee != device.employee or row.device != device.name:
		raise Conflict(_("Screenshot ownership conflict."))
	if row.upload_status != "uploaded":
		if not (row.drive_file_id or row.file_url):
			raise StorageUnavailable(_("Uploaded image not received yet; upload again."))
		row.uploaded_at = to_db(utcnow())
		frappe.db.set_value(
			"Monitoring Screenshot",
			row.name,
			{"upload_status": "uploaded", "uploaded_at": row.uploaded_at},
			update_modified=False,
		)
	return {
		"screenshot_uid": row.name,
		"upload_status": "uploaded",
		"uploaded_at": to_iso(from_db(row.uploaded_at)),
	}


# --- app update ----------------------------------------------------------------------------


@frappe.whitelist(allow_guest=True, methods=["GET"])
def app_update():
	_device()
	config = settings()
	if not installer_published():
		raise NotFound(_("No desktop app update is published."))
	return {
		"version": config.desktop_app_version,
		"file_name": config.desktop_installer_name,
		"size": cint(config.desktop_installer_size),
		"sha256": config.desktop_installer_sha256,
	}


@frappe.whitelist(allow_guest=True, methods=["GET"])
def app_update_download():
	_device()
	send_installer()


def send_installer():
	"""The published installer as a download (from Google Drive or the HRMS file)."""
	if not installer_published():
		raise NotFound(_("No desktop app is published."))
	config = settings()
	frappe.local.response.update(
		{
			"type": "download",
			"filename": config.desktop_installer_name or f"Inflixer-Tracker-Setup-{config.desktop_app_version}.exe",
			"filecontent": read_installer(),
			"content_type": "application/octet-stream",
		}
	)
