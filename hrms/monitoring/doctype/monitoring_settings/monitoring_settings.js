// Copyright (c) 2026, Inflixer and contributors
// For license information, please see license.txt

frappe.ui.form.on("Monitoring Settings", {
	// Every save needs the Administrator password first (the server checks it too).
	before_save(frm) {
		if (frm.__em_admin_confirmed) {
			frm.__em_admin_confirmed = false;
			return;
		}
		frappe.validated = false; // stop this save; it runs again once the password is right
		ask_admin_password({
			title: __("Save Monitoring Settings"),
			primary_label: __("Save"),
			method: "hrms.monitoring.api.confirm_settings_save",
			on_success: () => {
				frm.__em_admin_confirmed = true;
				frm.save();
			},
		});
	},

	day_start_hour(frm) {
		show_work_day_clock(frm);
	},

	refresh(frm) {
		show_work_day_clock(frm);
		limit_employee_rules_height(frm);
		// The password strength bar ("Average", "Strong") sits over the field's label by default;
		// show it under the input box instead, the full width of the field.
		const password = frm.fields_dict.signout_password;
		if (password && password.indicator && password.$input) {
			password.indicator
				.insertAfter(password.$input.closest(".control-input"))
				.css({ position: "static", "margin-top": "6px", width: "100%" })
				.find(".progress")
				.css({ flex: "1", margin: 0 });

			// Frappe hides the help text under the field when the password is cleared (it is
			// where the strength hints go); put the field's own description back instead.
			if (!password.__em_keeps_description) {
				password.__em_keeps_description = true;
				const check_strength = password.get_password_strength.bind(password);
				password.get_password_strength = (value) => {
					check_strength(value);
					if (!value && password.message) {
						password.message.removeClass("hidden").html(__(password.df.description || ""));
					}
				};
			}
		}
		// Every secret field gets the eye: a saved secret shows only after the Administrator
		// password is entered. The other secrets are keys, not passwords: no strength bar.
		SECRET_FIELDS.forEach((fieldname) => {
			const control = frm.fields_dict[fieldname];
			if (!control || !control.$input) return;
			if (fieldname !== "signout_password" && control.disable_password_checks) {
				control.disable_password_checks();
			}
			setup_password_eye(frm, control, fieldname);
		});

		// Google Drive: the help text across the top, then the inputs two per row under it
		// (Client ID | Client Secret, Refresh Token | Folder ID). Moved inside the section so it
		// still collapses with it.
		const drive_help = frm.fields_dict.drive_help;
		if (drive_help && drive_help.wrapper) {
			const $section_body = $(drive_help.wrapper).closest(".section-body");
			$(drive_help.wrapper)
				.prependTo($section_body)
				.css({ "flex-basis": "100%", width: "100%", "padding-left": "var(--padding-md, 15px)", "padding-right": "var(--padding-md, 15px)" });
		}

		// Slack Reports: Webhook URL | Channel Name on one row, then the three report checkboxes
		// in a row under them: 3 across when there is room, 2 + 1 when narrower, 1 per row on a
		// phone. "Daily Report Time" stays under "Send Daily Report". Kept inside the section so
		// it still collapses with it.
		const daily = frm.fields_dict.slack_daily_enabled;
		if (daily && daily.wrapper) {
			const $section_body = $(daily.wrapper).closest(".section-body");
			add_settings_style();
			let $checks = $section_body.children(".em-slack-checks");
			if (!$checks.length) {
				$checks = $(`<div class="em-slack-checks"><div class="em-slack-daily"></div></div>`).appendTo(
					$section_body,
				);
			}
			// moving the controls' own elements keeps their events (no .empty(), which strips them)
			$checks
				.children(".em-slack-daily")
				.append(daily.wrapper, frm.fields_dict.slack_daily_time.wrapper);
			$checks.append(
				frm.fields_dict.slack_weekly_enabled.wrapper,
				frm.fields_dict.slack_monthly_enabled.wrapper,
			);
		}

		frm.add_custom_button(__("Open Employee Monitoring"), () =>
			frappe.set_route("employee-monitoring"),
		);
		show_connection_status(frm);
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
						() =>
							ask_admin_password({
								title: __("Remove Desktop App"),
								primary_label: __("Remove"),
								method: "hrms.monitoring.api.confirm_settings_save",
								on_success: () => frm.call("remove_desktop_app").then(() => frm.reload_doc()),
							}),
					),
				__("Desktop App"),
			);
		}
	},
});

// Secret fields; the server keeps the same list (hrms.monitoring.api.SECRET_FIELDS).
frappe.ui.form.on("Monitoring Employee Rule", {
	employee_rules_add(frm) {
		setTimeout(() => limit_employee_rules_height(frm), 0);
	},
});

// "Screenshot Settings per Employee" shows at most 5 rows; more rows scroll inside the table.
// While a row is open for editing, the table shows in full so its form is not squeezed.
const EMPLOYEE_RULES_VISIBLE_ROWS = 5;

