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

	upload_mode(frm) {
		show_upload_status(frm);
	},

	upload_interval_seconds(frm) {
		show_upload_status(frm);
	},

	slack_employees_mode(frm) {
		show_slack_employees(frm);
	},

	slack_employees(frm) {
		show_slack_employees(frm);
	},

	upload_times_add(frm) {
		add_row_delete_buttons(frm);
	},

	drive_upload_times_add(frm) {
		add_row_delete_buttons(frm, "drive_upload_times");
	},

	drive_upload_mode(frm) {
		show_drive_upload_status(frm);
	},

	drive_upload_interval_seconds(frm) {
		show_drive_upload_status(frm);
	},

	// "Upload Now" of Google Drive Upload: every screenshot held on the server moves to Drive now.
	drive_upload_now(frm) {
		frappe.confirm(__("Move every screenshot kept on the server to Google Drive now?"), () =>
			frappe.xcall("hrms.monitoring.api.request_drive_upload_now").then((r) => {
				frappe.msgprint({
					title: __("Upload Now"),
					indicator: "green",
					message: __("{0} screenshot(s) are being moved to Google Drive now.", [r.waiting]),
				});
				show_drive_upload_status(frm);
			}),
		);
	},

	// "Upload Now": every laptop that is on sends all the data it has saved.
	upload_now(frm) {
		frappe.confirm(
			__("Ask every laptop to send all the work data it has saved now?"),
			() =>
				frappe.xcall("hrms.monitoring.api.request_upload_now").then((r) =>
					frappe.msgprint({
						title: __("Upload Now"),
						indicator: "green",
						message: __(
							"{0} laptop(s) are on now and will send their data within about a minute. Laptops that are off send it when they are next switched on.",
							[r.online],
						),
					}),
				),
		);
	},

	refresh(frm) {
		show_work_day_clock(frm);
		show_upload_status(frm);
		show_drive_upload_status(frm);
		add_row_delete_buttons(frm);
		add_row_delete_buttons(frm, "drive_upload_times");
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
		show_slack_employees(frm);
		show_slack_bot_setup(frm);
		show_ai_keys(frm);
		show_employee_upload_button(frm);
		remember_saved_settings(frm);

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

const SECRET_FIELDS = [
	"signout_password",
	"drive_client_secret",
	"drive_refresh_token",
	"slack_webhook_url",
	"slack_bot_token",
	"slack_signing_secret",
];

// A badge beside the "Google Drive" and "Slack Reports" headings: green when it works, red when
// it does not, gray when not set up. The reason is a line at the top of the section. Clicking the
// badge checks again now (otherwise the server reuses a check up to 5 minutes old).
const CONNECTION_SECTIONS = { drive: "drive_section", slack: "slack_section", slack_bot: "slack_bot_section" };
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
			show_ai_key_statuses(frm, (status.slack_bot || {}).keys);
		})
		.catch(() =>
			Object.keys(parts).forEach((key) => render(key, "error", __("Could not check the connection."))),
		);
}

frappe.ui.form.on("Monitoring Upload Time", {
	// used by both Upload Times tables (Laptop Data Upload and Google Drive Upload)
	upload_time(frm) {
		show_upload_status(frm);
		show_drive_upload_status(frm);
	},
	// Frappe fires "<table>_remove" on the child doctype, not on the parent form.
	upload_times_remove(frm) {
		show_upload_status(frm);
	},
	drive_upload_times_remove(frm) {
		show_drive_upload_status(frm);
	},
});

