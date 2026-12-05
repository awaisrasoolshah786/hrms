"""Inflixer HR branding for screens Frappe brands from site settings, not from app hooks:
the apps screen (/desk) logo, the login page logo, and the site name used in emails
("Login to <name>"). Only empty or Frappe-default values are replaced, so a logo or name
someone set by hand is kept."""

import frappe

APP_NAME = "Inflixer HR"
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

	frappe.clear_cache()
