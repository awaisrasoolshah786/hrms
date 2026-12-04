"""Where screenshot images live: Google Drive, or private HRMS files until Drive is set up.

Drive layout, in the configured folder of the owner's own Drive:
    <Employee Name (Employee ID)>/<YYYY-MM-DD>/<screenshot uid>.jpg
Access is an OAuth refresh token with the drive.file scope, so HRMS sees only the files and
folders it made itself. Employee folders carry the employee ID as an appProperty (found by it
and renamed in place when the employee is renamed); each file carries its screenshot uid.
Tokens and Drive answers are never shown to users or logged: callers only see
StorageUnavailable.
"""

import json

import requests

import frappe
from frappe import _
from frappe.utils import getdate
from frappe.utils.file_manager import save_file

from hrms.monitoring.errors import StorageUnavailable
from hrms.monitoring.utils import settings

TOKEN_URL = "https://oauth2.googleapis.com/token"
FILES_URL = "https://www.googleapis.com/drive/v3/files"
UPLOAD_URL = "https://www.googleapis.com/upload/drive/v3/files"
FOLDER_TYPE = "application/vnd.google-apps.folder"
TIMEOUT = (5, 60)
CACHE_PREFIX = "hrms:monitoring:drive:"


def drive_configured() -> bool:
	config = settings()
	return bool(
		config.drive_client_id and config.drive_folder_id and config.drive_client_secret and config.drive_refresh_token
	)


def _unavailable(response=None):
	if response is not None:
		frappe.logger("monitoring").warning(f"Google Drive request failed (HTTP {response.status_code}).")
	raise StorageUnavailable(_("Google Drive is temporarily unavailable."))


def _quote(value: str) -> str:
	return value.replace("\\", "\\\\").replace("'", "\\'")


class GoogleDrive:
	def __init__(self):
		config = settings()
		if not drive_configured():
			raise StorageUnavailable(_("Google Drive is not set up in Monitoring Settings."))
		self.root = config.drive_folder_id
		self.credentials = {
			"client_id": config.drive_client_id,
			"client_secret": config.get_password("drive_client_secret"),
			"refresh_token": config.get_password("drive_refresh_token"),
			"grant_type": "refresh_token",
		}
		self.cache = frappe.cache
		self.token_key = CACHE_PREFIX + "token:" + config.drive_client_id

	def _token(self, renew=False) -> str:
		token = None if renew else self.cache.get_value(self.token_key)
		if token:
			return token
		try:
			response = requests.post(TOKEN_URL, data=self.credentials, timeout=TIMEOUT)
		except requests.RequestException:
			_unavailable()
		if response.status_code != 200:
			_unavailable(response)
		body = response.json()
		token = body["access_token"]
		self.cache.set_value(self.token_key, token, expires_in_sec=max(60, int(body.get("expires_in", 3600)) - 120))
		return token

	def request(self, method: str, url: str, headers: dict | None = None, **kwargs) -> requests.Response:
		"""One Drive call; a rejected token is renewed and the call made once more."""
		try:
			for renew in (False, True):
				auth = {"Authorization": f"Bearer {self._token(renew)}"}
				response = requests.request(
					method, url, headers={**(headers or {}), **auth}, timeout=TIMEOUT, **kwargs
				)
				if response.status_code != 401:
					return response
			return response
		except requests.RequestException:
			_unavailable()

	@staticmethod
	def _ok(response: requests.Response, *expected: int) -> requests.Response:
		if response.status_code not in expected:
			_unavailable(response)
		return response

	def find(self, query: str, fields: str = "id,name") -> list[dict]:
		response = self.request(
			"GET",
			FILES_URL,
			params={"q": query, "fields": f"files({fields})", "spaces": "drive", "pageSize": 10},
		)
		return self._ok(response, 200).json().get("files", [])

	def create_folder(self, name: str, parent: str, properties: dict | None = None) -> str:
		metadata = {"name": name, "mimeType": FOLDER_TYPE, "parents": [parent]}
		if properties:
			metadata["appProperties"] = properties
		response = self.request("POST", FILES_URL, params={"fields": "id"}, json=metadata)
		return self._ok(response, 200).json()["id"]

	def rename(self, file_id: str, name: str):
		self._ok(self.request("PATCH", f"{FILES_URL}/{file_id}", params={"fields": "id"}, json={"name": name}), 200)

	def folder_info(self, folder_id: str) -> dict:
		response = self.request("GET", f"{FILES_URL}/{folder_id}", params={"fields": "id,name,mimeType"})
		if response.status_code == 404:
			raise StorageUnavailable(_("The Screenshots Folder ID was not found in this Google Drive."))
		return self._ok(response, 200).json()

	def employee_folder(self, employee: str, label: str) -> str:
		key = f"{CACHE_PREFIX}employee:{self.root}:{employee}"
		cached = self.cache.get_value(key)
		if cached and cached.get("name") == label:
			return cached["id"]
		if cached:
			folder = cached["id"]
		else:
			found = self.find(
				f"appProperties has {{ key='employee_id' and value='{_quote(employee)}' }} and "
				f"'{self.root}' in parents and mimeType = '{FOLDER_TYPE}' and trashed = false"
			)
			folder = found[0]["id"] if found else None
			if folder is None:
				folder = self.create_folder(label, self.root, {"employee_id": employee})
				self.cache.set_value(key, {"id": folder, "name": label})
				return folder
			cached = {"name": found[0]["name"]}
		if cached.get("name") != label:
			self.rename(folder, label)
		self.cache.set_value(key, {"id": folder, "name": label})
		return folder

	def day_folder(self, parent: str, day: str) -> str:
		key = f"{CACHE_PREFIX}folder:{parent}:{day}"
		folder = self.cache.get_value(key)
		if folder:
			return folder
		found = self.find(
			f"name = '{day}' and '{parent}' in parents and mimeType = '{FOLDER_TYPE}' and trashed = false"
		)
		folder = found[0]["id"] if found else self.create_folder(day, parent)
		self.cache.set_value(key, folder, expires_in_sec=7 * 24 * 3600)
		return folder

	def forget_folders(self):
		self.cache.delete_keys(CACHE_PREFIX + "employee:")
		self.cache.delete_keys(CACHE_PREFIX + "folder:")

	def upload(self, name: str, parent: str, properties: dict, content: bytes, content_type: str) -> str:
		metadata = {"name": name, "parents": [parent], "appProperties": properties}
		started = self.request(
			"POST",
			UPLOAD_URL,
			params={"uploadType": "resumable", "fields": "id"},
			headers={
				"Content-Type": "application/json; charset=UTF-8",
				"X-Upload-Content-Type": content_type,
				"X-Upload-Content-Length": str(len(content)),
			},
			data=json.dumps(metadata),
		)
		session = self._ok(started, 200).headers.get("location")
		if not session:
			_unavailable()
		try:
			response = requests.put(
				session,
				data=content,
				headers={"Content-Type": content_type, "Content-Length": str(len(content))},
				timeout=TIMEOUT,
			)
		except requests.RequestException:
			_unavailable()
		return self._ok(response, 200, 201).json()["id"]

	def download(self, file_id: str) -> bytes:
		return self._ok(self.request("GET", f"{FILES_URL}/{file_id}", params={"alt": "media"}), 200).content

	def delete(self, file_id: str):
		response = self.request("DELETE", f"{FILES_URL}/{file_id}")
		if response.status_code not in (200, 204, 404):
			_unavailable(response)