// "Google Drive Upload": like Laptop Data Upload, for the second step: screenshots held on the
// server move to Google Drive at the Upload Times, every "Upload Every" seconds, or on "Upload Now";
// with nothing set, each one goes straight to Drive.
function show_drive_upload_status(frm) {
	add_settings_style();
	const section = frm.fields_dict.drive_upload_section;
	if (!section || !section.head) return;
	let $badge = section.head.find(".em-drive-upload-badge");
	if (!$badge.length) {
		$badge = $(`<span class="indicator-pill em-conn-badge em-drive-upload-badge"></span>`).appendTo(section.head);
	}
	const $body = $(section.wrapper).find(".section-body").first();
	let $message = $body.children(".em-conn-message");
	if (!$message.length) $message = $(`<div class="em-conn-message small text-muted"></div>`);
	$message.prependTo($body);

	const mode = frm.doc.drive_upload_mode === "Upload Every" ? "Upload Every" : "Upload Times";
	let $modes = $body.children(".em-upload-modes");
	if (!$modes.length) {
		$modes = $(`<div class="em-upload-modes"><div class="em-upload-pill" role="tablist"></div></div>`);
		const $pill = $modes.children(".em-upload-pill");
		UPLOAD_MODES.forEach(({ value, label }) => {
			$(`<button type="button" class="btn btn-sm em-upload-mode" role="tab"></button>`)
				.attr("data-mode", value)
				.text(label)
				.on("click", () => {
					if (frm.doc.drive_upload_mode !== value) frm.set_value("drive_upload_mode", value);
				})
				.appendTo($pill);
		});
	}
	$modes.insertAfter($message);
	$modes.find(".em-upload-mode").each(function () {
		const active = $(this).attr("data-mode") === mode;
		$(this).toggleClass("active", active).attr("aria-selected", active ? "true" : "false");
	});

	const button = frm.fields_dict.drive_upload_now;
	if (button && button.wrapper) {
		$(button.wrapper)
			.appendTo($body)
			.css({ "flex-basis": "100%", width: "100%", "padding-left": "var(--padding-md, 15px)", "padding-right": "var(--padding-md, 15px)" });
	}

	const seconds = mode === "Upload Every" ? cint(frm.doc.drive_upload_interval_seconds) : 0;
	const times = (mode === "Upload Times" ? frm.doc.drive_upload_times || [] : [])
		.map((row) => row.upload_time)
		.filter(Boolean)
		.sort()
		.map((t) => moment(t, "HH:mm:ss").format("hh:mm A"));
	const scheduled = seconds > 0 || times.length > 0;
	const when = seconds > 0 ? __("every {0}", [format_every(seconds)]) : __("every day at {0}", [times.join(", ")]);
	const badge = CONNECTION_BADGES[scheduled ? "ok" : "not_set"];
	$badge.attr("class", `indicator-pill em-conn-badge em-drive-upload-badge ${badge.color}`).text(badge.label);
	$message.text(
		scheduled
			? __("Screenshots wait on the server and move to Google Drive {0}.", [when])
			: __("Nothing set: each screenshot goes straight to Google Drive as it arrives."),
	);
	// how many wait on the server now, and the last move (from the server)
	frappe.xcall("hrms.monitoring.api.drive_upload_status").then((r) => {
		if (!r) return;
		const extra = !r.drive_configured
			? __("Google Drive is not set up yet: screenshots stay on the server until it is.")
			: __("Waiting on the server: {0} screenshot(s). Last moved: {1}.", [
					r.waiting,
					r.last_at ? frappe.datetime.prettyDate(r.last_at) : __("never"),
				]);
		$message.text(`${$message.text().split(" · ")[0]} · ${extra}`);
	});
}

// Slack Reports: two buttons choosing whose reports are sent: "All Employees" (every active
// employee, new ones included) or "Selected Employees" (only the ones picked in the box under it).
const SLACK_EMPLOYEE_MODES = [
	{ value: "All Employees", label: __("All Employees") },
	{ value: "Selected Employees", label: __("Selected Employees") },
];

