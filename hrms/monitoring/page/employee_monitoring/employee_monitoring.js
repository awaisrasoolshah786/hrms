// Employee Monitoring: today's activity for every employee, and one employee's report and
// screenshots (/desk/employee-monitoring/<Employee ID>). Data comes through hrms.monitoring.api,
// which allows only HR Manager / System Manager. Screenshot images are read through HRMS.
//
// Built from the desk's own components (stat cards, DataTable, badges, avatars, progress bars,
// empty states), so it looks like the rest of HRMS.

const API = "hrms.monitoring.api";

frappe.pages["employee-monitoring"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Employee Monitoring"),
		single_column: true,
	});
	wrapper.monitoring = new EmployeeMonitoring(page);
};

frappe.pages["employee-monitoring"].on_page_show = function (wrapper) {
	wrapper.monitoring.show(frappe.get_route()[1]);
};

// badge theme for each live status
const STATUS = {
	active: { label: __("Active"), theme: "green" },
	idle: { label: __("Idle"), theme: "amber" },
	break: { label: __("On Break"), theme: "blue" },
	off_shift: { label: __("Shift Ended"), theme: "gray" },
	offline: { label: __("Offline"), theme: "gray" },
};

// Only spacing and the section frame; everything inside is a desk component.
const STYLE = `<style>
	.employee-monitoring { display: flex; flex-direction: column; gap: 16px;
		padding: 16px var(--padding-lg, 24px) 32px; }
	.employee-monitoring .em-section { border: 1px solid var(--outline-gray-1, var(--border-color));
		border-radius: var(--radius-lg, 12px); background: var(--surface-base, var(--fg-color)); padding: 16px; min-width: 0; }
	.employee-monitoring .em-section-title { margin-bottom: 12px; }
	/* The desk's global .icon has margin: 0 auto, which centres a stat card's label icon and
	   pushes the label to the right; keep icon and label together on the left. */
	.employee-monitoring .es-stat-card__head .icon { margin: 0; flex-shrink: 0; }
	.employee-monitoring .em-section-head { display: flex; align-items: center; justify-content: space-between;
		gap: 8px; margin-bottom: 12px; }
	.employee-monitoring .em-section-head .em-section-title { margin-bottom: 0; }
	.employee-monitoring .em-days-pick { display: flex; align-items: center; gap: 8px; }
	.employee-monitoring .em-split { display: grid; gap: 16px; align-items: start;
		grid-template-columns: minmax(0, 7fr) minmax(0, 5fr); }
	.employee-monitoring .em-stack { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
	.employee-monitoring .em-person { display: flex; align-items: center; gap: 8px; min-width: 0; }
	.employee-monitoring .em-person a { color: var(--ink-gray-9, var(--text-color)); }
	.employee-monitoring .em-header { display: flex; flex-wrap: wrap; align-items: center; gap: 12px;
		justify-content: space-between; }
	.employee-monitoring .em-shots { display: grid; gap: 12px; grid-template-columns: repeat(auto-fill, minmax(180px, 1fr)); }
	.employee-monitoring .em-shots img { width: 100%; aspect-ratio: 16 / 10; object-fit: cover; margin-bottom: 4px;
		border-radius: var(--radius-md, 8px); border: 1px solid var(--outline-gray-1, var(--border-color)); }
	/* Screenshot day folders */
	.employee-monitoring .em-folders { display: grid; gap: 12px; grid-template-columns: repeat(auto-fill, minmax(180px, 1fr)); }
	.employee-monitoring .em-folder { display: flex; flex-direction: column; gap: 4px; min-width: 0; padding: 8px;
		text-align: left; cursor: pointer; background: var(--surface-base, var(--fg-color));
		border: 1px solid var(--outline-gray-1, var(--border-color)); border-radius: var(--radius-lg, 12px); }
	.employee-monitoring .em-folder:hover { background: var(--surface-gray-1, var(--subtle-fg)); }
	.employee-monitoring .em-folder-cover { aspect-ratio: 16 / 10; margin-bottom: 4px; overflow: hidden;
		border-radius: var(--radius-md, 8px); background: var(--surface-gray-2, var(--subtle-fg)); }
	.employee-monitoring .em-folder-cover img { width: 100%; height: 100%; object-fit: cover; display: block; }
	.employee-monitoring .em-folder-name { display: flex; align-items: center; gap: 6px; min-width: 0; }
	.employee-monitoring .em-folder-name .icon { margin: 0; flex-shrink: 0; }
	.employee-monitoring .em-shots-back { display: inline-flex; align-items: center; gap: 4px; }
	/* "← All Days" first, then the title, on one row; wraps only when there is no room */
	.employee-monitoring .em-shots-head { flex-wrap: wrap; row-gap: 8px; margin-bottom: 0; }
	.employee-monitoring .em-shots-lead { display: flex; align-items: center; gap: 12px; min-width: 0; }
	.employee-monitoring .em-shots-toolbar:empty { display: none; }
	/* Screenshot card header stays pinned under the page head while the page scrolls */
	.employee-monitoring .em-shots-sticky { position: sticky; top: var(--em-sticky-top, 0px); z-index: 4;
		margin: -16px -16px 0; padding: 16px; background: var(--surface-base, var(--fg-color));
		border-radius: var(--radius-lg, 12px) var(--radius-lg, 12px) 0 0; }
	.employee-monitoring .em-shots-back .icon { margin: 0; }
	/* One day's screenshots: 3 rows visible, the rest scroll (max-height set from a tile's height) */
	.employee-monitoring .em-shots--scroll { overflow-y: auto; padding-right: 4px; }
	.employee-monitoring .em-shots-more { display: flex; align-items: center; gap: 8px; margin-top: 12px; }
	.employee-monitoring .em-shots-more:empty { display: none; }
	.employee-monitoring .em-apps { display: flex; flex-direction: column; gap: 12px; }
	/* Employee page: the right column is exactly as tall as the Days card on the left; each of
	   its cards takes half and scrolls its own content when there is more than fits. */
	.employee-monitoring .em-split--fit { align-items: stretch; }
	.employee-monitoring .em-split--fit .em-side { position: relative; min-height: 240px; }
	.employee-monitoring .em-split--fit .em-side > .em-stack { position: absolute; inset: 0; }
	.employee-monitoring .em-split--fit .em-stack > .em-section { flex: 1 1 0; min-height: 0;
		display: flex; flex-direction: column; }
	.employee-monitoring .em-split--fit .em-stack > .em-section > .em-apps { flex: 1 1 auto; min-height: 0;
		overflow-y: auto; padding-right: 4px; }
	/* Nothing to list: no scroll bar; the empty state drops its 192px minimum and sits centred. */
	.employee-monitoring .em-split--fit .em-stack > .em-section > .em-apps--empty { overflow: hidden;
		justify-content: center; padding-right: 0; }
	.employee-monitoring .em-apps--empty > * { min-height: 0; }
	/* Screenshot viewer (on <body>, over the whole desk) */
	.em-viewer { position: fixed; inset: 0; z-index: 1050; display: flex; flex-direction: column;
		background: rgba(15, 15, 15, 0.92); color: #fff; outline: none; }
	.em-viewer-bar { display: flex; align-items: center; justify-content: space-between; gap: 12px;
		padding: 12px 16px; }
	.em-viewer-caption { font-size: var(--text-base, 14px); min-width: 0; }
	.em-viewer-actions { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
	.em-viewer-count { font-size: var(--text-sm, 13px); opacity: 0.75; margin-right: 4px; }
	.em-viewer-actions .icon { margin: 0; }
	.em-viewer-stage { flex: 1; min-height: 0; display: flex; align-items: center; justify-content: center;
		gap: 12px; padding: 0 16px 16px; }
	.em-viewer-img { max-width: calc(100% - 120px); max-height: 100%; object-fit: contain;
		border-radius: var(--radius-md, 8px); background: #000; }
	.em-viewer-nav { flex-shrink: 0; width: 44px; height: 44px; border-radius: 50%; border: 0;
		display: flex; align-items: center; justify-content: center;
		background: rgba(255, 255, 255, 0.14); color: #fff; }
	.em-viewer-nav:hover:not(:disabled) { background: rgba(255, 255, 255, 0.28); }
	.em-viewer-nav:disabled { opacity: 0.3; cursor: default; }
	.em-viewer-nav .icon { margin: 0; color: #fff; }
	/* Date dialogs of this page: today's date gets a circle in the calendar (the popup is placed
	   on <body>, outside .employee-monitoring, so it carries its own class). */
	.air-datepicker.em-datepicker .air-datepicker-cell.-day-.-current-:not(.-selected-) {
		border-radius: 50%; box-shadow: inset 0 0 0 1.5px var(--text-color); }
	@media (max-width: 991px) {
		.employee-monitoring .em-split { grid-template-columns: minmax(0, 1fr); }
		.employee-monitoring .em-split--fit .em-side { position: static; min-height: 0; }
		.employee-monitoring .em-split--fit .em-side > .em-stack { position: static; }
		.employee-monitoring .em-split--fit .em-stack > .em-section > .em-apps { max-height: 320px; }
	}
	@media (max-width: 575px) { .employee-monitoring { padding: 12px; } }
</style>`;

