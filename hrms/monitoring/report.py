"""Employee work reports: day / week / month, or a custom range of days.

Active and idle time come from the activity timeline. The desktop sends an event whenever the
state changes (active / idle / break), starting at session start, so each event's state lasts
until the next event, or until the session ends. For a session that is still open, it lasts
until the device was last seen (never past "now").

Time while the device was offline (a "went offline" -> "came online" gap) is not counted when
the gap is longer than OFFLINE_GAP_MIN and no activity event or screenshot was recorded inside
it: the desktop keeps tracking offline and uploads later, so a gap that has them is real work.

Application time is stored per session as a total. When a session spans several days, it is
split across them in proportion to how much of the application's first..last use falls in each.

Everything here works in aware UTC; callers convert for display (utils.to_user).
"""

import datetime as dt
from bisect import bisect_right
from collections import defaultdict

import frappe

from hrms.monitoring.utils import ONLINE_WINDOW, UTC, from_db, to_db, utcnow

MAX_SESSIONS_LISTED = 100
MAX_TIMELINE_EVENTS = 500
MAX_INTERVALS = 2000
MAX_CUSTOM_RANGE_DAYS = 366
OFFLINE_GAP_MIN = dt.timedelta(minutes=10)
PERIODS = ("day", "week", "month", "custom")
_TIMELINE_ORDER = {
	"signed_in": 0,
	"came_online": 0,
	"session_started": 0,
	"session_ended": 2,
	"went_offline": 2,
	"signed_out": 2,
}
FAR_FUTURE = dt.datetime.max.replace(tzinfo=UTC)


def period_days(period: str, anchor: dt.date) -> tuple[dt.date, dt.date]:
	"""First and last day (inclusive) of the period containing `anchor`. Weeks start Monday."""
	if period == "day":
		return anchor, anchor
	if period == "week":
		start = anchor - dt.timedelta(days=anchor.weekday())
		return start, start + dt.timedelta(days=6)
	start = anchor.replace(day=1)
	next_month = (start + dt.timedelta(days=32)).replace(day=1)
	return start, next_month - dt.timedelta(days=1)


def _overlap(a0, a1, b0, b1) -> float:
	return max(0.0, (min(a1, b1) - max(a0, b0)).total_seconds())


def _has_time_between(times: list, start, end) -> bool:
	index = bisect_right(times, start)
	return index < len(times) and times[index] < end


def _subtract(start, end, gaps):
	"""The parts of [start, end) outside the (sorted, non-overlapping) gaps."""
	for gap_start, gap_end in gaps:
		if gap_end <= start or gap_start >= end:
			continue
		if gap_start > start:
			yield start, gap_start
		start = max(start, gap_end)
		if start >= end:
			return
	if start < end:
		yield start, end


def live_status(device, now: dt.datetime) -> str:
	"""active / idle / break while the laptop checks in; off_shift when it does with no state; else offline."""
	if not device or not device.get("is_active"):
		return "offline"
	last_seen = from_db(device.get("last_seen_at"))
	if last_seen is None or now - last_seen > ONLINE_WINDOW:
		return "offline"
	return device.get("last_activity_state") if device.get("last_activity_state") in (
		"active",
		"idle",
		"break",
	) else "off_shift"


def latest_devices(employees: list[str]) -> dict:
	"""Each employee's most recently seen laptop."""
	latest = {}
	if not employees:
		return latest
	for device in frappe.get_all(
		"Monitoring Device",
		filters={"employee": ["in", employees]},
		fields=["name", "employee", "machine_name", "is_active", "last_seen_at", "last_activity_state"],
		order_by="last_seen_at asc",
	):
		latest[device.employee] = device  # ascending: the newest one wins
	return latest