function show_slack_employees(frm) {
	const field = frm.fields_dict.slack_employees;
	const checks = frm.fields_dict.slack_monthly_enabled;
	if (!field || !field.wrapper || !checks || !checks.wrapper) return;
	add_settings_style();
	const $body = $(checks.wrapper).closest(".section-body");
	let $block = $body.children(".em-slack-employees");
	if (!$block.length) {
		$block = $(`<div class="em-slack-employees">
			<div class="em-slack-employees-label">${__("Send Reports For")}</div>
			<div class="em-upload-pill" role="tablist"></div></div>`);
		const $pill = $block.children(".em-upload-pill");
		SLACK_EMPLOYEE_MODES.forEach(({ value, label }) => {
			$(`<button type="button" class="btn btn-sm em-upload-mode" role="tab"></button>`)
				.attr("data-mode", value)
				.text(label)
				.on("click", () => {
					if ((frm.doc.slack_employees_mode || "All Employees") !== value)
						frm.set_value("slack_employees_mode", value);
				})
				.appendTo($pill);
		});
	}
	$block.appendTo($body);
	// the employee picker goes under the buttons, across the section
	$(field.wrapper)
		.appendTo($body)
		.css({ "flex-basis": "100%", width: "100%", "padding-left": "var(--padding-md, 15px)", "padding-right": "var(--padding-md, 15px)" });
	const mode = frm.doc.slack_employees_mode === "Selected Employees" ? "Selected Employees" : "All Employees";
	$block.find(".em-upload-mode").each(function () {
		const active = $(this).attr("data-mode") === mode;
		$(this).toggleClass("active", active).attr("aria-selected", active ? "true" : "false");
	});
	let $hint = $block.children(".em-slack-employees-hint");
	if (!$hint.length) $hint = $(`<div class="em-slack-employees-hint small text-muted"></div>`).appendTo($block);
	const count = (frm.doc.slack_employees || []).filter((row) => row.employee).length;
	$hint.text(
		mode === "All Employees"
			? __("Reports are sent for every active employee, including employees added later.")
			: count
				? __("Reports are sent only for the {0} employee(s) chosen below.", [count])
				: __("Choose the employees below. Until one is chosen, no reports are sent."),
	);
}

// Slack AI Bot: the setup steps across the top of the section, with a button that copies the Slack
// app manifest (name, permissions and this site's event address), so nothing is typed by hand.
function show_slack_bot_setup(frm) {
	const help = frm.fields_dict.slack_bot_help;
	if (!help || !help.$wrapper) return;
	help.$wrapper
		.prependTo(help.$wrapper.closest(".section-body"))
		.css({ "flex-basis": "100%", width: "100%", padding: "0 var(--padding-md, 15px)" });

	// The checkbox on its own line, then Bot Token | Signing Secret, the AI Keys table across the
	// section, and the other checkboxes two per row. A grid, so both inputs of a row start at the same height even when a help
	// text wraps. Moving the controls' own elements keeps their events.
	add_settings_style();
	const $section_body = help.$wrapper.closest(".section-body");
	let $grid = $section_body.children(".em-bot-grid");
	if (!$grid.length) $grid = $(`<div class="em-bot-grid"></div>`).insertAfter(help.$wrapper);
	$grid.append(
		[
			"slack_bot_enabled",
			"slack_bot_token",
			"slack_signing_secret",
			"ai_keys",
			"slack_bot_task_messages",
			"slack_bot_daily_enabled",
			"slack_bot_weekly_enabled",
			"slack_bot_monthly_enabled",
			"slack_bot_report_time",
		].map((fieldname) => frm.fields_dict[fieldname].wrapper),
	);

	if (help.$wrapper.children(".em-bot-help").length) return;
	const $help = $(`<div class="em-bot-help small text-muted" style="margin-bottom: 16px">
		<div>${__(
			"Employees chat with the bot in a private Slack message. Each one sees only their own work hours, attendance, leave and tasks. Their question and that data are sent to the chosen AI (Claude or Gemini) to write the answer.",
		)}</div>
		<div style="margin-top: 6px"><b>${__("Gemini's free tier is for tests only:")}</b> ${__(
			"Google may read what is sent and use it to improve its products. Before real employees use the bot, turn on billing for every Gemini key or use Claude keys.",
		)}</div>
		<ol style="padding-left: 18px; margin: 8px 0">
			<li>${__("Press Copy Slack App Manifest. Open api.slack.com/apps > Create New App > From a manifest, and paste it.")}</li>
			<li>${__("In Slack, press Install to Workspace. Copy the Bot User OAuth Token (OAuth & Permissions) and the Signing Secret (Basic Information) into the fields below.")}</li>
			<li>${__("Create an AI key: Gemini at aistudio.google.com/apikey, or Claude at platform.claude.com. Add it to AI Keys below with the AI Model that matches it; add more keys as a backup. Turn the bot on and press Save.")}</li>
			<li>${__("Back in Slack, open Event Subscriptions and verify the Request URL (Retry), then save.")}</li>
		</ol>
		<div style="margin-bottom: 8px">${__("Request URL")}: <code class="em-bot-url"></code></div>
		<button type="button" class="btn btn-default btn-sm">${__("Copy Slack App Manifest")}</button>
	</div>`).appendTo(help.$wrapper);
	frappe.xcall("hrms.monitoring.api.slack_bot_setup").then((setup) => {
		$help.find(".em-bot-url").text(setup.events_url);
		$help.find("button").on("click", () => frappe.utils.copy_to_clipboard(setup.manifest));
	});
}