function esc(value) {
	return frappe.utils.escape_html(value == null ? "" : String(value));
}

function duration(seconds) {
	if (!seconds) return "0m";
	const hours = Math.floor(seconds / 3600);
	const minutes = Math.floor((seconds % 3600) / 60);
	return hours ? `${hours}h ${minutes}m` : `${minutes}m`;
}

function time_of(value) {
	return value ? frappe.datetime.str_to_user(frappe.datetime.convert_to_user_tz(value)) : "";
}

function badge(label, theme) {
	return frappe.ui.badge.html({ label, theme });
}

function section(title, $content) {
	const $section = $(`<div class="em-section">
		<div class="em-section-title text-base-semibold text-ink-gray-9">${esc(title)}</div>
	</div>`);
	return $section.append($content);
}

// Marks a dialog's date picker so its calendar circles today's date (see .em-datepicker).
function mark_today(dialog, fieldname) {
	const picker = dialog.fields_dict[fieldname] && dialog.fields_dict[fieldname].datepicker;
	if (picker && picker.$datepicker) picker.$datepicker.classList.add("em-datepicker");
}

function empty(icon, title) {
	return frappe.ui.empty_state.html({ icon, title });
}

function datatable($parent, columns, data, no_data) {
	const $host = $("<div>").appendTo($parent);
	return new frappe.DataTable($host.get(0), {
		columns: columns.map((column) => ({
			editable: false,
			dropdown: false,
			focusable: false,
			...column,
		})),
		data,
		layout: "fluid",
		inlineFilters: data.length > 10,
		serialNoColumn: false,
		checkboxColumn: false,
		disableReorderColumn: true,
		dynamicRowHeight: true,
		cellHeight: 40,
		noDataMessage: no_data,
	});
}

