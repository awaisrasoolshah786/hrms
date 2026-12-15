import frappe

# The defaults (Monitoring Settings): laptops send their data, and the server moves screenshots
# to Google Drive, every 60 seconds.
DEFAULT_SECONDS = 60


def execute():
	"""Existing sites get the 60-second defaults for "Laptop Data Upload" and "Google Drive Upload",
	but only where nothing was chosen yet: a time or interval HR already set is kept."""
	if not frappe.db.exists("DocType", "Monitoring Settings"):
		return
	settings = frappe.get_single("Monitoring Settings")
	values = {}
	if not settings.upload_interval_seconds and not settings.upload_times:
		values.update(upload_mode="Upload Every", upload_interval_seconds=DEFAULT_SECONDS)
	if not settings.drive_upload_interval_seconds and not settings.drive_upload_times:
		values.update(drive_upload_mode="Upload Every", drive_upload_interval_seconds=DEFAULT_SECONDS)
	for field, value in values.items():
		# no new "modified" and no form validation (that asks for the admin password)
		frappe.db.set_single_value("Monitoring Settings", field, value, update_modified=False)
	if values:
		frappe.clear_document_cache("Monitoring Settings", "Monitoring Settings")