def build_many(
	employees: list[str],
	period: str,
	local_date: dt.date,
	tz_offset_minutes: int,
	end_date: dt.date | None = None,
	include_timeline: bool = True,
	now: dt.datetime | None = None,
) -> dict:
	"""Reports keyed by employee ID; the caller has checked the user may see them."""
	now = now or utcnow()
	tz = dt.timezone(dt.timedelta(minutes=tz_offset_minutes))
	if period == "custom":
		first_day, last_day = local_date, end_date
	else:
		first_day, last_day = period_days(period, local_date)
	day_list = [first_day + dt.timedelta(days=i) for i in range((last_day - first_day).days + 1)]
	day_bounds = []
	for day in day_list:
		start = dt.datetime.combine(day, dt.time.min, tz)
		day_bounds.append((day, start.astimezone(UTC), (start + dt.timedelta(days=1)).astimezone(UTC)))
	period_start, period_end = day_bounds[0][1], day_bounds[-1][2]
	if not employees:
		return {}

	sessions_by_employee = defaultdict(list)
	for row in frappe.get_all(
		"Monitoring Work Session",
		filters=[
			["employee", "in", employees],
			["started_at", "<", to_db(period_end)],
		],
		or_filters=[["ended_at", "is", "not set"], ["ended_at", ">", to_db(period_start)]],
		fields=["name", "employee", "device", "started_at", "ended_at"],
		order_by="started_at asc",
	):
		row.started_at, row.ended_at = from_db(row.started_at), from_db(row.ended_at)
		sessions_by_employee[row.employee].append(row)
	all_sessions = [s for rows in sessions_by_employee.values() for s in rows]
	session_ids = [s.name for s in all_sessions]
	devices = {}
	if all_sessions:
		for device in frappe.get_all(
			"Monitoring Device",
			filters={"name": ["in", list({s.device for s in all_sessions})]},
			fields=["name", "machine_name", "is_active", "last_seen_at", "last_activity_state"],
		):
			devices[device.name] = device

	events = defaultdict(list)
	usage_by_session = defaultdict(list)
	if session_ids:
		for row in frappe.get_all(
			"Monitoring Activity",
			filters={"work_session": ["in", session_ids]},
			fields=["work_session", "captured_at", "state"],
			order_by="captured_at asc",
		):
			row.captured_at = from_db(row.captured_at)
			events[row.work_session].append(row)
		for row in frappe.get_all(
			"Monitoring App Usage",
			filters={"work_session": ["in", session_ids]},
			fields=["work_session", "application_name", "first_seen_at", "last_seen_at", "duration_seconds"],
		):
			row.first_seen_at, row.last_seen_at = from_db(row.first_seen_at), from_db(row.last_seen_at)
			usage_by_session[row.work_session].append(row)

	account_events = defaultdict(list)
	if include_timeline:
		for row in frappe.get_all(
			"Monitoring Event",
			filters=[
				["employee", "in", employees],
				["occurred_at", ">=", to_db(period_start)],
				["occurred_at", "<", to_db(period_end)],
			],
			fields=["employee", "event_type", "occurred_at", "detail"],
		):
			row.occurred_at = from_db(row.occurred_at)
			account_events[row.employee].append(row)

	gaps = _offline_gaps(devices)
	shot_times = _screenshot_times(session_ids, gaps)
	reports = {}
	for employee in employees:
		sessions = sessions_by_employee.get(employee, [])
		reports[employee] = _compute(
			sessions,
			devices,
			events,
			gaps,
			shot_times,
			[usage for s in sessions for usage in usage_by_session.get(s.name, [])],
			account_events.get(employee, []) if include_timeline else None,
			period,
			first_day,
			last_day,
			day_list,
			day_bounds,
			period_start,
			period_end,
			now,
		)
	return reports


