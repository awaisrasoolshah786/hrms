import frappe
from frappe.utils.password import get_decrypted_password, remove_encrypted_password, set_encrypted_password

SETTINGS = "Monitoring Settings"


def execute():
	"""The Slack AI Bot's single AI API Key becomes the first row of its AI Keys table."""
	key = get_decrypted_password(SETTINGS, SETTINGS, "ai_api_key", raise_exception=False)
	if not key:
		return
	if not frappe.db.exists("Monitoring AI Key", {"parent": SETTINGS}):
		model = frappe.db.sql(
			"select value from `tabSingles` where doctype=%s and field='ai_model'", SETTINGS
		)
		model = (model and model[0][0]) or "claude-opus-5-6"
		row = frappe.get_doc(
			{
				"doctype": "Monitoring AI Key",
				"parent": SETTINGS,
				"parenttype": SETTINGS,
				"parentfield": "ai_keys",
				"idx": 1,
				"key_name": "Gemini" if model.startswith("gemini") else "Claude",
				"ai_model": model,
				"api_key": "*" * len(key),
				"enabled": 1,
			}
		)
		row.db_insert()
		set_encrypted_password(row.doctype, row.name, key, "api_key")
		if get_decrypted_password(row.doctype, row.name, "api_key") != key:
			frappe.throw("The AI key could not be moved.")  # the old one stays
	remove_encrypted_password(SETTINGS, SETTINGS, "ai_api_key")
	frappe.db.sql(
		"delete from `tabSingles` where doctype=%s and field in ('ai_api_key', 'ai_model')", SETTINGS
	)
	frappe.clear_document_cache(SETTINGS, SETTINGS)
