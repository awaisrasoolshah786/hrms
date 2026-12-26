# Copyright (c) 2026, Inflixer and contributors
# For license information, please see license.txt

import hashlib
import re

import frappe
from frappe import _
from frappe.model.document import Document

from hrms.monitoring.errors import StorageUnavailable
from hrms.monitoring.storage import delete_from_drive, drive_configured, save_installer_to_drive


class MonitoringSettings(Document):
	def validate(self):
		self.require_admin_confirmation()
		if not 0 <= (self.day_start_hour or 0) <= 23:
			frappe.throw(_("Work Day Starts At must be an hour from 0 to 23."))
		if (self.device_token_days or 0) < 0:
			frappe.throw(_("Desktop Sign-in Valid For cannot be negative."))
		self.screenshot_interval_seconds = self.screenshot_interval_seconds or 60
		if not 10 <= self.screenshot_interval_seconds <= 600:
			frappe.throw(_("Screenshot Every must be between 10 and 600 seconds."))
		if not 1 <= (self.screenshot_max_mb or 0) <= 100:
			frappe.throw(_("Largest Screenshot must be between 1 and 100 MB."))
		self.keep_detail_days = self.keep_detail_days or 60
		self.keep_summary_days = self.keep_summary_days or 365
		if self.keep_detail_days < 35:
			# A month must end and be summarised before its first day's details are deleted.
			frappe.throw(_("Keep Detailed Data For must be at least 35 days."))
		if self.keep_summary_days < 31:
			frappe.throw(_("Keep Monthly Summaries For must be at least 31 days."))

		seen = set()
		for rule in self.employee_rules:
			if rule.employee in seen:
				frappe.throw(_("Row {0}: {1} is listed twice.").format(rule.idx, rule.employee))
			seen.add(rule.employee)
			if not 10 <= (rule.screenshot_interval_seconds or 0) <= 600:
				frappe.throw(_("Row {0}: Screenshot Every must be between 10 and 600 seconds.").format(rule.idx))

		self.upload_mode = self.upload_mode or "Upload Every"
		self.upload_interval_seconds = self.upload_interval_seconds or 0
		if self.upload_interval_seconds and not 30 <= self.upload_interval_seconds <= 86400:
			frappe.throw(_("Upload Every must be 0 (off) or between 30 seconds and 86400 seconds (one day)."))
		times = set()
		for row in self.upload_times:
			key = str(row.upload_time)
			if key in times:
				frappe.throw(_("Upload Times row {0}: {1} is listed twice.").format(row.idx, key))
			times.add(key)

		self.drive_upload_mode = self.drive_upload_mode or "Upload Every"
		self.drive_upload_interval_seconds = self.drive_upload_interval_seconds or 0
		if self.drive_upload_interval_seconds and not 60 <= self.drive_upload_interval_seconds <= 86400:
			frappe.throw(
				_("Google Drive Upload Every must be 0 (off) or between 60 seconds and 86400 seconds (one day).")
			)
		drive_times = set()
		for row in self.drive_upload_times:
			key = str(row.upload_time)
			if key in drive_times:
				frappe.throw(_("Google Drive Upload Times row {0}: {1} is listed twice.").format(row.idx, key))
			drive_times.add(key)

		self.slack_employees_mode = self.slack_employees_mode or "All Employees"
		chosen = set()
		for row in self.slack_employees:
			if row.employee in chosen:
				frappe.throw(_("Slack Reports: {0} is chosen twice.").format(row.employee))
			chosen.add(row.employee)
		if self.slack_employees_mode == "Selected Employees" and not chosen:
			frappe.throw(_("Slack Reports: choose at least one employee, or pick All Employees."))

		ai_keys = set()
		for row in self.ai_keys:
			key = (row.get_password("api_key", raise_exception=False), row.ai_model)
			if key in ai_keys:
				frappe.throw(_("AI Keys row {0}: this key is listed twice for {1}.").format(row.idx, row.ai_model))
			ai_keys.add(key)

		if self.drive_folder_id:
			self.drive_folder_id = self.drive_folder_id.strip()
			if not re.fullmatch(r"[A-Za-z0-9_-]{10,100}", self.drive_folder_id):
				frappe.throw(_("Screenshots Folder ID is the last part of the folder's Drive link."))

		self.test_changed_connections()
		self.validate_installer()

	def test_changed_connections(self):
		"""New Google Drive or Slack details are tried before they are saved: when they do not
		work, nothing is saved and the reason is shown. Clearing them is always allowed."""
		from hrms.monitoring.slack import check_webhook
		from hrms.monitoring.slack_bot import check_slack, key_problem, missing_keys
		from hrms.monitoring.storage import check_drive

		drive_fields = ("drive_client_id", "drive_client_secret", "drive_refresh_token", "drive_folder_id")
		if any(self.has_value_changed(field) for field in drive_fields):
			result = check_drive(self)
			if result["state"] == "error":
				frappe.throw(
					_("{0} Nothing was saved.").format(result["message"]), title=_("Google Drive is not working")
				)
		if self.has_value_changed("slack_webhook_url"):
			result = check_webhook(self.get_password("slack_webhook_url", raise_exception=False) or "")
			if result["state"] == "error":
				frappe.throw(
					_("{0} Nothing was saved.").format(result["message"]), title=_("Slack is not working")
				)
		if self.slack_bot_enabled and (missing := missing_keys(self)):
			frappe.throw(
				_("Slack AI Bot: fill in {0} first, or turn the bot off.").format(", ".join(missing)),
				title=_("Slack AI Bot"),
			)
		problem = check_slack(self)[1] if self.has_value_changed("slack_bot_token") else None
		if not problem:
			for row in self.changed_ai_keys():
				if problem := key_problem(row):
					problem = _("AI Keys row {0}: {1}").format(row.idx, problem)
					break
		if problem:
			frappe.throw(_("{0} Nothing was saved.").format(problem), title=_("Slack AI Bot is not working"))

	def changed_ai_keys(self) -> list:
		"""Switched-on AI keys that are new or changed (key, model, or switched on again)."""
		before = self.get_doc_before_save()
		saved = {row.name: row for row in before.ai_keys} if before else {}

		def details(row):
			return row.get_password("api_key", raise_exception=False), row.ai_model, bool(row.enabled)

		return [
			row
			for row in self.ai_keys
			if row.enabled and (row.name not in saved or details(saved[row.name]) != details(row))
		]

	def require_admin_confirmation(self):
		"""A save from the browser needs the Administrator password, entered just before it
		(hrms.monitoring.api.confirm_settings_save). Scheduler jobs, migrations and the console
		have no request and are not asked."""
		if not getattr(frappe.local, "request", None) or self.flags.admin_confirmed:
			return
		if frappe.flags.in_migrate or frappe.flags.in_install or frappe.flags.in_patch:
			return
		from hrms.monitoring.api import save_confirmation_key

		if not frappe.cache.get_value(save_confirmation_key(frappe.session.user)):
			frappe.throw(
				_("Enter the admin password to save Monitoring Settings."),
				title=_("Admin Password Needed"),
			)
		# used up in on_update, once the save went through (a failed save can be retried)
		self.flags.used_admin_confirmation = True

	def validate_installer(self):
		"""A newly uploaded installer goes to Google Drive (when set up) and leaves HRMS's files;
		without Drive it stays a private HRMS file. Employees download it from /desktop-app."""
		if not (self.desktop_installer or self.desktop_installer_drive_id):
			self.desktop_installer_size = 0
			self.desktop_installer_sha256 = None
			self.desktop_installer_name = None
			return
		if not re.fullmatch(r"\d+\.\d+\.\d+(\.\d+)?", (self.desktop_app_version or "").strip()):
			frappe.throw(_("Enter the installer's version, like 1.4.0."))
		self.desktop_app_version = self.desktop_app_version.strip()
		if not self.desktop_installer:
			return  # the published installer is in Drive; only the version text may have changed
		if not self.desktop_installer.lower().endswith(".exe"):
			frappe.throw(_("The installer must be an .exe file."))
		if not self.has_value_changed("desktop_installer") and self.desktop_installer_sha256:
			return

		file = frappe.get_doc("File", {"file_url": self.desktop_installer})
		if not file.is_private:
			frappe.throw(_("Upload the installer as a private file."))
		content = file.get_content()
		self.desktop_installer_size = len(content)
		self.desktop_installer_sha256 = hashlib.sha256(content).hexdigest()
		self.desktop_installer_name = f"Inflixer-Tracker-Setup-{self.desktop_app_version}.exe"

		old_drive_id = self.desktop_installer_drive_id
		self.desktop_installer_drive_id = None
		if drive_configured():
			try:
				self.desktop_installer_drive_id = save_installer_to_drive(self.desktop_installer_name, content)
			except StorageUnavailable as error:
				frappe.throw(str(error), title=_("Google Drive"))
			# In Drive now: the HRMS copy is deleted once this is saved.
			self.desktop_installer = None
			self.flags.installer_file_to_delete = file.name
		if old_drive_id:
			delete_from_drive(old_drive_id)

	def on_update(self):
		from hrms.monitoring.api import clear_connection_status

		clear_connection_status()  # the badges check the saved details again
		if self.flags.used_admin_confirmation:
			from hrms.monitoring.api import save_confirmation_key

			frappe.cache.delete_value(save_confirmation_key(frappe.session.user))  # one confirmation, one save
			self.flags.used_admin_confirmation = False
		if self.flags.installer_file_to_delete:
			frappe.delete_doc("File", self.flags.installer_file_to_delete, ignore_permissions=True, force=True)
			self.flags.installer_file_to_delete = None
		if drive_configured():
			# Screenshots kept on the server before Drive was set up move there now, not in an hour
			# (with a Google Drive Upload schedule set, they wait for it instead).
			frappe.enqueue(
				"hrms.monitoring.storage.move_local_screenshots_to_drive",
				queue="long",
				job_id="monitoring-move-screenshots",
				deduplicate=True,
				enqueue_after_commit=True,
			)

	@frappe.whitelist()
	def remove_desktop_app(self):
		"""Stops offering the desktop app for download and update."""
		frappe.only_for(("HR Manager", "System Manager"))
		self.require_admin_confirmation()  # before anything is deleted
		if self.desktop_installer_drive_id:
			delete_from_drive(self.desktop_installer_drive_id)
		if self.desktop_installer:
			for name in frappe.get_all("File", {"file_url": self.desktop_installer}, pluck="name"):
				frappe.delete_doc("File", name, ignore_permissions=True, force=True)
		self.desktop_installer = None
		self.desktop_installer_drive_id = None
		self.desktop_app_version = None
		self.save()