def _compute(
	sessions,
	devices,
	events,
	offline_gaps,
	screenshot_times,
	usages,
	account_events,
	period,
	first_day,
	last_day,
	day_list,
	day_bounds,
	period_start,
	period_end,
	now,
) -> dict:
	per_day = {kind: defaultdict(float) for kind in ("active", "idle", "break")}
	first_activity = last_activity = None
	session_rows, intervals = [], []
	untracked_by_session, windows = {}, {}

	for session in sessions:
		device = devices.get(session.device)
		timeline = events.get(session.name, [])
		session_end = _session_end(session, device, timeline, now)
		last_seen = from_db(device.last_seen_at) if device else None
		device_online = last_seen is not None and now - last_seen <= ONLINE_WINDOW
		sample_times = [e.captured_at for e in timeline]
		evidence = sorted(sample_times + screenshot_times.get(session.name, []))
		untracked = [
			(start, end)
			for start, end in offline_gaps.get(session.device, [])
			if not _has_time_between(evidence, start, end)
		]
		untracked_by_session[session.name] = untracked
		windows[session.name] = (
			sample_times[0] if sample_times else session.started_at,
			session.ended_at or FAR_FUTURE,
		)
		active = idle = 0.0
		machine = device.machine_name if device else None

		for index, event in enumerate(timeline):
			start = event.captured_at
			end = timeline[index + 1].captured_at if index + 1 < len(timeline) else session_end
			if end <= start:
				continue
			state = event.state
			for seg_start, seg_end in _subtract(start, end, untracked):
				overlap = _overlap(seg_start, seg_end, period_start, period_end)
				closed = seg_end < end or index + 1 < len(timeline) or session.ended_at
				if overlap > 0:
					intervals.append(
						{
							"started_at": max(seg_start, period_start),
							"ended_at": min(seg_end, period_end),
							"state": state,
							"duration_seconds": round(overlap),
							"ongoing": bool(not closed and device_online and seg_end <= period_end),
							"machine_name": machine,
						}
					)
				for day, day_start, day_end in day_bounds:
					seconds = _overlap(seg_start, seg_end, day_start, day_end)
					if seconds <= 0:
						continue
					if state == "active":
						per_day["active"][day] += seconds
						active += seconds
						clipped_start, clipped_end = max(seg_start, day_start), min(seg_end, day_end)
						first_activity = min(first_activity or clipped_start, clipped_start)
						last_activity = max(last_activity or clipped_end, clipped_end)
					elif state == "break":
						per_day["break"][day] += seconds
					else:
						per_day["idle"][day] += seconds
						idle += seconds

		if active + idle > 0:
			session_rows.append(
				{
					"started_at": session.started_at,
					"ended_at": session.ended_at,
					"active_seconds": round(active),
					"idle_seconds": round(idle),
					"machine_name": machine,
				}
			)

	return {
		"period": period,
		"start_date": first_day,
		"end_date": last_day,
		"active_seconds": round(sum(per_day["active"].values())),
		"idle_seconds": round(sum(per_day["idle"].values())),
		"break_seconds": round(sum(per_day["break"].values())),
		"first_activity_at": first_activity,
		"last_activity_at": last_activity,
		"days": [
			{
				"date": day,
				"active_seconds": round(per_day["active"][day]),
				"idle_seconds": round(per_day["idle"][day]),
				"break_seconds": round(per_day["break"][day]),
			}
			for day in day_list
		],
		"intervals": _merge_intervals(intervals)[:MAX_INTERVALS],
		"applications": _applications(usages, period_start, period_end, untracked_by_session, windows),
		"sessions": list(reversed(session_rows))[:MAX_SESSIONS_LISTED],
		"timeline": []
		if account_events is None
		else _timeline(account_events, sessions, devices, events, period_start, period_end),
	}


def _merge_intervals(intervals: list) -> list:
	merged = []
	for interval in sorted(intervals, key=lambda i: i["started_at"]):
		last = merged[-1] if merged else None
		if last and last["state"] == interval["state"] and last["ended_at"] == interval["started_at"]:
			last["ended_at"] = interval["ended_at"]
			last["ongoing"] = interval["ongoing"]
			last["duration_seconds"] += interval["duration_seconds"]
		else:
			merged.append(dict(interval))
	return merged