// AI Keys: a saved key shows as dots and its last 4 characters, and Status as a green or red pill.
function show_ai_keys(frm) {
	const grid = frm.fields_dict.ai_keys && frm.fields_dict.ai_keys.grid;
	if (!grid) return;
	const formatters = {
		// never the key itself, also while a new one is typed but not saved yet
		api_key: (value) => (value ? "••••••••" : ""),
		status: (value) =>
			value
				? `<span class="indicator-pill ${value === "Active" ? "green" : value.includes("limit") ? "orange" : "red"}">${__(value)}</span>`
				: "",
	};
	Object.entries(formatters).forEach(([fieldname, formatter]) => {
		const df = frappe.meta.get_docfield("Monitoring AI Key", fieldname);
		if (df) df.formatter = formatter;
	});
	if (!grid.__em_ai_keys_wrapped) {
		grid.__em_ai_keys_wrapped = true;
		const refresh = grid.refresh.bind(grid);
		grid.refresh = (...args) => {
			const result = refresh(...args);
			draw_ai_keys(grid);
			return result;
		};
		// these are keys, not passwords: no strength bar while typing
		grid.wrapper.on("focusin", () =>
			(grid.grid_rows || []).forEach((row) => {
				const control = row.on_grid_fields_dict && row.on_grid_fields_dict.api_key;
				if (control && control.disable_password_checks) control.disable_password_checks();
			}),
		);
	}
	add_row_delete_buttons(frm, "ai_keys");
	grid.refresh();
}

function draw_ai_keys(grid) {
	(grid.grid_rows || []).forEach((row) => {
		if (!row || !row.doc || !row.columns || !row._format_static_value) return;
		if (!row.__em_ai_key) {
			row.__em_ai_key = true;
			const format = row._format_static_value.bind(row);
			row._format_static_value = (value, df, doc) => {
				const text = format(value, df, doc);
				const saved = df.fieldname === "api_key" && /^\*+$/.test(value || "") && row.doc.key_hint;
				return saved ? `${text}${frappe.utils.escape_html(row.doc.key_hint)}` : text;
			};
		}
		row.refresh_field("api_key");
	});
}

// Status is worked out on the server and can change at any time, so it is not part of the form's data.
function show_ai_key_statuses(frm, statuses) {
	const grid = frm.fields_dict.ai_keys && frm.fields_dict.ai_keys.grid;
	if (!grid || !statuses) return;
	(grid.grid_rows || []).forEach((row) => {
		if (!row || !row.doc || !(row.doc.name in statuses)) return;
		row.doc.status = statuses[row.doc.name];
		row.refresh_field("status");
	});
}

