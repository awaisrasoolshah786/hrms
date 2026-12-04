// Employee Monitoring: today's activity for every employee, and one employee's report and
// screenshots (/app/employee-monitoring/<Employee ID>). Data comes through hrms.monitoring.api,
// which allows only HR Manager / System Manager. Screenshot images are read through HRMS.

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

const STATUS = {
	active: { label: __("Active"), color: "green" },
	idle: { label: __("Idle"), color: "orange" },
	break: { label: __("On Break"), color: "blue" },
	off_shift: { label: __("Shift Ended"), color: "gray" },
	offline: { label: __("Offline"), color: "gray" },
};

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

// Spacing from the sidebar and between sections; CSS grid instead of bootstrap rows, whose
// negative margins pulled the cards against the sidebar.
const STYLE = `<style>
	.employee-monitoring { padding: var(--padding-md, 16px) var(--padding-lg, 24px) var(--padding-xl, 32px); }
	.employee-monitoring .em-grid { display: grid; gap: 16px; margin-bottom: 20px; }
	.employee-monitoring .em-cards-4 { grid-template-columns: repeat(4, minmax(0, 1fr)); }
	.employee-monitoring .em-cards-3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
	.employee-monitoring .em-split { grid-template-columns: minmax(0, 7fr) minmax(0, 5fr); align-items: start; }
	.employee-monitoring .em-stack { display: grid; gap: 16px; }
	.employee-monitoring .em-card { padding: 16px 20px; margin: 0; }
	.employee-monitoring .em-card h6 { margin-bottom: 12px; }
	.employee-monitoring .em-label { color: var(--text-muted); font-size: var(--text-sm); }
	.employee-monitoring .em-value { font-size: 24px; font-weight: 600; margin-top: 4px; }
	.employee-monitoring .em-info { display: flex; flex-wrap: wrap; gap: 8px 16px; align-items: center;
		justify-content: space-between; margin-bottom: 16px; color: var(--text-muted); font-size: var(--text-sm); }
	.employee-monitoring .table td, .employee-monitoring .table th { padding-left: 16px; padding-right: 16px; vertical-align: middle; }
	@media (max-width: 991px) {
		.employee-monitoring .em-cards-4 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
		.employee-monitoring .em-split { grid-template-columns: minmax(0, 1fr); }
	}
	@media (max-width: 575px) {
		.employee-monitoring { padding: 12px; }
		.employee-monitoring .em-cards-3, .employee-monitoring .em-cards-4 { grid-template-columns: minmax(0, 1fr); }
	}
</style>`;

function pill(label, color) {
	return `<span class="indicator-pill ${color}">${esc(label)}</span>`;
}

class EmployeeMonitoring {
	constructor(page) {
		this.page = page;
		$(STYLE).appendTo(page.main);
		this.$body = $(`<div class="employee-monitoring"></div>`).appendTo(page.main);
		this.period = "week";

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

	loading() {
		this.$body.html(`<div class="text-muted text-center" style="padding: 60px 0">${__("Loading...")}</div>`);
	}

	// --- every employee -------------------------------------------------------------------

	async render_team() {
		this.page.set_breadcrumbs([]);
		this.page.set_title(__("Employee Monitoring"));
		this.loading();
		const data = await frappe.xcall(`${API}.get_dashboard`, { date: this.date() });
		const rows = data.rows;
		const count = (test) => rows.filter(test).length;
		const cards = [
			[__("Online Now"), count((r) => r.monitoring && ["active", "idle", "break"].includes(r.monitoring.status)), "green"],
			[__("Worked This Day"), count((r) => r.monitoring && r.monitoring.work_seconds > 0), "blue"],
			[__("On Leave"), count((r) => r.leave), "orange"],
			[__("Not in Monitoring"), count((r) => !r.monitoring), "gray"],
		];

		const table_rows = rows
			.map((row) => {
				const m = row.monitoring;
				let status;
				if (row.leave) status = pill(row.leave.half_day ? __("Half Day Leave") : __("On Leave"), "orange");
				else if (!m) status = pill(__("Not in Monitoring"), "gray");
				else status = pill(STATUS[m.status].label, STATUS[m.status].color);
				return `<tr class="monitoring-row" data-employee="${esc(row.employee)}" style="cursor: pointer">
					<td>
						<div class="bold">${esc(row.employee_name)}</div>
						<div class="text-muted small">${esc(row.employee)}${row.designation ? " · " + esc(row.designation) : ""}</div>
					</td>
					<td>${esc(row.department)}</td>
					<td>${status}</td>
					<td>${m && m.work_seconds != null ? duration(m.work_seconds) : "–"}</td>
					<td>${esc(m && m.top_application) || "–"}</td>
					<td class="text-muted small">${m ? esc(time_of(m.last_seen_at)) : ""}</td>
				</tr>`;
			})
			.join("");

		this.$body.html(`
			<div class="em-grid em-cards-4">
				${cards
					.map(
						([label, value, color]) => `<div class="frappe-card em-card">
							<div class="em-label">${label}</div>
							<div class="em-value indicator ${color}">${value}</div>
						</div>`,
					)
					.join("")}
			</div>
			<div class="frappe-card" style="padding: 0; overflow-x: auto">
				<table class="table table-hover" style="margin: 0">
					<thead><tr>
						<th>${__("Employee")}</th><th>${__("Department")}</th><th>${__("Status")}</th>
						<th>${__("Worked")}</th><th>${__("Top Application")}</th><th>${__("Last Seen")}</th>
					</tr></thead>
					<tbody>${table_rows || `<tr><td colspan="6" class="text-muted text-center">${__("No active employees.")}</td></tr>`}</tbody>
				</table>
			</div>`);

		this.$body.find(".monitoring-row").on("click", (event) => {
			const employee = $(event.currentTarget).attr("data-employee");
			frappe.set_route("employee-monitoring", employee);
		});
	}

	// --- one employee ---------------------------------------------------------------------

	async render_employee() {
		this.loading();
		const employee = this.employee;
		const [report, shots] = await Promise.all([
			frappe.xcall(`${API}.get_employee_report`, { employee, period: this.period, date: this.date() }),
			frappe.xcall(`${API}.get_screenshots`, { employee, date: this.date() }).catch(() => null),
		]);
		if (employee !== this.employee) return; // the user moved on while this loaded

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
			{ label: report.employee.display_name },
		]);
		this.page.set_title(report.employee.display_name);
		const status = STATUS[report.employee.status];
		const days = report.days
			.map(
				(day) => `<tr>
					<td>${esc(frappe.datetime.str_to_user(day.date))}</td>
					<td>${duration(day.active_seconds)}</td>
					<td>${duration(day.idle_seconds)}</td>
					<td>${duration(day.break_seconds)}</td>
				</tr>`,
			)
			.join("");
		const apps = report.applications
			.slice(0, 10)
			.map(
				(app) => `<div style="margin-bottom: 8px">
					<div class="flex justify-between"><span>${esc(app.application_name)}</span>
					<span class="text-muted">${duration(app.duration_seconds)}</span></div>
					<div class="progress" style="height: 6px; margin: 4px 0 0"><div class="progress-bar" style="width: ${Number(app.percent) || 0}%"></div></div>
				</div>`,
			)
			.join("");
		const leaves = report.leaves
			.map(
				(leave) => `<li>${esc(leave.leave_type)}: ${esc(frappe.datetime.str_to_user(leave.from_date))}
					– ${esc(frappe.datetime.str_to_user(leave.to_date))}${leave.half_day ? ` (${__("Half Day")})` : ""}</li>`,
			)
			.join("");

