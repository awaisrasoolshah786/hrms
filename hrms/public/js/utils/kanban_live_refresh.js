// Keeps Kanban (v2) boards up to date without a page refresh.
//
// Out of the box a board shows a new or changed card only when the realtime "list_update" event
// arrives. When the browser's realtime connection is down (or Frappe's list view has removed the
// board's listener), cards stay stale until the page is refreshed, for the person who made the
// change and for everyone else looking at the board. So:
//
// 1. when a Quick Entry dialog saves a document, the open board of that doctype reloads at once;
// 2. an open board quietly reloads every POLL_SECONDS while its browser tab is in view, and at
//    once when the tab comes back into view, so changes made by others show up too.
//
// The realtime update, when it does arrive, is still handled as before.

frappe.provide("hrms.kanban_live_refresh");

const POLL_SECONDS = 15;

// The Kanban v2 view open for `doctype` (or for any doctype when none is given), if it is on screen.
hrms.kanban_live_refresh.open_board = function (doctype) {
	const route = frappe.get_route() || [];
	// route of a Kanban board: ["List", <doctype>, "Kanban", <board name>]
	if (route[0] !== "List" || route[2] !== "Kanban") return null;
	doctype = doctype || route[1];
	if (route[1] !== doctype) return null;

	const is_board_of = (view) => view && view.doctype === doctype && view._kanban && view._kanban.board;
	if (is_board_of(window.cur_list)) return window.cur_list._kanban.board;
	// cur_list can lag behind on a page switch: take the visible board of this doctype
	const view = Object.values(frappe.views.list_view || {}).find(
		(v) => is_board_of(v) && $(v._kanban.wrapper).is(":visible")
	);
	return view ? view._kanban.board : null;
};

// Reloads cards without rebuilding the columns (no loading flash); waits out a drag in progress.
function soft_refresh(board) {
	if (!board) return;
	if (board.engine && typeof board.engine.refreshFromServer === "function") {
		board.engine.refreshFromServer();
	} else if (Array.isArray(board.boards)) {
		// grouped board (swimlanes): each lane has its own board
		board.boards.forEach((lane) => lane.board && soft_refresh(lane.board));
	} else if (typeof board.refresh === "function") {
		board.refresh();
	}
}

hrms.kanban_live_refresh.refresh_open_board = function (doctype) {
	soft_refresh(hrms.kanban_live_refresh.open_board(doctype));
};

(function patch_quick_entry() {
	const QuickEntryForm = frappe.ui.form && frappe.ui.form.QuickEntryForm;
	if (!QuickEntryForm || QuickEntryForm.prototype.__hrms_kanban_refresh) return;

	const process_after_insert = QuickEntryForm.prototype.process_after_insert;
	QuickEntryForm.prototype.process_after_insert = function (r) {
		const result = process_after_insert.apply(this, arguments);
		const doctype = (r && r.message && r.message.doctype) || this.doctype;
		try {
			hrms.kanban_live_refresh.refresh_open_board(doctype);
		} catch (e) {
			console.error("Kanban refresh after quick entry failed", e);
		}
		return result;
	};
	QuickEntryForm.prototype.__hrms_kanban_refresh = true;
})();

(function start_polling() {
	if (hrms.kanban_live_refresh.polling) return;
	hrms.kanban_live_refresh.polling = true;

	const tick = () => {
		if (document.hidden) return;
		try {
			hrms.kanban_live_refresh.refresh_open_board();
		} catch (e) {
			console.error("Kanban auto refresh failed", e);
		}
	};
	setInterval(tick, POLL_SECONDS * 1000);
	document.addEventListener("visibilitychange", tick);
})();