class EmployeeMonitoring {
	constructor(page) {
		this.page = page;
		$(STYLE).appendTo(page.main);
		this.$body = $(`<div class="employee-monitoring"></div>`).appendTo(page.main);
		this.period = "week";
		// the stat cards live in a bundle the desk loads on demand: their script and their styles
		// (without the CSS the cards render as one long unstyled column)
		this.ready = frappe.require(["desk_charts.bundle.js", "desk_charts.bundle.css"]);

		this.date_field = page.add_field({
			fieldname: "date",
			fieldtype: "Date",
			label: __("Date"),
			default: frappe.datetime.get_today(),
			change: () => this.refresh(),
		});
		this.period_field = page.add_field({
			fieldname: "period",
			fieldtype: "Select",
			label: __("Report"),
			options: [
				{ value: "day", label: __("Day") },
				{ value: "week", label: __("Week") },
				{ value: "month", label: __("Month") },
			],
			default: "week",
			change: () => {
				this.period = this.period_field.get_value();
				this.refresh();
			},
		});
		page.set_secondary_action(__("Refresh"), () => this.refresh(), "refresh");
		page.add_menu_item(__("Monitoring Settings"), () => frappe.set_route("Form", "Monitoring Settings"));
		page.add_menu_item(__("Laptops"), () => frappe.set_route("List", "Monitoring Device"));
		page.add_menu_item(__("Send Report to Slack"), () => this.send_to_slack());
	}

	send_to_slack() {
		const period = this.employee ? this.period : "day";
		frappe
			.xcall(`${API}.send_slack_report`, { period, employee: this.employee, date: this.date() })
			.then((r) =>
				frappe.show_alert({ message: __("{0} Slack messages sent.", [r.messages]), indicator: "green" }),
			);
	}

	date() {
		return this.date_field.get_value() || frappe.datetime.get_today();
	}

	show(employee) {
		this.employee = employee ? decodeURIComponent(employee) : null;
		$(this.period_field.wrapper).toggle(!!this.employee);
		this.refresh();
	}

	refresh() {
		return this.employee ? this.render_employee() : this.render_team();
	}

	// Skeleton cards while the data loads, as the desk's own dashboards do.
	loading(count) {
		this.$body.empty().append(
			frappe.ui.stat_cards({
				items: Array.from({ length: count }, () => ({ label: "", loading: true })),
			}),
		);
	}

	// --- every employee -------------------------------------------------------------------

	async render_team() {
		this.page.set_breadcrumbs([]);
		this.page.set_title(__("Employee Monitoring"));
		this.page.clear_indicator();
		await this.ready;
		this.loading(4);
		const data = await frappe.xcall(`${API}.get_dashboard`, { date: this.date() });
		if (this.employee) return; // the user opened an employee while this loaded
		const rows = data.rows;
		const count = (test) => rows.filter(test).length;
		const online = (r) => r.monitoring && ["active", "idle", "break"].includes(r.monitoring.status);

		this.$body.empty().append(
			frappe.ui.stat_cards({
				items: [
					{ label: __("Online Now"), value: count(online), dot: "var(--green-500)" },
					{
						label: __("Worked This Day"),
						value: count((r) => r.monitoring && r.monitoring.work_seconds > 0),
						dot: "var(--blue-500)",
					},
					{ label: __("On Leave"), value: count((r) => r.leave), dot: "var(--orange-500)" },
					{ label: __("Not in Monitoring"), value: count((r) => !r.monitoring), dot: "var(--gray-500)" },
				],
			}),
		);

		const $table = $("<div>");
		this.$body.append(section(__("Employees"), $table));
		datatable(
			$table,
			[
				{
					id: "employee_name",
					name: __("Employee"),
					width: 260,
					format: (value, row, column, data) => `<div class="em-person">
						${frappe.ui.avatar.html({ image: data.image, label: data.employee_name, size: "sm", theme: "auto" })}
						<a href="/desk/employee-monitoring/${encodeURIComponent(data.employee)}" class="text-base-medium ellipsis"
							title="${esc(data.employee)}">${esc(data.employee_name)}</a>
					</div>`,
				},
				{ id: "department", name: __("Department"), format: (value) => esc(value) },
				{ id: "status", name: __("Status"), width: 150, format: (value, row, column, data) => data.status_html },
				{ id: "worked", name: __("Worked"), width: 110 },
				{ id: "top_application", name: __("Top Application"), format: (value) => esc(value) || "–" },
				{ id: "last_seen", name: __("Last Seen"), width: 170, format: (value) => esc(value) },
			],
			rows.map((row) => {
				const m = row.monitoring;
				let status;
				if (row.leave) status = badge(row.leave.half_day ? __("Half Day Leave") : __("On Leave"), "amber");
				else if (!m) status = badge(__("Not in Monitoring"), "gray");
				else status = badge(STATUS[m.status].label, STATUS[m.status].theme);
				return {
					employee: row.employee,
					employee_name: row.employee_name,
					image: row.image,
					department: row.department,
					status: row.leave ? "leave" : m ? m.status : "none",
					status_html: status,
					worked: m && m.work_seconds != null ? duration(m.work_seconds) : "–",
					top_application: m && m.top_application,
					last_seen: m ? time_of(m.last_seen_at) : "",
				};
			}),
			__("No active employees."),
		);
	}

