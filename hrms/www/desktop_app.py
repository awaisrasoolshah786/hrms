"""/desktop-app: every employee downloads the monitoring desktop app here, with their HRMS login."""

import frappe
from frappe import _

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/desktop-app"
		raise frappe.Redirect
	from hrms.monitoring.api import desktop_app_info

	context.info = desktop_app_info()
	context.title = _("Desktop App")
	context.no_breadcrumbs = True
	context.show_sidebar = False
	return context