		this.$body.html(`
			<div class="em-info">
				<div>${esc(employee)} · ${esc(report.employee.email)} &nbsp;${pill(status.label, status.color)}</div>
				<div>${esc(frappe.datetime.str_to_user(report.start_date))} – ${esc(frappe.datetime.str_to_user(report.end_date))}</div>
			</div>
			<div class="em-grid em-cards-3">
				${[
					[__("Active"), report.active_seconds],
					[__("Idle"), report.idle_seconds],
					[__("Break"), report.break_seconds],
				]
					.map(
						([label, seconds]) => `<div class="frappe-card em-card">
							<div class="em-label">${label}</div>
							<div class="em-value">${duration(seconds)}</div>
						</div>`,
					)
					.join("")}
			</div>
			<div class="em-grid em-split">
				<div class="frappe-card em-card">
					<h6>${__("Days")}</h6>
					<table class="table table-sm" style="margin: 0">
						<thead><tr><th>${__("Date")}</th><th>${__("Active")}</th><th>${__("Idle")}</th><th>${__("Break")}</th></tr></thead>
						<tbody>${days}</tbody>
					</table>
				</div>
				<div class="em-stack">
					<div class="frappe-card em-card">
						<h6>${__("Applications")}</h6>
						${apps || `<div class="text-muted">${__("No application time in this period.")}</div>`}
					</div>
					<div class="frappe-card em-card">
						<h6>${__("Approved Leave (HRMS)")}</h6>
						${leaves ? `<ul style="padding-left: 18px; margin: 0">${leaves}</ul>` : `<div class="text-muted">${__("No leave in this period.")}</div>`}
					</div>
				</div>
			</div>
			<div class="frappe-card em-card">
				<h6>${__("Screenshots on {0}", [esc(frappe.datetime.str_to_user(this.date()))])}</h6>
				<div class="screenshot-grid"></div>
			</div>`);

		this.render_screenshots(shots);
	}

	render_screenshots(shots) {
		const $grid = this.$body.find(".screenshot-grid");
		if (!shots) {
			$grid.html(`<div class="text-muted">${__("Screenshots could not be loaded.")}</div>`);
			return;
		}
		if (!shots.screenshots.length) {
			$grid.html(`<div class="text-muted">${__("No screenshots on this day.")}</div>`);
			return;
		}
		const url = (id) =>
			`/api/method/${API}.screenshot_image?` +
			new URLSearchParams({ employee: this.employee, screenshot: id }).toString();
		$grid.css({ display: "grid", gap: "12px", "grid-template-columns": "repeat(auto-fill, minmax(180px, 1fr))" });
		$grid.html(
			shots.screenshots
				.map(
					(shot) => `<a href="${esc(url(shot.id))}" target="_blank" rel="noopener" class="text-muted small">
						<img src="${esc(url(shot.id))}" loading="lazy" style="width: 100%; aspect-ratio: 16 / 10; object-fit: cover; border-radius: 6px; border: 1px solid var(--border-color)">
						<div>${esc(time_of(shot.captured_at))} · ${esc(shot.application_name || "")}</div>
					</a>`,
				)
				.join("") +
				(shots.total > shots.screenshots.length
					? `<div class="text-muted small">${__("Showing {0} of {1}.", [shots.screenshots.length, shots.total])}</div>`
					: ""),
		);
	}
}