	// --- one employee ---------------------------------------------------------------------

	async render_employee() {
		const employee = this.employee;
		await this.ready;
		this.loading(4);
		const report = await frappe.xcall(`${API}.get_employee_report`, {
			employee,
			period: this.period,
			date: this.date(),
		});
		if (employee !== this.employee) return; // the user moved on while this loaded

		const person = report.employee;
		const status = STATUS[person.status];
		// Back to every employee, in the page header: "← Employee Monitoring / <name>".
		this.page.set_breadcrumbs([
			{
				label: __("Employee Monitoring"),
				prefix: "arrow-left",
				title: __("Back to all employees"),
				onclick: (event) => {
					event.preventDefault();
					frappe.set_route("employee-monitoring");
				},
			},
			{ label: person.display_name },
		]);
		this.page.set_title(person.display_name);
		this.page.set_indicator(status.label, status.theme === "amber" ? "orange" : status.theme);

		const range = `${frappe.datetime.str_to_user(report.start_date)} – ${frappe.datetime.str_to_user(report.end_date)}`;
		this.$body.empty();

		this.$body.append(`<div class="em-header">
			<div class="em-person">
				${frappe.ui.avatar.html({ label: person.display_name, size: "lg", theme: "auto" })}
				<div>
					<div class="text-base-semibold text-ink-gray-9">
						<a href="/desk/employee/${encodeURIComponent(employee)}">${esc(employee)}</a>
					</div>
					<div class="text-sm text-ink-gray-5">${esc(person.email)}${
						person.machine_name ? " · " + esc(person.machine_name) : ""
					}</div>
				</div>
			</div>
			${badge(range, "gray")}
		</div>`);

		this.$body.append(
			frappe.ui.stat_cards({
				items: [
					{
						label: __("Worked"),
						value: duration(report.active_seconds + report.idle_seconds),
						caption: report.from_summary ? __("{0} · saved monthly totals", [range]) : range,
						icon: "clock",
					},
					{ label: __("Active"), value: duration(report.active_seconds), dot: "var(--green-500)" },
					{ label: __("Idle"), value: duration(report.idle_seconds), dot: "var(--orange-500)" },
					{ label: __("Break"), value: duration(report.break_seconds), dot: "var(--blue-500)" },
				],
			}),
		);

		const $days = $("<div>");
		const $apps = $(`<div class="em-apps"></div>`);
		report.applications.slice(0, 10).forEach((app) => {
			const progress = new frappe.ui.Progress({
				label: app.application_name,
				value: Number(app.percent) || 0,
				hint: () => duration(app.duration_seconds),
				size: "md",
			});
			$apps.append(progress.$el);
		});
		if (!report.applications.length)
			$apps.addClass("em-apps--empty").append(empty("app-window", __("No application time in this period.")));

		const $leaves = $(`<div class="em-apps"></div>`);
		report.leaves.forEach((leave) =>
			$leaves.append(`<div class="flex justify-between align-center">
				<span class="text-base text-ink-gray-8">${esc(leave.leave_type)}</span>
				${badge(
					`${frappe.datetime.str_to_user(leave.from_date)} – ${frappe.datetime.str_to_user(leave.to_date)}` +
						(leave.half_day ? ` (${__("Half Day")})` : ""),
					"amber",
				)}
			</div>`),
		);
		if (!report.leaves.length)
			$leaves.addClass("em-apps--empty").append(empty("calendar", __("No leave in this period.")));

		// Days: its own 7-day range, chosen with the calendar button (any date, also older ones).
		const $daysSection = $(`<div class="em-section">
			<div class="em-section-head">
				<div class="em-section-title text-base-semibold text-ink-gray-9">${esc(__("Days"))}</div>
				<div class="em-days-pick">
					<span class="em-days-range text-sm text-ink-gray-5"></span>
					<button class="btn btn-default btn-sm icon-btn em-days-calendar"
						title="${esc(__("Show 7 days from a date"))}"
						aria-label="${esc(__("Show 7 days from a date"))}">${frappe.utils.icon("calendar", "sm")}</button>
				</div>
			</div>
		</div>`).append($days);
		$daysSection.find(".em-days-calendar").on("click", () =>
			this.pick_days(employee, $days, $daysSection.find(".em-days-range"), report.start_date),
		);

		this.$body.append(
			$(`<div class="em-split em-split--fit"></div>`).append(
				$daysSection,
				$(`<div class="em-side"></div>`).append(
					$(`<div class="em-stack"></div>`).append(
						section(__("Applications"), $apps),
						section(__("Approved Leave"), $leaves),
					),
				),
			),
		);
		this.render_days($days, report.days);

		// Screenshots: one folder per day (the page's date and the 6 days before it, only days that
		// have screenshots); the calendar button picks another last day, also an older one.
		const $shots = $(`<div class="em-section em-shots-section">
			<div class="em-shots-sticky">
			<div class="em-section-head em-shots-head">
				<div class="em-shots-lead">
					<div class="em-shots-toolbar"></div>
					<div class="em-section-title em-shots-title text-base-semibold text-ink-gray-9"></div>
				</div>
				<div class="em-days-pick">
					<span class="em-shot-rule"></span>
					<span class="em-shots-range text-sm text-ink-gray-5"></span>
					<button class="btn btn-default btn-sm icon-btn em-shots-calendar"
						title="${esc(__("Show 7 days up to a date"))}"
						aria-label="${esc(__("Show 7 days up to a date"))}">${frappe.utils.icon("calendar", "sm")}</button>
				</div>
			</div>
			</div>
			<div class="em-shots-body"></div>
		</div>`);
		this.$body.append($shots);
		$shots.get(0).style.setProperty("--em-sticky-top", `${this.sticky_top()}px`);
		$shots.find(".em-shots-calendar").on("click", () => this.pick_screenshot_days(employee, $shots));
		$(`<button class="btn btn-default btn-sm icon-btn em-shot-settings"
			title="${esc(__("Screenshot settings for this employee"))}"
			aria-label="${esc(__("Screenshot settings for this employee"))}">${frappe.utils.icon("settings", "sm")}</button>`)
			.insertAfter($shots.find(".em-shots-calendar"))
			.on("click", () => this.edit_screenshot_rule(employee, $shots));
		this.load_screenshot_rule(employee, $shots);
		this.load_screenshot_folders(employee, $shots, this.date());
	}

