"""Where screenshot images live: Google Drive, or private HRMS files until Drive is set up.

Drive layout, in the configured folder of the owner's own Drive:
    <Employee Name (Employee ID)>/<YYYY-MM-DD>/<screenshot uid>.jpg
Access is an OAuth refresh token with the drive.file scope, so HRMS sees only the files and
folders it made itself. Employee folders carry the employee ID as an appProperty (found by it
and renamed in place when the employee is renamed); each file carries its screenshot uid.
Tokens and Drive answers are never shown to users or logged: callers only see
StorageUnavailable.
"""

import hashlib
import json

import requests

import frappe
from frappe import _
from frappe.utils import getdate
from frappe.utils.file_manager import save_file

from hrms.monitoring.errors import StorageUnavailable
from hrms.monitoring.utils import drive_schedule_set, drive_upload_due, settings, to_db, utcnow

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


def check_drive(config=None) -> dict:
	"""Whether Google Drive works with these settings (the saved ones when `config` is None, or
	the values being saved): {"state": "ok" | "error" | "not_set", "message": ...}. Signs in with
	the given credentials every time (not the cached token), so new values are really tried.
	The message names what is wrong, never a token or Google's own answer."""
	config = config or settings()
	values = (
		(config.drive_client_id or "").strip(),
		config.get_password("drive_client_secret", raise_exception=False) or "",
		config.get_password("drive_refresh_token", raise_exception=False) or "",
		(config.drive_folder_id or "").strip(),
	)
	if not any(values):
		return {"state": "not_set", "message": _("Not set up. Screenshots are kept as private files in HRMS.")}
	if not all(values):
		return {
			"state": "error",
			"message": _("Fill in all four: Client ID, Client Secret, Refresh Token and Screenshots Folder ID."),
		}
	client_id, client_secret, refresh_token, folder_id = values

	def failed(message):
		return {"state": "error", "message": message}

	try:
		response = requests.post(
			TOKEN_URL,
			data={
				"client_id": client_id,
				"client_secret": client_secret,
				"refresh_token": refresh_token,
				"grant_type": "refresh_token",
			},
			timeout=(5, 20),
		)
	except requests.RequestException:
		return failed(_("Cannot reach Google. Check the server's internet connection."))
	if response.status_code != 200:
		try:
			code = response.json().get("error")
		except ValueError:
			code = None
		if code in ("invalid_client", "unauthorized_client"):
			return failed(_("Google does not accept the OAuth Client ID or Client Secret."))
		if code == "invalid_grant":
			return failed(
				_("Google does not accept the Refresh Token (expired, revoked, or made for another client). Make a new one.")
			)
		return failed(_("Google refused the sign-in (HTTP {0}).").format(response.status_code))

	token = response.json().get("access_token")
	try:
		response = requests.get(
			f"{FILES_URL}/{folder_id}",
			params={"fields": "id,name,mimeType,trashed"},
			headers={"Authorization": f"Bearer {token}"},
			timeout=(5, 20),
		)
	except requests.RequestException:
		return failed(_("Cannot reach Google Drive. Check the server's internet connection."))
	if response.status_code == 404:
		return failed(
			_(
				"Signed in, but the Screenshots Folder ID was not found. Check the ID, and that the folder belongs to the same Google account."
			)
		)
	if response.status_code == 403:
		return failed(_("Signed in, but this Google account may not open the Screenshots folder."))
	if response.status_code != 200:
		return failed(_("Google Drive answered with an error (HTTP {0}).").format(response.status_code))
	folder = response.json()
	if folder.get("mimeType") != FOLDER_TYPE:
		return failed(_("The Screenshots Folder ID is a file, not a folder."))
	if folder.get("trashed"):
		return failed(_("The Screenshots folder is in the Drive trash."))
	return {
		"state": "ok",
		"message": _("Connected. Screenshots go to the folder {0}.").format(folder.get("name")),
	}


def _unavailable(response=None):
	if response is not None:
		frappe.logger("monitoring").warning(f"Google Drive request failed (HTTP {response.status_code}).")
	raise StorageUnavailable(_("Google Drive is temporarily unavailable."))


def _quote(value: str) -> str:
	return value.replace("\\", "\\\\").replace("'", "\\'")


class GoogleDrive:
	def __init__(self, config=None):
		"""`config`: Monitoring Settings being saved (values not stored yet); default the saved ones."""
		config = config or settings()
		self.credentials = {
			"client_id": (config.drive_client_id or "").strip(),
			"client_secret": config.get_password("drive_client_secret", raise_exception=False),
			"refresh_token": config.get_password("drive_refresh_token", raise_exception=False),
			"grant_type": "refresh_token",
		}
		self.root = (config.drive_folder_id or "").strip()
		if not (self.root and all(self.credentials.values())):
			raise StorageUnavailable(_("Google Drive is not set up in Monitoring Settings."))
		self.cache = frappe.cache
		# per refresh token: a new token (another Google account) must not reuse the old sign-in
		account = hashlib.sha256(self.credentials["refresh_token"].encode()).hexdigest()[:16]
		self.token_key = CACHE_PREFIX + "token:" + self.credentials["client_id"] + ":" + account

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

	def list_folders(self, parent: str, extra_query: str = "") -> list[dict]:
		"""Every folder directly inside `parent` (all pages)."""
		query = f"'{parent}' in parents and mimeType = '{FOLDER_TYPE}' and trashed = false" + extra_query
		folders, page = [], None
		while True:
			params = {"q": query, "fields": "nextPageToken,files(id,name)", "spaces": "drive", "pageSize": 1000}
			if page:
				params["pageToken"] = page
			body = self._ok(self.request("GET", FILES_URL, params=params), 200).json()
			folders += body.get("files", [])
			page = body.get("nextPageToken")
			if not page:
				return folders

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