function limit_employee_rules_height(frm) {
	const grid = frm.fields_dict.employee_rules && frm.fields_dict.employee_rules.grid;
	if (!grid) return;
	if (!document.getElementById("em-employee-rules-scroll")) {
		$(`<style id="em-employee-rules-scroll">
			.frappe-control[data-fieldname="employee_rules"] .grid-body .rows {
				max-height: calc(var(--em-rule-row-height, 41px) * ${EMPLOYEE_RULES_VISIBLE_ROWS});
				overflow-y: auto;
			}
			.frappe-control[data-fieldname="employee_rules"] .grid-body .rows:has(.grid-row-open) {
				max-height: none;
				overflow-y: visible;
			}
		</style>`).appendTo("head");
	}
	// Use the real height of one row, so exactly 5 rows show whatever the theme's spacing.
	const row = grid.wrapper.find(".grid-body .rows > .grid-row").first();
	if (row.length && row.outerHeight()) {
		grid.wrapper[0].style.setProperty("--em-rule-row-height", `${row.outerHeight()}px`);
	}
}

const SECRET_FIELDS =["signout_password", "drive_client_secret", "drive_refresh_token", "slack_webhook_url"];

// A badge beside the "Google Drive" and "Slack Reports" headings: green when it works, red when
// it does not, gray when not set up. The reason is a line at the top of the section. Clicking the
// badge checks again now (otherwise the server reuses a check up to 5 minutes old).
const CONNECTION_SECTIONS = { drive: "drive_section", slack: "slack_section" };
const CONNECTION_BADGES = {
	checking: { color: "blue", label: __("Checking...") },
	ok: { color: "green", label: __("Active") },
	error: { color: "red", label: __("Not Working") },
	not_set: { color: "gray", label: __("Not Set Up") },
};

function show_connection_status(frm, refresh = false) {
	add_settings_style();
	const parts = {};
	Object.entries(CONNECTION_SECTIONS).forEach(([key, section_name]) => {
		const section = frm.fields_dict[section_name];
		if (!section || !section.head) return;
		let $badge = section.head.find(".em-conn-badge");
		if (!$badge.length) {
			$badge = $(`<button type="button" class="indicator-pill em-conn-badge"></button>`).appendTo(
				section.head,
			);
			// the heading itself folds the section; the badge only checks again
			$badge.on("click keydown", (event) => {
				if (event.type === "keydown" && event.key !== "Enter" && event.key !== " ") return;
				event.preventDefault();
				event.stopPropagation();
				show_connection_status(frm, true);
			});
		}
		const $body = $(section.wrapper).find(".section-body").first();
		let $message = $body.children(".em-conn-message");
		if (!$message.length) $message = $(`<div class="em-conn-message small"></div>`);
		$message.prependTo($body); // always first, above the Drive help text
		parts[key] = { $badge, $message };
	});

	const render = (key, state, message) => {
		const part = parts[key];
		if (!part) return;
		const badge = CONNECTION_BADGES[state] || CONNECTION_BADGES.error;
		part.$badge
			.attr("class", `indicator-pill em-conn-badge ${badge.color}`)
			.attr("title", __("Click to check again"))
			.text(badge.label);
		part.$message
			.toggleClass("text-danger", state === "error")
			.toggleClass("text-success", state === "ok")
			.toggleClass("text-muted", state !== "error" && state !== "ok")
			.text(message || "");
	};

	Object.keys(parts).forEach((key) => render(key, "checking", __("Checking the connection...")));
	frappe
		.xcall("hrms.monitoring.api.connection_status", { refresh: refresh ? 1 : 0 })
		.then((status) => {
			Object.keys(parts).forEach((key) => {
				const result = status[key] || {};
				render(key, result.state, result.message);
			});
		})
		.catch(() =>
			Object.keys(parts).forEach((key) => render(key, "error", __("Could not check the connection."))),
		);
}

// Slack checkboxes: 3 across when there is room, 2 + 1 when narrower, 1 per row on a phone.
// !important: Frappe's own column and control styles would otherwise size these elements.
function add_settings_style() {
	if (document.getElementById("em-monitoring-settings-style")) return;
	$(`<style id="em-monitoring-settings-style">
		.em-slack-checks { flex: 0 0 100% !important; width: 100% !important; max-width: 100% !important;
			display: flex !important; flex-wrap: wrap; column-gap: 30px; padding: 0 var(--padding-md, 15px); }
		.em-slack-checks > * { flex: 1 1 200px !important; min-width: 0; width: auto !important;
			max-width: none !important; }
		/* the eye in secret fields: no focus box around it after a click */
		.em-password-eye, .em-password-eye:focus, .em-password-eye:focus-visible, .em-password-eye:active {
			outline: none !important; box-shadow: none !important; border: 0 !important; background: none !important; }
		/* Drive / Slack status badge beside the section heading, and its reason line */
		.em-conn-badge { margin-left: 10px; border: 0; cursor: pointer; vertical-align: middle; }
		.em-conn-message { flex: 0 0 100% !important; width: 100%; margin-bottom: 10px;
			padding: 0 var(--padding-md, 15px); }
	</style>`).appendTo(document.head);
}