	// --- screenshots: this employee's setting (on/off, how often) ---------------------------

	async load_screenshot_rule(employee, $section) {
		let rule = null;
		try {
			rule = await frappe.xcall(`${API}.get_screenshot_rule`, { employee });
		} catch (e) {
			rule = null;
		}
		if (employee !== this.employee) return;
		this.show_screenshot_rule($section, rule);
	}

	show_screenshot_rule($section, rule) {
		$section.data("rule", rule);
		const $chip = $section.find(".em-shot-rule");
		if (!rule) return $chip.empty();
		const label = rule.enabled ? __("Every {0}s", [rule.interval]) : __("Screenshots off");
		const hint = rule.custom ? __("Set for this employee") : __("Default from Monitoring Settings");
		$chip.attr("title", hint).html(badge(rule.custom ? `${label} · ${__("Custom")}` : label, rule.enabled ? "gray" : "red"));
	}

	// Dialog: defaults, or on/off and how often for this employee. Needs the Administrator password.
	edit_screenshot_rule(employee, $section) {
		const rule = $section.data("rule");
		if (!rule) return;
		const default_text = rule.default_enabled
			? __("Default: every {0} seconds", [rule.default_interval])
			: __("Default: screenshots off");
		const dialog = new frappe.ui.Dialog({
			title: __("Screenshots for this Employee"),
			size: "small",
			fields: [
				{
					fieldname: "use_default",
					fieldtype: "Check",
					label: __("Use Monitoring Settings default"),
					default: rule.custom ? 0 : 1,
					description: default_text,
				},
				{
					// only the time: 10 to 600 seconds, or 0 for no screenshots of this employee
					fieldname: "interval",
					fieldtype: "Int",
					label: __("Screenshot Every (seconds)"),
					default: rule.enabled ? rule.interval : 0,
					description: __("10 to 600 seconds. 0 turns screenshots off for this employee."),
					depends_on: "eval:!doc.use_default",
				},
				{ fieldtype: "Section Break" },
				{
					fieldname: "password",
					fieldtype: "Password",
					label: __("Admin Password"),
					reqd: 1,
					description: __("The Monitoring admin password. Ask your administrator for it."),
				},
			],
			secondary_action_label: __("Cancel"),
			secondary_action: () => dialog.hide(),
			primary_action_label: __("Save"),
			primary_action: (values) => {
				const interval = cint(values.interval);
				if (!values.use_default && interval !== 0 && (interval < 10 || interval > 600)) {
					frappe.msgprint(__("Screenshot Every must be 0 (off) or between 10 and 600 seconds."));
					return;
				}
				dialog.disable_primary_action();
				frappe
					.xcall(`${API}.set_screenshot_rule`, {
						employee,
						password: values.password,
						use_default: values.use_default ? 1 : 0,
						enabled: interval ? 1 : 0,
						interval: interval || rule.default_interval || 60, // kept valid while off
					})
					.then((saved) => {
						dialog.hide();
						this.show_screenshot_rule($section, saved);
						frappe.show_alert({ message: __("Screenshot setting saved."), indicator: "green" });
					})
					.catch(() => dialog.set_value("password", ""))
					.finally(() => dialog.enable_primary_action());
			},
		});
		dialog.fields_dict.password.disable_password_checks();
		dialog.$wrapper.find(".modal-body").css({ "min-height": "auto", "padding-bottom": "0" });
		dialog.standard_actions.css({ width: "100%" });
		dialog.get_secondary_btn().css({ "margin-right": "auto" });
		dialog.show();
	}

