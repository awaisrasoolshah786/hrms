"""Keeps ordinary employees inside Inflixer HR.

ERPNext (accounts, selling, stock, quality, ...) is installed only because HRMS is built on it.
Out of the box it shows its app tile to every desk user and its workspaces wherever a DocPerm
lets the user read one doctype (Quality is readable by every desk user). For a user whose roles
are only employee roles, this module:

- gives them the "Employee" Module Profile, which hides every module except HRMS (and the desk
  basics) from their navigation, and takes it away again once they get any other role;
- hides the ERPNext tile on the apps screen, so after login they land straight in Inflixer HR.

Navigation only: what a user may open is still decided by roles and DocPerms.
"""

import frappe

MODULE_PROFILE = "Employee"

# Roles an ordinary employee can have. A user with any other role (HR Manager, System Manager,
# Accounts User, ...) keeps full navigation.
EMPLOYEE_ROLES = {
	"Employee",
	"Employee Self Service",
	"Leave Approver",
	"Expense Approver",
	# given automatically to every user / desk user
	"All",
	"Guest",
	"Desk User",
}

# Desk basics an employee still needs (notifications, to-dos and the like).
VISIBLE_FRAPPE_MODULES = {"Desk"}


def is_employee_only(roles) -> bool:
	return bool(roles) and set(roles) <= EMPLOYEE_ROLES


def get_blocked_modules() -> list[str]:
	"""Every module of every app except HRMS and the desk basics."""
	modules = frappe.get_all("Module Def", fields=["name", "app_name"])
	return sorted(
		m.name for m in modules if m.app_name != "hrms" and m.name not in VISIBLE_FRAPPE_MODULES
	)


def ensure_module_profile() -> None:
	"""Create or refresh the "Employee" Module Profile (new modules from app updates included)."""
	blocked = get_blocked_modules()
	if frappe.db.exists("Module Profile", MODULE_PROFILE):
		profile = frappe.get_doc("Module Profile", MODULE_PROFILE)
		if sorted(d.module for d in profile.block_modules) == blocked:
			return
		profile.set("block_modules", [])
	else:
		profile = frappe.new_doc("Module Profile")
		profile.module_profile_name = MODULE_PROFILE
	for module in blocked:
		profile.append("block_modules", {"module": module})
	profile.save(ignore_permissions=True)


def apply_to_user(doc, method=None):
	"""User validate hook: give or take away the Employee Module Profile from the user's roles.

	Runs after the User's own validate, so roles from a Role Profile are already in place. A
	Module Profile someone picked by hand (any other name) is left alone.
	"""
	if doc.name in ("Administrator", "Guest") or doc.user_type != "System User":
		return
	roles = [d.role for d in doc.get("roles", [])]
	if is_employee_only(roles):
		if doc.module_profile and doc.module_profile != MODULE_PROFILE:
			return
		if not frappe.db.exists("Module Profile", MODULE_PROFILE):
			ensure_module_profile()
		doc.module_profile = MODULE_PROFILE
		doc.set("block_modules", [])
		for module in frappe.get_all(
			"Block Module", filters={"parent": MODULE_PROFILE, "parenttype": "Module Profile"}, pluck="module"
		):
			doc.append("block_modules", {"module": module})
	elif doc.module_profile == MODULE_PROFILE:
		doc.module_profile = None
		doc.set("block_modules", [])


def sync_all_users():
	"""after_migrate: refresh the profile and apply it to existing users."""
	ensure_module_profile()
	for name in frappe.get_all("User", filters={"user_type": "System User", "enabled": 1}, pluck="name"):
		if name in ("Administrator", "Guest"):
			continue
		user = frappe.get_doc("User", name)
		before = (user.module_profile, [d.module for d in user.block_modules])
		apply_to_user(user)
		if (user.module_profile, [d.module for d in user.block_modules]) != before:
			user.flags.ignore_permissions = True
			user.save()
	frappe.db.commit()


def hide_erpnext_tile():
	"""before_request hook: wrap ERPNext's apps-screen check once per process.

	ERPNext decides whether its tile is shown with erpnext.check_app_permission, which says yes
	to every desk user. The apps screen looks that function up by name on every call, so
	replacing it on the module is enough. The wrapper only ever narrows ERPNext's own answer.
	"""
	try:
		import erpnext
	except ImportError:
		return
	original = getattr(erpnext, "check_app_permission", None)
	if original is None or getattr(original, "_hrms_wrapped", False):
		return

	def check_app_permission():
		if not original():
			return False
		return not is_employee_only(frappe.get_roles())

	check_app_permission._hrms_wrapped = True
	erpnext.check_app_permission = check_app_permission