// The eye button inside a secret field. A saved secret is never sent to the browser (the field
// only holds "*****"): to see it, the Administrator password is entered in a dialog, and only
// then is it shown in the field. A value being typed (not saved yet) is shown or hidden at once.
function setup_password_eye(frm, control, fieldname) {
	add_settings_style();
	const $control_input = control.$input.closest(".control-input");
	// Frappe's own eye only shows on an empty or freshly typed field; ours is always there.
	if (control.toggle_password) control.toggle_password.css("display", "none");
	$control_input.find(".em-password-eye").remove();

	let shown = false;
	const $eye = $(`<button type="button" class="toggle-password em-password-eye"
		title="${__("Show Password")}" aria-label="${__("Show Password")}"
		style="background: none; border: 0; padding: 0;">
		${frappe.utils.icon("eye", "sm")}
	</button>`).appendTo($control_input);

	const set_shown = (value) => {
		shown = value;
		control.$input.attr("type", shown ? "text" : "password");
		$eye.html(frappe.utils.icon(shown ? "eye-off" : "eye", "sm"));
		$eye.attr("title", shown ? __("Hide Password") : __("Show Password"));
	};
	const is_saved_mask = (value) => !!value && /^\*+$/.test(value);

	$eye.on("click", () => {
		const typed = control.$input.val();
		if (shown) {
			// hide again; a revealed saved password goes back to its mask
			if (is_saved_mask(frm.doc[fieldname])) control.$input.val(frm.doc[fieldname]);
			return set_shown(false);
		}
		if (!is_saved_mask(typed)) return set_shown(true); // empty or typed now: nothing secret to fetch
		if (frm.is_dirty()) {
			frappe.msgprint(__("Save or reload the settings first."));
			return;
		}
		ask_admin_password({
			title: __("Show {0}", [__(control.df.label)]),
			primary_label: __("Show"),
			method: "hrms.monitoring.api.reveal_secret",
			args: { fieldname },
			on_success: (secret) => {
				if (!secret) {
					frappe.msgprint(__("Nothing is saved in {0}.", [__(control.df.label)]));
					return;
				}
				control.$input.val(secret); // display only: the saved value is not changed
				set_shown(true);
			},
		});
	});
}

// Dialog asking for the Administrator account's password; `method` checks it on the server and
// its answer goes to on_success. Cancel on the left, the action on the right.
function ask_admin_password({ title, primary_label, method, args, on_success }) {
	const dialog = new frappe.ui.Dialog({
		title,
		size: "small",
		fields: [
			{
				fieldname: "admin_password",
				fieldtype: "Password",
				label: __("Admin Password"),
				reqd: 1,
				description: __("The Monitoring admin password. Ask your administrator for it."),
			},
		],
		secondary_action_label: __("Cancel"),
		secondary_action: () => dialog.hide(),
		primary_action_label: primary_label,
		primary_action: ({ admin_password }) => {
			dialog.disable_primary_action();
			frappe
				.xcall(method, { ...(args || {}), password: admin_password })
				.then((result) => {
					dialog.hide();
					on_success(result);
				})
				.catch(() => {
					dialog.set_value("admin_password", "");
					dialog.fields_dict.admin_password.$input.trigger("focus");
				})
				.finally(() => dialog.enable_primary_action());
		},
	});
	// an existing password, not a new one: no strength bar or hints
	dialog.fields_dict.admin_password.disable_password_checks();
	dialog.$wrapper.find(".modal-body").css({ "min-height": "auto", "padding-bottom": "0" });
	dialog.standard_actions.css({ width: "100%" });
	dialog.get_secondary_btn().css({ "margin-right": "auto" });
	dialog.show();
	dialog.$wrapper.one("shown.bs.modal", () => dialog.fields_dict.admin_password.$input.trigger("focus"));
}

// One small line right under the "Work Day Starts At" input: the server's time now, in the site's
// time zone (the zone the hour is read in), so HR can pick the right hour. Ticks every second.
function show_work_day_clock(frm) {
	const field = frm.fields_dict.day_start_hour;
	if (!field || !field.$input) return;
	const $control_input = field.$input.closest(".control-input");
	let $clock = $control_input.siblings(".em-work-day-clock");
	if (!$clock.length) {
		$clock = $(`<div class="em-work-day-clock small text-muted" style="margin-top: 6px"></div>`).insertAfter(
			$control_input,
		);
	}
	const site_tz = (frappe.boot.time_zone && frappe.boot.time_zone.system) || "UTC";
	const esc = frappe.utils.escape_html;
	const render = () => {
		const now = moment().tz(site_tz);
		$clock.html(
			`${frappe.utils.icon("clock", "xs")} ${__("Server time now")}: <b>${esc(now.format("hh:mm A"))}</b> (${esc(
				site_tz,
			)})`,
		);
	};
	render();
	clearInterval(frm.__em_clock_timer);
	frm.__em_clock_timer = setInterval(() => {
		if (!document.body.contains($clock.get(0))) return clearInterval(frm.__em_clock_timer);
		render();
	}, 1000);
}