	// --- screenshots: day folders ---------------------------------------------------------

	shot_url(id) {
		return (
			`/api/method/${API}.screenshot_image?` +
			new URLSearchParams({ employee: this.employee, screenshot: id }).toString()
		);
	}

	async load_screenshot_folders(employee, $section, last_day) {
		const $body = $section.find(".em-shots-body");
		$section.find(".em-shots-title").text(__("Screenshots"));
		$section.find(".em-shots-range").text(__("Loading…"));
		let data = null;
		try {
			data = await frappe.xcall(`${API}.get_screenshot_days`, { employee, date: last_day });
		} catch (e) {
			data = null;
		}
		if (employee !== this.employee) return; // the user moved on while this loaded
		if (!data) {
			$section.find(".em-shots-range").text("");
			$body.html(empty("image-off", __("Screenshots could not be loaded.")));
			return;
		}
		$section.data("shots", data);
		this.render_screenshot_folders(employee, $section, data);
	}

	render_screenshot_folders(employee, $section, data) {
		const $body = $section.find(".em-shots-body");
		$section.find(".em-shots-toolbar").empty();
		$section.find(".em-shots-title").text(__("Screenshots"));
		$section
			.find(".em-shots-range")
			.text(
				`${frappe.datetime.str_to_user(data.start_date)} – ${frappe.datetime.str_to_user(data.end_date)}`,
			);
		if (!data.days.length) {
			$body.html(empty("folder", __("No screenshots in these 7 days.")));
			return;
		}
		const today = frappe.datetime.get_today();
		const $grid = $(`<div class="em-folders"></div>`);
		data.days.forEach((day) => {
			const weekday = day.date === today ? __("Today") : moment(day.date).format("dddd");
			$(`<button type="button" class="em-folder">
				<div class="em-folder-cover">
					${day.cover ? `<img src="${esc(this.shot_url(day.cover))}" loading="lazy" alt="">` : ""}
				</div>
				<div class="em-folder-name">
					${frappe.utils.icon("folder", "md")}
					<span class="text-base-semibold text-ink-gray-9 ellipsis">${esc(
						frappe.datetime.str_to_user(day.date),
					)}</span>
				</div>
				<div class="text-sm text-ink-gray-5 ellipsis">${esc(weekday)} · ${esc(
					day.count === 1 ? __("1 screenshot") : __("{0} screenshots", [day.count]),
				)}</div>
			</button>`)
				.on("click", () => this.open_screenshot_folder(employee, $section, day.date))
				.appendTo($grid);
		});
		$body.empty().append($grid);
	}

	// One folder: that day's screenshots, newest first, more on "Load More".
	async open_screenshot_folder(employee, $section, date) {
		const $body = $section.find(".em-shots-body");
		$section.find(".em-shots-title").text(__("Screenshots on {0}", [frappe.datetime.str_to_user(date)]));
		const $back = $(`<button type="button" class="btn btn-default btn-sm em-shots-back">
			${frappe.utils.icon("arrow-left", "sm")} <span>${esc(__("All Days"))}</span>
		</button>`).on("click", () => {
			const data = $section.data("shots");
			if (data) this.render_screenshot_folders(employee, $section, data);
		});
		const $grid = $(`<div class="em-shots em-shots--scroll"></div>`);
		const $more = $(`<div class="em-shots-more"></div>`);
		$section.find(".em-shots-toolbar").empty().append($back);
		$body.empty().append($grid, $more);
		this.pin_screenshot_header($section);

		// Show 3 rows of screenshots; more scroll inside the grid. A tile's height depends on the
		// width, so it is measured again whenever the grid is resized.
		const ROWS = 3;
		const fit_rows = () => {
			const tile = $grid.children().get(0);
			if (!tile) return $grid.css("max-height", "");
			const gap = parseFloat(getComputedStyle($grid.get(0)).rowGap) || 0;
			const rows = ROWS * tile.offsetHeight + (ROWS - 1) * gap;
			// never taller than the screen below the pinned header, so the grid scrolls, not the page
			const header =
				this.sticky_top() + $section.find(".em-shots-sticky").outerHeight() + $more.outerHeight(true) + 24;
			const room = Math.max(tile.offsetHeight, window.innerHeight - header);
			$grid.css("max-height", `${Math.ceil(Math.min(rows, room))}px`);
		};
		if (window.ResizeObserver) {
			const observer = new ResizeObserver(() => {
				if (!$.contains(document, $grid.get(0))) return observer.disconnect();
				fit_rows();
			});
			observer.observe($grid.get(0));
		}

		// every screenshot loaded so far, in grid order, for the viewer's previous / next
		const list = [];
		let total = 0;
		let loading = null;
		const load = (offset) => (loading = loading || fetch_page(offset).finally(() => (loading = null)));
		const fetch_page = async (offset) => {
			$more.html(`<span class="text-sm text-ink-gray-5">${esc(__("Loading…"))}</span>`);
			let shots = null;
			try {
				shots = await frappe.xcall(`${API}.get_screenshots`, { employee, date, offset });
			} catch (e) {
				shots = null;
			}
			if (employee !== this.employee || !$.contains(document, $grid.get(0))) return;
			if (!shots) {
				$more.html(empty("image-off", __("Screenshots could not be loaded.")));
				return;
			}
			total = shots.total;
			const first = list.length;
			list.push(...shots.screenshots);
			$grid.append(
				shots.screenshots
					.map(
						(shot, i) => `<a href="${esc(this.shot_url(shot.id))}" target="_blank" rel="noopener"
							class="text-sm text-ink-gray-5" data-index="${first + i}">
							<img src="${esc(this.shot_url(shot.id))}" loading="lazy" alt="">
							<div class="ellipsis">${esc(time_of(shot.captured_at))} · ${esc(
								shot.application_name || "",
							)}</div>
						</a>`,
					)
					.join(""),
			);
			fit_rows();
			const shown = offset + shots.screenshots.length;
			if (!shown) {
				$more.html(empty("image", __("No screenshots on this day.")));
			} else if (shots.total > shown) {
				$more.html(`<span class="text-sm text-ink-gray-5">${esc(
					__("Showing {0} of {1}.", [shown, shots.total]),
				)}</span>`);
				$(`<button type="button" class="btn btn-default btn-sm">${esc(__("Load More"))}</button>`)
					.on("click", () => load(shown))
					.appendTo($more);
			} else {
				$more.empty();
			}
		};
		// A click opens the viewer on this page; Ctrl/Cmd/Shift or middle click still opens a new tab.
		$grid.on("click", "a[data-index]", (e) => {
			if (e.ctrlKey || e.metaKey || e.shiftKey || e.button !== 0) return;
			e.preventDefault();
			this.open_viewer({
				list,
				index: Number(e.currentTarget.dataset.index),
				total: () => total,
				more: () => load(list.length),
			});
		});
		load(0);
	}

