# Copyright (c) 2026, Inflixer and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class MonitoringScreenshot(Document):
	"""A desktop screenshot; the image is in Google Drive (or a private file)."""

	def on_trash(self):
		from hrms.monitoring.storage import delete_screenshot_image

		delete_screenshot_image(self)