def save_screenshot(shot, content: bytes) -> dict:
	"""Stores the image; returns the fields to set on the Monitoring Screenshot."""
	if drive_configured():
		drive = GoogleDrive()
		employee_name = frappe.db.get_value("Employee", shot.employee, "employee_name") or shot.employee
		label = f"{employee_name} ({shot.employee})".replace("/", "-")
		day = getdate(shot.captured_at).isoformat()
		try:
			folder = drive.day_folder(drive.employee_folder(shot.employee, label), day)
			file_id = drive.upload(
				f"{shot.name}.jpg", folder, {"screenshot_uid": shot.name}, content, "image/jpeg"
			)
		except StorageUnavailable:
			# A folder deleted by hand in Drive: look them up again next time.
			drive.forget_folders()
			raise
		return {"drive_file_id": file_id}

	file = save_file(
		f"{shot.name}.jpg", content, "Monitoring Screenshot", shot.name, is_private=1, df="file_url"
	)
	return {"file_url": file.file_url}


def read_screenshot(shot) -> bytes:
	if shot.drive_file_id:
		return GoogleDrive().download(shot.drive_file_id)
	if shot.file_url:
		return frappe.get_doc("File", {"file_url": shot.file_url}).get_content()
	raise StorageUnavailable(_("This screenshot has no image yet."))


# --- desktop app installer -------------------------------------------------------------------

INSTALLER_FOLDER = "Desktop App"


def installer_published() -> bool:
	config = settings()
	return bool(
		config.desktop_app_version
		and config.desktop_installer_sha256
		and (config.desktop_installer_drive_id or config.desktop_installer)
	)


def save_installer_to_drive(name: str, content: bytes) -> str:
	"""Puts the installer in "<Screenshots folder>/Desktop App" in Drive; returns its file ID."""
	drive = GoogleDrive()
	folder = drive.day_folder(drive.root, INSTALLER_FOLDER)
	return drive.upload(name, folder, {"kind": "desktop_installer"}, content, "application/octet-stream")


def delete_from_drive(file_id: str):
	try:
		GoogleDrive().delete(file_id)
	except StorageUnavailable:
		frappe.logger("monitoring").warning("An old desktop installer could not be deleted from Google Drive.")


def read_installer() -> bytes:
	config = settings()
	if config.desktop_installer_drive_id:
		return GoogleDrive().download(config.desktop_installer_drive_id)
	if config.desktop_installer:
		return frappe.get_doc("File", {"file_url": config.desktop_installer}).get_content()
	raise StorageUnavailable(_("No desktop app is published."))