def _timeline(account_events, sessions, devices, events, period_start, period_end) -> list:
	def inside(value) -> bool:
		return value is not None and period_start <= value < period_end

	rows = []
	for session in sessions:
		device = devices.get(session.device)
		machine = device.machine_name if device else None
		if inside(session.started_at):
			rows.append({"occurred_at": session.started_at, "event_type": "session_started", "detail": machine})
		if inside(session.ended_at):
			rows.append({"occurred_at": session.ended_at, "event_type": "session_ended", "detail": machine})
		for event in events.get(session.name, []):
			if inside(event.captured_at):
				rows.append(
					{
						"occurred_at": event.captured_at,
						"event_type": {"active": "became_active", "break": "started_break"}.get(
							event.state, "became_idle"
						),
						"detail": machine,
					}
				)
	for event in account_events:
		rows.append({"occurred_at": event.occurred_at, "event_type": event.event_type, "detail": event.detail})
	rows.sort(key=lambda row: (row["occurred_at"], _TIMELINE_ORDER.get(row["event_type"], 1)), reverse=True)
	return rows[:MAX_TIMELINE_EVENTS]


def _offline_gaps(devices: dict) -> dict:
	"""Per device: sorted (went offline, came online) gaps longer than OFFLINE_GAP_MIN."""
	gaps = defaultdict(list)
	if not devices:
		return gaps
	offline_since = {}
	for event in frappe.get_all(
		"Monitoring Event",
		filters={"device": ["in", list(devices)], "event_type": ["in", ["went_offline", "came_online"]]},
		fields=["device", "event_type", "occurred_at"],
		order_by="occurred_at asc",
	):
		at = from_db(event.occurred_at)
		if event.event_type == "went_offline":
			offline_since[event.device] = at
		elif event.device in offline_since:
			start = offline_since.pop(event.device)
			if at - start > OFFLINE_GAP_MIN:
				gaps[event.device].append((start, at))
	return gaps


def _screenshot_times(session_ids: list, offline_gaps: dict) -> dict:
	times = defaultdict(list)
	all_gaps = [gap for device_gaps in offline_gaps.values() for gap in device_gaps]
	if not session_ids or not all_gaps:
		return times
	for row in frappe.get_all(
		"Monitoring Screenshot",
		filters=[
			["work_session", "in", session_ids],
			["captured_at", ">", to_db(min(start for start, _ in all_gaps))],
			["captured_at", "<", to_db(max(end for _, end in all_gaps))],
		],
		fields=["work_session", "captured_at"],
	):
		times[row.work_session].append(from_db(row.captured_at))
	for values in times.values():
		values.sort()
	return times


def _session_end(session, device, timeline: list, now: dt.datetime) -> dt.datetime:
	if session.ended_at is not None:
		return session.ended_at
	last_known = timeline[-1].captured_at if timeline else session.started_at
	last_seen = from_db(device.last_seen_at) if device else None
	if last_seen is not None:
		last_known = max(last_known, last_seen)
	return min(now, last_known)


def _applications(usages: list, period_start, period_end, untracked_by_session: dict, windows: dict) -> list:
	if not usages:
		return []
	totals = defaultdict(float)
	for usage in usages:
		first, last = usage.first_seen_at, usage.last_seen_at
		parts = list(_subtract(first, last, untracked_by_session.get(usage.work_session, [])))
		span = sum((end - start).total_seconds() for start, end in parts)
		window_start, window_end = windows.get(usage.work_session, (first, last))
		low, high = max(period_start, window_start), min(period_end, window_end)
		if span <= 0:
			at_end = first == window_end and period_start <= first < period_end
			share = 1.0 if low <= first < high or at_end else 0.0
		else:
			share = (
				sum(_overlap(start, end, low, high) for start, end in parts) / span if low < high else 0.0
			)
		totals[usage.application_name] += (usage.duration_seconds or 0) * share

	grand_total = sum(totals.values())
	rows = [
		{
			"application_name": name,
			"duration_seconds": round(seconds),
			"percent": round(seconds * 100 / grand_total, 1) if grand_total else 0.0,
		}
		for name, seconds in totals.items()
		if round(seconds) > 0
	]
	return sorted(rows, key=lambda row: row["duration_seconds"], reverse=True)