	// Screenshot viewer over the page: previous / next (buttons, arrow keys), Esc or a click
	// outside the image closes it. Reaching the end of the loaded ones loads the next page.
	open_viewer({ list, index, total, more }) {
		$(".em-viewer").remove();
		const $viewer = $(`<div class="em-viewer" role="dialog" aria-modal="true" tabindex="-1">
			<div class="em-viewer-bar">
				<div class="em-viewer-caption ellipsis"></div>
				<div class="em-viewer-actions">
					<span class="em-viewer-count"></span>
					<a class="btn btn-default btn-sm em-viewer-open" target="_blank" rel="noopener"
						title="${esc(__("Open in new tab"))}">${frappe.utils.icon("external-link", "sm")}</a>
					<button type="button" class="btn btn-default btn-sm em-viewer-close"
						title="${esc(__("Close"))} (Esc)">${frappe.utils.icon("x", "sm")}</button>
				</div>
			</div>
			<div class="em-viewer-stage">
				<button type="button" class="em-viewer-nav em-viewer-prev" title="${esc(__("Previous"))} (←)">
					${frappe.utils.icon("chevron-left", "lg", "", "", "", true)}</button>
				<img class="em-viewer-img" alt="">
				<button type="button" class="em-viewer-nav em-viewer-next" title="${esc(__("Next"))} (→)">
					${frappe.utils.icon("chevron-right", "lg", "", "", "", true)}</button>
			</div>
		</div>`).appendTo(document.body);

		const show = (i) => {
			index = i;
			const shot = list[index];
			const url = this.shot_url(shot.id);
			$viewer.find(".em-viewer-img").attr("src", url);
			$viewer.find(".em-viewer-open").attr("href", url);
			$viewer
				.find(".em-viewer-caption")
				.text(`${time_of(shot.captured_at)} · ${shot.application_name || ""}`);
			$viewer.find(".em-viewer-count").text(`${index + 1} / ${total() || list.length}`);
			$viewer.find(".em-viewer-prev").prop("disabled", index === 0);
			$viewer.find(".em-viewer-next").prop("disabled", index >= (total() || list.length) - 1);
			// preload the neighbours so previous / next show at once
			[index - 1, index + 1].forEach((n) => list[n] && (new Image().src = this.shot_url(list[n].id)));
		};
		const prev = () => index > 0 && show(index - 1);
		const next = async () => {
			if (index + 1 < list.length) return show(index + 1);
			if (list.length < total()) {
				await more();
				if (index + 1 < list.length) show(index + 1);
			}
		};
		const close = () => {
			$(document).off("keydown.em-viewer");
			$viewer.remove();
		};

		$viewer.find(".em-viewer-prev").on("click", prev);
		$viewer.find(".em-viewer-next").on("click", next);
		$viewer.find(".em-viewer-close").on("click", close);
		$viewer.find(".em-viewer-stage").on("click", (e) => e.target === e.currentTarget && close());
		$(document).on("keydown.em-viewer", (e) => {
			if (e.key === "Escape") close();
			else if (e.key === "ArrowLeft") prev();
			else if (e.key === "ArrowRight") next();
			else return;
			e.preventDefault();
			e.stopPropagation();
		});
		// leaving the page closes it
		frappe.router.once && frappe.router.once("change", close);
		show(index);
		$viewer.trigger("focus");
	}