def _upload_screenshot(drive: GoogleDrive, shot, content: bytes) -> str:
	"""Puts one screenshot in its employee/day folder in Drive; returns the Drive file ID."""
	employee_name = frappe.db.get_value("Employee", shot.employee, "employee_name") or shot.employee
	label = f"{employee_name} ({shot.employee})".replace("/", "-")
	day = getdate(shot.captured_at).isoformat()
	try:
		folder = drive.day_folder(drive.employee_folder(shot.employee, label), day)
		return drive.upload(f"{shot.name}.jpg", folder, {"screenshot_uid": shot.name}, content, "image/jpeg")
	except StorageUnavailable:
		# A folder deleted by hand in Drive: look them up again next time.
		drive.forget_folders()
		raise


def save_screenshot(shot, content: bytes) -> dict:
	"""Stores the image; returns the fields to set on the Monitoring Screenshot.

	With Drive set up the image goes straight from the request to Drive and never touches the
	server's disk, unless Monitoring Settings > Google Drive Upload sets times for that: then, as
	without Drive, it is kept as a private HRMS file until move_local_screenshots_to_drive moves it."""
	if drive_configured() and not drive_schedule_set():
		return {"drive_file_id": _upload_screenshot(GoogleDrive(), shot, content)}

	file = save_file(
		f"{shot.name}.jpg", content, "Monitoring Screenshot", shot.name, is_private=1, df="file_url"
	)
	return {"file_url": file.file_url}


MOVE_BATCH = 500


def move_local_screenshots_to_drive(cutoff=None):
	"""Moves screenshots kept on the server to Drive, then deletes the server copy; with `cutoff`
	(naive, system time zone), only those the server received before it. Stops at the first Drive
	error and carries on next time, so no image is ever deleted before it is in Drive.

	Without a cutoff (hourly, and right after Drive is set up) it moves the ones kept from before
	Drive was set up, and does nothing while a Google Drive Upload schedule holds them for later;
	run_drive_schedule passes the schedule's cutoff."""
	if not drive_configured():
		return
	if cutoff is None and drive_schedule_set():
		return
	filters = [["file_url", "is", "set"], ["drive_file_id", "is", "not set"]]
	if cutoff is not None:
		filters.append(["creation", "<=", cutoff])
	rows = frappe.get_all(
		"Monitoring Screenshot",
		filters=filters,
		fields=["name", "employee", "captured_at", "file_url"],
		order_by="captured_at asc",
		limit=MOVE_BATCH,
	)
	if not rows:
		return
	drive = GoogleDrive()
	moved = 0
	for row in rows:
		files = frappe.get_all(
			"File",
			# This screenshot's own File only: identical images share one file_url on disk, and
			# Frappe keeps the disk file while another File still points at it.
			filters={
				"file_url": row.file_url,
				"attached_to_doctype": "Monitoring Screenshot",
				"attached_to_name": row.name,
			},
			pluck="name",
		)
		try:
			content = frappe.get_doc("File", files[0]).get_content() if files else None
		except OSError:
			content = None
		if not content:
			frappe.logger("monitoring").warning(f"Screenshot {row.name}: its server file is missing.")
			continue
		try:
			file_id = _upload_screenshot(drive, row, content)
		except StorageUnavailable:
			break
		frappe.db.set_value(
			"Monitoring Screenshot", row.name, {"drive_file_id": file_id, "file_url": None}, update_modified=False
		)
		for name in files:
			frappe.delete_doc("File", name, ignore_permissions=True, force=True)
		frappe.db.commit()  # each move is final on its own: in Drive and off the server
		moved += 1
	if moved:
		frappe.logger("monitoring").info(f"Moved {moved} screenshots from the server to Google Drive.")
	if moved == MOVE_BATCH:
		frappe.enqueue(
			move_local_screenshots_to_drive,
			queue="long",
			job_id="monitoring-move-screenshots",
			deduplicate=True,
			cutoff=cutoff,
		)


def run_drive_schedule():
	"""Scheduler, every minute: when an Upload Time, "Upload Every" interval or "Upload Now" of
	Monitoring Settings > Google Drive Upload is due, moves the screenshots the server received
	before it to Drive (in the background). The moment is recorded first, so it runs once."""
	if not settings().enabled or not drive_configured():
		return
	due = drive_upload_due()
	if due is None:
		return
	frappe.db.set_single_value("Monitoring Settings", "drive_upload_last_at", to_db(utcnow()), update_modified=False)
	frappe.clear_document_cache("Monitoring Settings", "Monitoring Settings")
	frappe.db.commit()
	frappe.enqueue(
		move_local_screenshots_to_drive,
		queue="long",
		job_id="monitoring-move-screenshots",
		deduplicate=True,
		cutoff=to_db(due),
	)


def screenshots_on_server() -> int:
	"""How many screenshot images are kept on the server, waiting to be moved to Drive."""
	return frappe.db.count("Monitoring Screenshot", [["file_url", "is", "set"], ["drive_file_id", "is", "not set"]])


def delete_screenshot_image(shot):
	"""Removes a deleted screenshot's image from Drive (its server file goes with the record)."""
	if not shot.drive_file_id:
		return
	try:
		GoogleDrive().delete(shot.drive_file_id)
	except StorageUnavailable:
		frappe.logger("monitoring").warning(f"Screenshot {shot.name} could not be deleted from Google Drive.")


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
