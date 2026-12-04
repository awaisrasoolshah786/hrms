# Copyright (c) 2026, Inflixer and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class MonitoringAppUsage(Document):
	"""Total time in one application during one work session."""

	pass


def on_doctype_update():
	frappe.db.add_unique(
		"Monitoring App Usage", ["work_session", "application_name"], constraint_name="unique_session_application"
	)