// Data Retention: its own "Save" for the two "Keep ... For (days)" values (Administrator password,
// the rest of the form is not saved), then "Employee Data Upload", which opens a card with a row per
// active employee: ID, name, when HRMS last received their data, and an "Upload Now" button that
// asks only that employee's laptop to send all its saved data at once. An offline laptop gives an
// error instead (nothing is queued).
function show_employee_upload_button(frm) {
	const section = frm.fields_dict.retention_section;
	if (!section || !section.wrapper) return;
	add_settings_style();
	const $body = $(section.wrapper).find(".section-body").first();
	if ($body.children(".em-retention-save").length) return;

	const $save = $(`<div class="em-retention-save">
		<button type="button" class="btn btn-primary btn-sm">${__("Save")}</button>
		<span class="small text-muted">${__("Saves only the two values above.")}</span></div>`).appendTo($body);
	$save.find("button").on("click", () => save_retention(frm));

	// "Employee Data Upload": its own collapsible section at the end (like "Desktop App Update");
	// the employee list loads each time the section is opened.
	const upload = frm.fields_dict.employee_upload_html;
	const upload_section = frm.fields_dict.employee_upload_section;
	if (!upload || !upload.$wrapper || !upload_section) return;
	const $row = $(`<div class="em-employee-upload">
		<div class="small text-muted">${__(
			"Bring one employee's saved data (reports and screenshots) to HRMS now, without waiting for an Upload Time.",
		)}</div>
		<div class="em-emp-card"></div></div>`);
	upload.$wrapper.empty().append($row);
	const $card = $row.find(".em-emp-card");
	const load_if_open = () =>
		setTimeout(() => {
			if (!upload_section.is_collapsed || !upload_section.is_collapsed()) load_employee_rows($card);
		});
	$(upload_section.head).on("click", load_if_open);
	load_if_open();
	$card.on("click", ".em-emp-refresh", () => load_employee_rows($card));
	$card.on("click", ".em-emp-upload", function () {
		const $button = $(this);
		const employee = $button.attr("data-employee");
		const name = $button.attr("data-name");
		$button.prop("disabled", true).text(__("Asking..."));
		frappe
			.xcall("hrms.monitoring.api.request_employee_upload", { employee })
			.then(() => {
				$button.text(__("Requested"));
				frappe.show_alert(
					{
						message: __("{0}'s laptop is sending its data now. It shows here within about a minute; press Refresh.", [name]),
						indicator: "green",
					},
					8,
				);
			})
			.catch(() => $button.prop("disabled", false).text(__("Upload Now")));
	});
}

function save_retention(frm) {
	const keep_detail_days = cint(frm.doc.keep_detail_days);
	const keep_summary_days = cint(frm.doc.keep_summary_days);
	ask_admin_password({
		title: __("Save Data Retention"),
		primary_label: __("Save"),
		method: "hrms.monitoring.api.save_retention",
		args: { keep_detail_days, keep_summary_days },
		on_success: () => {
			if (frm.__em_saved_copy) {
				frm.__em_saved_copy.keep_detail_days = keep_detail_days;
				frm.__em_saved_copy.keep_summary_days = keep_summary_days;
			}
			// Saved on the server. If nothing else in the form was changed, it is no longer "Not Saved";
			// other unsaved changes stay for the form's own Save.
			if (frm.is_dirty() && !other_unsaved_changes(frm)) {
				frm.doc.__unsaved = 0;
				frm.refresh_header();
			}
			frappe.show_alert({ message: __("Data Retention saved."), indicator: "green" }, 5);
		},
	});
}

// A copy of the saved form, to tell whether anything besides the retention values was changed.
function settings_snapshot(doc) {
	const copy = {};
	Object.keys(doc).forEach((key) => {
		if (key.startsWith("__") || ["modified", "keep_detail_days", "keep_summary_days"].includes(key)) return;
		const value = doc[key];
		copy[key] = Array.isArray(value)
			? value.map((row) => Object.fromEntries(Object.entries(row).filter(([k]) => !k.startsWith("__") && !["modified", "status", "key_hint"].includes(k))))
			: value;
	});
	return copy;
}

function remember_saved_settings(frm) {
	if (!frm.is_dirty()) frm.__em_saved_copy = { ...settings_snapshot(frm.doc), keep_detail_days: frm.doc.keep_detail_days, keep_summary_days: frm.doc.keep_summary_days };
}

function other_unsaved_changes(frm) {
	if (!frm.__em_saved_copy) return true;
	const { keep_detail_days, keep_summary_days, ...saved } = frm.__em_saved_copy;
	return JSON.stringify(settings_snapshot(frm.doc)) !== JSON.stringify(saved);
}

