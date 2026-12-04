"""/desktop-app: every employee downloads the monitoring desktop app here, with their HRMS login."""

import frappe
from frappe import _

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/desktop-app"
		raise frappe.Redirect
	from frappe.core.doctype.navbar_settings.navbar_settings import get_app_logo

	from hrms.monitoring.api import desktop_app_info

	context.info = desktop_app_info()
	context.logo = get_app_logo()
	context.app_name = (
		frappe.get_website_settings("app_name") or frappe.get_system_settings("app_name") or _("HRMS")
	)
	context.title = _("Desktop App")
	context.no_breadcrumbs = True
	context.show_sidebar = False
	return context