	// Height of the desk's sticky page head; the screenshot card's header pins just below it.
	sticky_top() {
		const head = this.page && this.page.wrapper.find(".page-head").get(0);
		return head ? Math.max(0, head.getBoundingClientRect().bottom) : 0;
	}

	// Pins the screenshot card's header (title, calendar, All Days) under the page head and
	// scrolls the page so the card starts there.
	pin_screenshot_header($section) {
		const top = this.sticky_top();
		$section.get(0).style.setProperty("--em-sticky-top", `${top}px`);
		const y = $section.get(0).getBoundingClientRect().top + window.scrollY - top;
		window.scrollTo({ top: Math.max(0, y), behavior: "smooth" });
	}

	// Calendar button of Screenshots: the chosen date and the 6 days before it (7 folders at most).
	pick_screenshot_days(employee, $section) {
		const current = ($section.data("shots") || {}).end_date || this.date();
		// Declared first: Frappe can fire the field's change while the dialog is still being built.
		let dialog = null;
		const show_range = (date) => {
			if (!dialog) return;
			dialog.set_df_property(
				"last",
				"description",
				date
					? __("Shows {0} – {1} (7 days)", [
							frappe.datetime.str_to_user(frappe.datetime.add_days(date, -6)),
							frappe.datetime.str_to_user(date),
					  ])
					: __("Pick the last of the 7 days."),
			);
		};
		dialog = new frappe.ui.Dialog({
			title: __("Show Screenshots of 7 Days"),
			size: "small",
			fields: [
				{
					fieldname: "last",
					fieldtype: "Date",
					label: __("Date"),
					reqd: 1,
					default: current,
					change: () => show_range(dialog && dialog.get_value("last")),
				},
			],
			secondary_action_label: __("Cancel"),
			secondary_action: () => dialog.hide(),
			primary_action_label: __("Show"),
			primary_action: ({ last }) => {
				dialog.hide();
				this.load_screenshot_folders(employee, $section, last);
			},
		});
		show_range(current);
		mark_today(dialog, "last");
		dialog.$wrapper.find(".modal-body").css({ "min-height": "auto", "padding-bottom": "0" });
		dialog.standard_actions.css({ width: "100%" });
		dialog.get_secondary_btn().css({ "margin-right": "auto" });
		dialog.show();
	}

	render_days($days, days) {
		$days.empty();
		datatable(
			$days,
			[
				{ id: "date", name: __("Date") },
				{ id: "active", name: __("Active") },
				{ id: "idle", name: __("Idle") },
				{ id: "break", name: __("Break") },
			],
			days.map((day) => ({
				date: frappe.datetime.str_to_user(day.date),
				active: duration(day.active_seconds),
				idle: duration(day.idle_seconds),
				break: duration(day.break_seconds),
			})),
			__("No activity in this period."),
		);
	}

	// Calendar button of Days: the chosen date and the 6 days after it (7 days in all).
	pick_days(employee, $days, $range, start) {
		// Declared first: Frappe can fire the field's change while the dialog is still being built.
		let dialog = null;
		const show_range = (date) => {
			if (!dialog) return;
			dialog.set_df_property(
				"start",
				"description",
				date
					? __("Shows {0} – {1} (7 days)", [
							frappe.datetime.str_to_user(date),
							frappe.datetime.str_to_user(frappe.datetime.add_days(date, 6)),
					  ])
					: __("Pick the first of the 7 days."),
			);
		};
		dialog = new frappe.ui.Dialog({
			title: __("Show 7 Days From"),
			size: "small",
			fields: [
				{
					fieldname: "start",
					fieldtype: "Date",
					label: __("Start Date"),
					reqd: 1,
					default: start,
					// the 7 days that will be shown, kept up to date while a date is picked
					change: () => show_range(dialog && dialog.get_value("start")),
				},
			],
			secondary_action_label: __("Cancel"),
			secondary_action: () => dialog.hide(),
			primary_action_label: __("Show"),
			primary_action: async ({ start }) => {
				dialog.hide();
				const end = frappe.datetime.add_days(start, 6);
				$range.text(__("Loading…"));
				try {
					const days = await frappe.xcall(`${API}.get_employee_report`, {
						employee,
						period: "custom",
						date: start,
						end_date: end,
					});
					if (employee !== this.employee) return; // the user moved on while this loaded
					$range.text(
						`${frappe.datetime.str_to_user(days.start_date)} – ${frappe.datetime.str_to_user(days.end_date)}`,
					);
					this.render_days($days, days.days);
				} catch (e) {
					$range.text("");
				}
			},
		});
		show_range(start);
		mark_today(dialog, "start");
		// no empty space under the field
		dialog.$wrapper.find(".modal-body").css({ "min-height": "auto", "padding-bottom": "0" });
		// Cancel on the left, Show on the right
		dialog.standard_actions.css({ width: "100%" });
		dialog.get_secondary_btn().css({ "margin-right": "auto" });
		dialog.show();
	}
}