function load_employee_rows($card) {
	$card.html(`<div class="text-muted small em-emp-empty">${__("Loading...")}</div>`);
	frappe.xcall("hrms.monitoring.api.employee_upload_list").then((rows) => {
		const esc = (value) => frappe.utils.escape_html(value || "");
		const received = (value) =>
			value
				? `${esc(frappe.datetime.str_to_user(value))}<div class="text-muted small">${esc(frappe.datetime.prettyDate(value))}</div>`
				: `<span class="text-muted">${__("Nothing received yet")}</span>`;
		const status = (row) =>
			!row.has_laptop
				? `<span class="indicator-pill gray">${__("No Laptop")}</span>`
				: row.online
					? `<span class="indicator-pill green">${__("Online")}</span>`
					: `<span class="indicator-pill red">${__("Offline")}</span>`;
		const body = (rows || [])
			.map(
				(row, index) => `<tr>
					<td class="text-muted">${index + 1}</td>
					<td>${esc(row.employee)}</td>
					<td class="bold">${esc(row.employee_name)}</td>
					<td>${received(row.last_data_at)}</td>
					<td>${status(row)}</td>
					<td class="text-right">
						<button type="button" class="btn btn-primary btn-xs em-emp-upload" data-employee="${esc(row.employee)}"
							data-name="${esc(row.employee_name)}" ${row.has_laptop ? "" : "disabled"}>${__("Upload Now")}</button>
					</td></tr>`,
			)
			.join("");
		$card.html(`
			<div class="em-emp-card-head">
				<span class="bold">${__("Employees")} (${(rows || []).length})</span>
				<button type="button" class="btn btn-default btn-xs em-emp-refresh">${__("Refresh")}</button>
			</div>
			<div class="em-emp-table-wrap"><table class="table table-sm em-emp-table">
				<thead><tr>
					<th>#</th><th>${__("Employee ID")}</th><th>${__("Name")}</th>
					<th>${__("Last Data Received")}</th><th>${__("Laptop")}</th><th></th>
				</tr></thead>
				<tbody>${body || `<tr><td colspan="6" class="text-muted text-center">${__("No active employees.")}</td></tr>`}</tbody>
			</table></div>`);
	});
}

// Upload Times table: a remove (bin) button next to each row's edit pencil.
function add_row_delete_buttons(frm, fieldname = "upload_times") {
	const grid = frm.fields_dict[fieldname] && frm.fields_dict[fieldname].grid;
	if (!grid) return;
	add_settings_style();
	if (!grid.__em_delete_wrapped) {
		// The grid redraws its rows on every refresh; put the buttons back each time.
		const refresh = grid.refresh.bind(grid);
		grid.refresh = (...args) => {
			const result = refresh(...args);
			setTimeout(() => draw_row_delete_buttons(frm, grid));
			return result;
		};
		grid.__em_delete_wrapped = true;
	}
	draw_row_delete_buttons(frm, grid);
}

function draw_row_delete_buttons(frm, grid) {
	const editable = grid.is_editable ? grid.is_editable() : true;
	(grid.grid_rows || []).forEach((row) => {
		if (!row || !row.row) return;
		const $pencil = row.row.find(".btn-open-row").first();
		if (!$pencil.length) return;
		const $cell = $pencil.parent();
		$cell.addClass("em-row-actions");
		let $button = $cell.find(".em-row-delete");
		if (!editable) {
			$button.remove();
			return;
		}
		if ($button.length) return;
		$button = $(`<div class="em-row-delete" role="button" title="${__("Remove")}">
			<a>${frappe.utils.icon("delete", "xs")}</a></div>`);
		$button.on("click", (e) => {
			e.preventDefault();
			e.stopPropagation();
			row.remove();
			show_upload_status(frm);
			show_drive_upload_status(frm);
		});
		$pencil.after($button);
	});
}

