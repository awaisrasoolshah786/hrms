// Copyright (c) 2026, Inflixer and contributors
// For license information, please see license.txt

frappe.ui.form.on("Monitoring Settings", {
	refresh(frm) {
		frm.add_custom_button(__("Open Employee Monitoring"), () =>
			frappe.set_route("employee-monitoring"),
		);
		frm.add_custom_button(
			__("Test Google Drive"),
			() =>
				frappe
					.xcall("hrms.monitoring.api.test_google_drive")
					.then((r) =>
						frappe.msgprint({
							title: __("Google Drive"),
							indicator: "green",
							message: __("Connected. Screenshots go to the folder {0}.", [
								`<b>${frappe.utils.escape_html(r.folder_name)}</b>`,
							]),
						}),
					),
			__("Test"),
		);
		frm.add_custom_button(
			__("Send Today's Report to Slack"),
			() =>
				frappe
					.xcall("hrms.monitoring.api.send_slack_report", { period: "day" })
					.then((r) =>
						frappe.show_alert({
							message: __("{0} Slack messages sent.", [r.messages]),
							indicator: "green",
						}),
					),
			__("Test"),
		);

		frm.set_df_property(
			"drive_help",
			"options",
			`<div class="text-muted small" style="margin-bottom: 12px">${__(
				"Screenshots are saved in this Google account's Drive, in a folder per employee. In Google Cloud Console: enable the Google Drive API, make an OAuth client of type Desktop app, and get a refresh token with the drive.file scope (the old monitoring backend's google_drive_authorize script prints it). Until this is filled in, screenshots are kept as private files in HRMS.",
			)}</div>`,
		);

		// Where employees download the app; HR shares this link.
		const link = `${window.location.origin}/desktop-app`;
		frm.set_df_property(
			"desktop_download_link",
			"options",
			`<div class="small" style="margin-top: 8px">${__("Employees download the app here, with their HRMS login:")}
				<a href="/desktop-app" target="_blank">${frappe.utils.escape_html(link)}</a></div>`,
		);
		if (frm.doc.desktop_installer_sha256) {
			frm.add_custom_button(
				__("Copy Download Link"),
				() => frappe.utils.copy_to_clipboard(link),
				__("Desktop App"),
			);
			frm.add_custom_button(
				__("Remove Desktop App"),
				() =>
					frappe.confirm(
						__("Employees will no longer be able to download or update the app. Continue?"),
						() => frm.call("remove_desktop_app").then(() => frm.reload_doc()),
					),
				__("Desktop App"),
			);
		}
	},
});
