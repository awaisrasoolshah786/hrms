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
	.employee-monitoring .em-apps { display: flex; flex-direction: column; gap: 12px; }
	@media (max-width: 991px) { .employee-monitoring .em-split { grid-template-columns: minmax(0, 1fr); } }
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
		// the stat cards live in a bundle the desk loads on demand
		this.ready = frappe.require("desk_charts.bundle.js");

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
		const [report, shots] = await Promise.all([
			frappe.xcall(`${API}.get_employee_report`, { employee, period: this.period, date: this.date() }),
			frappe.xcall(`${API}.get_screenshots`, { employee, date: this.date() }).catch(() => null),
		]);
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
		if (!report.applications.length) $apps.append(empty("app-window", __("No application time in this period.")));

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
		if (!report.leaves.length) $leaves.append(empty("calendar", __("No leave in this period.")));

		this.$body.append(
			$(`<div class="em-split"></div>`).append(
				section(__("Days"), $days),
				$(`<div class="em-stack"></div>`).append(
					section(__("Applications"), $apps),
					section(__("Approved Leave"), $leaves),
				),
			),
		);
		datatable(
			$days,
			[
				{ id: "date", name: __("Date") },
				{ id: "active", name: __("Active") },
				{ id: "idle", name: __("Idle") },
				{ id: "break", name: __("Break") },
			],
			report.days.map((day) => ({
				date: frappe.datetime.str_to_user(day.date),
				active: duration(day.active_seconds),
				idle: duration(day.idle_seconds),
				break: duration(day.break_seconds),
			})),
			__("No activity in this period."),
		);

		const $shots = $("<div>");
		this.$body.append(
			section(__("Screenshots on {0}", [frappe.datetime.str_to_user(this.date())]), $shots),
		);
		this.render_screenshots($shots, shots);
	}

	render_screenshots($target, shots) {
		if (!shots) {
			$target.html(empty("image-off", __("Screenshots could not be loaded.")));
			return;
		}
		if (!shots.screenshots.length) {
			$target.html(empty("image", __("No screenshots on this day.")));
			return;
		}
		const url = (id) =>
			`/api/method/${API}.screenshot_image?` +
			new URLSearchParams({ employee: this.employee, screenshot: id }).toString();
		$target.html(
			`<div class="em-shots">${shots.screenshots
				.map(
					(shot) => `<a href="${esc(url(shot.id))}" target="_blank" rel="noopener" class="text-sm text-ink-gray-5">
						<img src="${esc(url(shot.id))}" loading="lazy" alt="">
						<div class="ellipsis">${esc(time_of(shot.captured_at))} · ${esc(shot.application_name || "")}</div>
					</a>`,
				)
				.join("")}</div>` +
				(shots.total > shots.screenshots.length
					? `<div class="text-sm text-ink-gray-5" style="margin-top: 8px">${__("Showing {0} of {1}.", [
							shots.screenshots.length,
							shots.total,
					  ])}</div>`
					: ""),
		);
	}
}