// "Laptop Data Upload": a badge beside the heading like Google Drive / Slack (green when the
// chosen mode is set up, gray when laptops only send on Check In and sign-out), a line
// saying when laptops send, two buttons choosing the mode ("Upload Every (Seconds)" or "Upload
// Times": only the chosen one is used and shown), and "Upload Now" across the end of the section.
const UPLOAD_MODES = [
	{ value: "Upload Every", label: __("Upload Every (Seconds)") },
	{ value: "Upload Times", label: __("Upload Times") },
];

function show_upload_status(frm) {
	add_settings_style();
	const section = frm.fields_dict.upload_section;
	if (!section || !section.head) return;
	let $badge = section.head.find(".em-upload-badge");
	if (!$badge.length) {
		$badge = $(`<span class="indicator-pill em-conn-badge em-upload-badge"></span>`).appendTo(section.head);
	}
	const $body = $(section.wrapper).find(".section-body").first();
	let $message = $body.children(".em-conn-message");
	if (!$message.length) $message = $(`<div class="em-conn-message small text-muted"></div>`);
	$message.prependTo($body);

	const mode = frm.doc.upload_mode === "Upload Every" ? "Upload Every" : "Upload Times";
	let $modes = $body.children(".em-upload-modes");
	if (!$modes.length) {
		// Full-width row, so the fields start below it; the grey pill inside is only as wide as its buttons.
		$modes = $(`<div class="em-upload-modes"><div class="em-upload-pill" role="tablist"></div></div>`);
		const $pill = $modes.children(".em-upload-pill");
		UPLOAD_MODES.forEach(({ value, label }) => {
			$(`<button type="button" class="btn btn-sm em-upload-mode" role="tab"></button>`)
				.attr("data-mode", value)
				.text(label)
				.on("click", () => {
					if (frm.doc.upload_mode !== value) frm.set_value("upload_mode", value);
				})
				.appendTo($pill);
		});
	}
	$modes.insertAfter($message);
	$modes.find(".em-upload-mode").each(function () {
		const active = $(this).attr("data-mode") === mode;
		$(this).toggleClass("active", active).attr("aria-selected", active ? "true" : "false");
	});

	const button = frm.fields_dict.upload_now;
	if (button && button.wrapper) {
		$(button.wrapper)
			.appendTo($body)
			.css({ "flex-basis": "100%", width: "100%", "padding-left": "var(--padding-md, 15px)", "padding-right": "var(--padding-md, 15px)" });
	}

	const seconds = mode === "Upload Every" ? cint(frm.doc.upload_interval_seconds) : 0;
	const times = (mode === "Upload Times" ? frm.doc.upload_times || [] : [])
		.map((row) => row.upload_time)
		.filter(Boolean)
		.sort()
		.map((t) => moment(t, "HH:mm:ss").format("hh:mm A"));
	const parts = [];
	if (seconds > 0) parts.push(__("every {0} while the employee is working", [format_every(seconds)]));
	if (times.length) parts.push(__("every day at {0}", [times.join(", ")]));
	parts.push(__("on Check In and sign-out"));
	const badge = CONNECTION_BADGES[seconds > 0 || times.length ? "ok" : "not_set"];
	$badge.attr("class", `indicator-pill em-conn-badge em-upload-badge ${badge.color}`).text(badge.label);
	$message.text(__("Laptops send their data: {0}.", [parts.join("; ")]));
}

