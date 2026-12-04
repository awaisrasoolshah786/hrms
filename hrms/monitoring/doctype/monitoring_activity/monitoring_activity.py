# Copyright (c) 2026, Inflixer and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class MonitoringActivity(Document):
	"""A change between active, idle and break; the state lasts until the next one."""

	pass


def on_doctype_update():
	frappe.db.add_index("Monitoring Activity", ["work_session", "captured_at"])
