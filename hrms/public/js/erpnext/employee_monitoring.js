// Employee Monitoring on the Employee form: only for HR Manager / System Manager, and only when
// Monitoring Settings is enabled. The server checks the role again on every call.

frappe.ui.form.on("Employee", {
	refresh(frm) {
		if (frm.is_new()) return;
		hrms_monitoring_status().then((status) => {
			if (!status.enabled) return;
			frm.add_custom_button(
				__("View Activity"),
				() => frappe.set_route("employee-monitoring", frm.doc.name),
				__("Monitoring"),
			);
			frm.add_custom_button(
				__("Laptops"),
				() => frappe.set_route("List", "Monitoring Device", { employee: frm.doc.name }),
				__("Monitoring"),
			);
			frm.add_custom_button(
				__("Settings & Desktop App Upload"),
				() => frappe.set_route("Form", "Monitoring Settings"),
				__("Monitoring"),
			);
			// set_intro replaces the previous note, so refreshing the form (e.g. after Save) never
			// shows it twice; with a User linked it is cleared.
			if (frm.doc.user_id) {
				frm.set_intro("");
			} else {
				frm.set_intro(
					__(
						"Desktop app: click Create User above, so this employee can sign in with that email and password.",
					),
					"blue",
				);
			}
		});
	},
});

let hrms_monitoring_status_promise = null;

function hrms_monitoring_status() {
	// One request per page load, shared by every Employee form opened afterwards.
	if (!hrms_monitoring_status_promise) {
		hrms_monitoring_status_promise = frappe
			.xcall("hrms.monitoring.api.get_status")
			.catch(() => ({ enabled: false }));
	}
	return hrms_monitoring_status_promise;
}