function format_every(seconds) {
	if (seconds % 3600 === 0) return seconds === 3600 ? __("hour") : __("{0} hours", [seconds / 3600]);
	if (seconds % 60 === 0) return seconds === 60 ? __("minute") : __("{0} minutes", [seconds / 60]);
	return __("{0} seconds", [seconds]);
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
		/* Slack AI Bot: inputs two per row, one per row on a phone */
		.em-bot-grid { flex: 0 0 100% !important; width: 100% !important; max-width: 100% !important;
			display: grid !important; grid-template-columns: repeat(2, minmax(0, 1fr)); column-gap: 30px;
			align-items: start; padding: 0 var(--padding-md, 15px); }
		.em-bot-grid > * { min-width: 0; width: auto !important; max-width: none !important; }
		.em-bot-grid > [data-fieldname="slack_bot_enabled"], .em-bot-grid > [data-fieldname="ai_keys"] { grid-column: 1 / -1; }
		@media (max-width: 767px) { .em-bot-grid { grid-template-columns: minmax(0, 1fr); } }
		/* the eye in secret fields: no focus box around it after a click */
		.em-password-eye, .em-password-eye:focus, .em-password-eye:focus-visible, .em-password-eye:active {
			outline: none !important; box-shadow: none !important; border: 0 !important; background: none !important; }
		/* Drive / Slack status badge beside the section heading, and its reason line */
		.em-conn-badge { margin-left: 10px; border: 0; cursor: pointer; vertical-align: middle; }
		.em-conn-message { flex: 0 0 100% !important; width: 100%; margin-bottom: 10px;
			padding: 0 var(--padding-md, 15px); }
		/* Laptop Data Upload: the two mode buttons, as one segmented switch */
		.em-upload-modes { flex: 0 0 100% !important; width: 100%; margin-bottom: 16px;
			padding: 0 var(--padding-md, 15px); }
		.em-upload-pill { display: inline-flex; flex-wrap: wrap; gap: 4px; padding: 4px; max-width: 100%;
			background: var(--control-bg, #f4f5f6); border-radius: var(--border-radius-md, 8px); }
		.em-upload-mode { border: 0 !important; background: transparent; color: var(--text-muted);
			box-shadow: none !important; padding: 6px 14px; border-radius: var(--border-radius, 6px); }
		.em-upload-mode:hover { color: var(--text-color); }
		/* Upload Every: input and its help text use the full width of the section */
		.frappe-control[data-fieldname="upload_interval_seconds"],
		.frappe-control[data-fieldname="drive_upload_interval_seconds"] { max-width: 100% !important; width: 100%; }
		.em-upload-mode.active { background: var(--fg-color, #fff); color: var(--text-color);
			font-weight: 600; box-shadow: var(--shadow-sm, 0 1px 2px rgba(0, 0, 0, 0.1)) !important; }
		.em-retention-save, .em-employee-upload { flex: 0 0 100% !important; width: 100%;
			padding: 4px var(--padding-md, 15px) 12px; }
		.em-retention-save { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
		.em-employee-upload { padding: 0; }
		.em-emp-card { margin-top: 12px; margin-bottom: 24px; border: 1px solid var(--border-color);
			border-radius: var(--border-radius-md, 8px); background: var(--card-bg, #fff); overflow: hidden; }
		.em-emp-card-head { display: flex; align-items: center; justify-content: space-between;
			padding: 10px 14px; border-bottom: 1px solid var(--border-color); background: var(--subtle-fg, #f8f8f8); }
		.em-emp-table-wrap { max-height: 420px; overflow: auto; }
		.em-emp-table { margin: 0; }
		.em-emp-table th { position: sticky; top: 0; background: var(--card-bg, #fff); z-index: 1;
			font-weight: 500; color: var(--text-muted); white-space: nowrap; }
		.em-emp-table td, .em-emp-table th { padding: 10px 14px !important; vertical-align: middle !important; }
		.em-emp-empty { padding: 16px 14px; }
		.em-slack-employees { flex: 0 0 100% !important; width: 100%; margin: 4px 0 12px;
			padding: 0 var(--padding-md, 15px); }
		.em-slack-employees-label { font-size: var(--text-sm, 13px); color: var(--text-color); margin-bottom: 8px; }
		.em-slack-employees-hint { margin-top: 8px; }
		/* Upload Times rows: edit pencil and remove bin side by side */
		.em-row-actions { display: flex !important; align-items: center; justify-content: center;
			gap: 6px; max-width: 64px !important; flex: 0 0 64px !important; }
		.em-row-delete { cursor: pointer; line-height: unset; display: flex; align-items: center; }
		.em-row-delete a { display: flex; }
		.em-row-delete:hover .icon { stroke: var(--red-500, #e03636); }
		.frappe-control[data-fieldname="upload_times"] .grid-heading-row .col:last-child,
		.frappe-control[data-fieldname="drive_upload_times"] .grid-heading-row .col:last-child {
			max-width: 64px !important; flex: 0 0 64px !important; }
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
