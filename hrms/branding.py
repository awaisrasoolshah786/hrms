"""Inflixer HR branding, so users do not see the word "Frappe" (the framework underneath):

- site settings: the apps screen (/desk) logo, the login page logo, the site name used in page
  titles and emails, and the name authenticator apps show for two-factor sign-in;
- the Help menu: "Frappe Support" (frappe.io) and "About" (the framework's version dialog) are
  hidden; the framework's copyright stays in its code, only the menu item is hidden;
- the apps screen: ERPNext is shown as "Inflixer ERP" and the "Framework" tile is hidden.

Only empty or Frappe-default values are replaced, so a value someone set by hand is kept.
Frappe's and ERPNext's own files are not changed, so their updates stay clean."""

import frappe

APP_NAME = "Inflixer HR"
# ERPNext is shown under this name, so both apps carry the Inflixer brand.
ERPNEXT_NAME = "Inflixer ERP"
TOOLS_NAME = "Inflixer Tools"  # the framework's apps-screen folder (Studio, Flow)
LOGO = "/assets/hrms/images/inflixer-hr-logo.svg"
FAVICON = "/assets/hrms/images/inflixer-hr-logo.png"


def set_brand_defaults():
	"""after_migrate hook."""
	if not frappe.db.get_single_value("Navbar Settings", "app_logo"):
		frappe.db.set_single_value("Navbar Settings", "app_logo", LOGO)

	website = frappe.db.get_singles_dict("Website Settings")
	if not website.get("app_name") or website.get("app_name") == "Frappe":
		frappe.db.set_single_value("Website Settings", "app_name", APP_NAME)
	if not website.get("app_logo"):
		frappe.db.set_single_value("Website Settings", "app_logo", LOGO)
	if not website.get("favicon"):
		frappe.db.set_single_value("Website Settings", "favicon", FAVICON)

	system = frappe.db.get_singles_dict("System Settings")
	# System Settings keeps a copy of each value in the site defaults, which the desk reads.
	for field, defaults in (("app_name", ("Frappe", "ERPNext")), ("otp_issuer_name", ("Frappe Framework",))):
		if (system.get(field) or defaults[0]) in defaults:
			frappe.db.set_single_value("System Settings", field, APP_NAME)
		if (frappe.db.get_default(field) or defaults[0]) in defaults:
			frappe.db.set_default(field, APP_NAME)

	# Help menu: hide the framework's own entries (frappe.io support, framework "About")
	for row in frappe.get_all(
		"Navbar Item",
		filters={"parent": "Navbar Settings", "parentfield": "help_dropdown", "hidden": 0},
		fields=["name", "item_label", "route", "action"],
	):
		if (row.route or "").startswith("https://frappe.io") or (row.action or "").startswith(
			"frappe.ui.toolbar.show_about"
		):
			frappe.db.set_value("Navbar Item", row.name, "hidden", 1, update_modified=False)

	# The (hidden) ERPNext desktop icon, also found by the search bar.
	if frappe.db.get_value("Desktop Icon", "ERPNext", "label") == "ERPNext":
		frappe.db.set_value("Desktop Icon", "ERPNext", "label", ERPNEXT_NAME, update_modified=False)

	frappe.clear_cache()


def rebrand_apps_screen():
	"""before_request hook: on the apps screen and the dock, show ERPNext as "Inflixer ERP" and
	the "Framework" tile (the folder holding Studio and Flow) as "Inflixer Tools".

	Those screens read titles and permissions from each app's own hooks module on every request,
	so changing them there once per process is enough; the apps' files are not changed.
	The framework's pages still open from the search bar or their address.
	"""
	try:
		from erpnext import hooks as erpnext_hooks
	except ImportError:
		erpnext_hooks = None
	if erpnext_hooks is not None and not getattr(erpnext_hooks, "_inflixer_renamed", False):
		erpnext_hooks.app_title = ERPNEXT_NAME
		for entry in getattr(erpnext_hooks, "add_to_apps_screen", None) or []:
			if entry.get("name") == "erpnext":
				entry["title"] = ERPNEXT_NAME
		erpnext_hooks._inflixer_renamed = True

	from frappe import hooks as frappe_hooks

	if not getattr(frappe_hooks, "_inflixer_tools", False):
		for entry in getattr(frappe_hooks, "add_to_apps_screen", None) or []:
			if entry.get("name") == "frappe":
				entry["title"] = TOOLS_NAME
		frappe_hooks._inflixer_tools = True
