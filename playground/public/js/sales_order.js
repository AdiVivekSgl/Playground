// Sales Order — Blanket Order lock (client-side UX)
// ==================================================
// When a Sales Order originates from a Blanket Order (any line carries a
// `blanket_order` link), the negotiated rate and the commercial terms are fixed:
// only quantity may be edited. This greys out the locked fields and shows a banner
// so users see the restriction before they hit Save.
//
// This is UX ONLY. The authoritative guard is the server-side `validate` hook in
// playground/playground/blanket_order_lock.py — this script mirrors it so people
// don't waste effort editing fields the save would reject.

frappe.provide("playground.blanket_order");

// Header fields frozen once the SO draws down a Blanket Order.
const LOCKED_HEADER_FIELDS = [
	"currency",
	"conversion_rate",
	"selling_price_list",
	"payment_terms_template",
];

// Sales Order Item columns frozen (rate + every discounting path). The rate is
// pinned server-side; these are greyed out so the pins are visible.
const LOCKED_ITEM_FIELDS = [
	"rate",
	"price_list_rate",
	"discount_percentage",
	"discount_amount",
	"margin_type",
	"margin_rate_or_amount",
];

// Payment Schedule columns that define the TERMS (frozen). Amount columns rescale
// with qty and stay editable.
const LOCKED_PAYMENT_SCHEDULE_FIELDS = [
	"payment_term",
	"due_date",
	"invoice_portion",
	"credit_days",
	"mode_of_payment",
];

playground.blanket_order.has_blanket_line = function (frm) {
	return (frm.doc.items || []).some((row) => row.blanket_order);
};

playground.blanket_order.apply_lock = function (frm) {
	const locked = playground.blanket_order.has_blanket_line(frm);

	LOCKED_HEADER_FIELDS.forEach((field) => {
		if (frm.fields_dict[field]) {
			frm.set_df_property(field, "read_only", locked ? 1 : 0);
		}
	});

	set_grid_fields_read_only(frm, "items", LOCKED_ITEM_FIELDS, locked);
	set_grid_fields_read_only(frm, "payment_schedule", LOCKED_PAYMENT_SCHEDULE_FIELDS, locked);

	if (locked) {
		frm.dashboard.clear_comment();
		frm.dashboard.add_comment(
			__(
				"This Sales Order draws down a Blanket Order — rate, discounting and payment terms are fixed. Only quantities may be edited."
			),
			"blue",
			true
		);
	}
};

function set_grid_fields_read_only(frm, table_field, fieldnames, locked) {
	const grid = frm.fields_dict[table_field] && frm.fields_dict[table_field].grid;
	if (!grid) {
		return;
	}
	fieldnames.forEach((field) => {
		grid.update_docfield_property(field, "read_only", locked ? 1 : 0);
	});
	grid.refresh();
}

// Sales Order — Pending Qty / Amount
// ==================================
// Fills the virtual "Pending Qty" / "Pending Amount" item columns (created in
// playground/playground/sales_order_custom_fields.py) from qty - delivered_qty,
// and shows the order-level pending totals as dashboard indicators. Values are
// assigned straight onto the rows (not frappe.model.set_value) so a submitted
// order is never marked dirty.

frappe.provide("playground.pending");

playground.pending.compute_row = function (row) {
	const pending_qty = Math.max(flt(row.qty) - flt(row.delivered_qty), 0);
	row.custom_pending_qty = flt(pending_qty, precision("qty", row));
	row.custom_pending_amount = flt(pending_qty * flt(row.rate), precision("amount", row));
};

playground.pending.apply = function (frm) {
	let total_qty = 0;
	let total_amount = 0;
	(frm.doc.items || []).forEach((row) => {
		playground.pending.compute_row(row);
		total_qty += row.custom_pending_qty;
		total_amount += row.custom_pending_amount;
	});
	frm.refresh_field("items");

	if (frm.doc.docstatus === 1) {
		const color = total_qty > 0 ? "orange" : "green";
		frm.dashboard.add_indicator(
			__("Pending Qty: {0}", [format_number(total_qty, null, precision("qty"))]),
			color
		);
		frm.dashboard.add_indicator(
			__("Pending Amount: {0}", [format_currency(total_amount, frm.doc.currency)]),
			color
		);
	}
};

// Sales Order — Management Summary
// ================================
// "Management Summary" button: a one-screen dashboard of the order for quick
// review and approval - customer info (freight, payment terms, overdue amount),
// order requirements (target date, inspection, special instruction, GA/GTP
// reference, reservation), pending items, salesperson and external commissions.
// Data comes from playground.playground.sales_order_summary.get_summary, which
// resolves the site's custom fields by label and omits any the site lacks.
//
// Approval: when Sales Order has a Workflow, the dialog footer carries the
// transitions the current user may take; without one, a draft gets
// "Approve & Submit" for users with submit rights.

frappe.provide("playground.so_summary");

const SO_SUMMARY_METHOD = "playground.playground.sales_order_summary.get_summary";

playground.so_summary.setup = function (frm) {
	if (frm.is_new()) {
		return;
	}
	frm.add_custom_button(__("Management Summary"), () => playground.so_summary.open(frm));
};

playground.so_summary.open = function (frm) {
	playground.so_summary.inject_styles();
	const d = new frappe.ui.Dialog({
		title: __("Management Summary · {0}", [frm.doc.name]),
		size: "extra-large",
		fields: [{ fieldtype: "HTML", fieldname: "body" }],
	});
	const $body = d.fields_dict.body.$wrapper;
	$body.html(`<div class="sos-msg">${__("Loading summary…")}</div>`);
	d.show();

	frappe
		.xcall(SO_SUMMARY_METHOD, { sales_order: frm.doc.name })
		.then((data) => {
			$body.html(playground.so_summary.render(data));
			playground.so_summary.add_approval_actions(frm, d);
		})
		.catch(() => {
			$body.html(`<div class="sos-msg">${__("Could not load the summary.")}</div>`);
		});
};

playground.so_summary.add_approval_actions = function (frm, d) {
	if (frm.is_dirty()) {
		d.fields_dict.body.$wrapper.prepend(
			`<div class="sos-note">${__("Save the Sales Order before approving it.")}</div>`
		);
		return;
	}
	// Appended directly to the footer (frappe.ui.Dialog only exposes one primary
	// + one secondary action) - same approach as bom_update_tool.js.
	const $footer = d.$wrapper.find(".modal-footer");
	const add_button = (label, cls, handler) => {
		$(`<button class="btn btn-sm ${cls}">${frappe.utils.escape_html(label)}</button>`)
			.on("click", handler)
			.appendTo($footer);
		$footer.removeClass("hide").show();
	};

	if (frappe.model.has_workflow(frm.doctype)) {
		frappe.xcall("frappe.model.workflow.get_transitions", { doc: frm.doc }).then((transitions) => {
			(transitions || []).forEach((t) => {
				add_button(__(t.action), "btn-primary sos-action", () => {
					frappe.dom.freeze();
					frappe
						.xcall("frappe.model.workflow.apply_workflow", { doc: frm.doc, action: t.action })
						.then(() => {
							d.hide();
							frm.reload_doc();
						})
						.finally(() => frappe.dom.unfreeze());
				});
			});
		});
	} else if (frm.doc.docstatus === 0 && frm.perm[0] && frm.perm[0].submit) {
		add_button(__("Approve & Submit"), "btn-primary sos-action", () => {
			d.hide();
			frm.savesubmit();
		});
	}
};

playground.so_summary.render = function (data) {
	const esc = frappe.utils.escape_html;
	const cust = data.customer || {};
	const order = data.order || {};
	const comm = data.commission || {};
	const money = (v, currency) => format_currency(flt(v), currency || data.currency);
	const dash = `<span class="sos-muted">—</span>`;

	// Render a resolved custom field {label, fieldtype, value} by type.
	const fmt = (f) => {
		if (!f) {
			return `<span class="sos-muted">${__("Not set up")}</span>`;
		}
		const v = f.value;
		if (f.fieldtype === "Check") {
			return v ? `<span class="sos-badge sos-badge-orange">${__("Yes")}</span>` : `<span class="sos-badge">${__("No")}</span>`;
		}
		if (v === null || v === undefined || v === "") {
			return dash;
		}
		if (f.fieldtype === "Date") {
			return esc(frappe.datetime.str_to_user(v));
		}
		if (f.fieldtype === "Currency") {
			return money(v);
		}
		if (["Float", "Percent", "Int"].includes(f.fieldtype)) {
			return esc(format_number(v));
		}
		if (["Text Editor", "HTML Editor"].includes(f.fieldtype)) {
			return `<div class="sos-text">${frappe.format(v, { fieldtype: f.fieldtype })}</div>`;
		}
		if (Array.isArray(v)) {
			return render_rows(v);
		}
		return `<span class="sos-text">${esc(String(v))}</span>`;
	};

	// A child table field (e.g. External Commissions) as a compact table.
	const render_rows = (rows) => {
		if (!rows.length) {
			return dash;
		}
		const head = rows[0].map((c) => `<th>${esc(c.label)}</th>`).join("");
		const body = rows
			.map((r) => `<tr>${r.map((c) => `<td>${fmt(c)}</td>`).join("")}</tr>`)
			.join("");
		return `<table class="sos-table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
	};

	const kv = (label, value) => `<div class="sos-kv"><div class="sos-k">${esc(label)}</div><div class="sos-v">${value}</div></div>`;

	// Customer Info
	let overdue = `<span class="sos-muted">${__("No permission to view invoices")}</span>`;
	let outstanding = dash;
	let limit = dash;
	if (cust.credit_visible) {
		const cur = data.party_account_currency;
		overdue = cust.overdue_amount > 0
			? `<span class="sos-badge sos-badge-red">${money(cust.overdue_amount, cur)}</span>
				<div class="sos-muted">${__("{0} invoice(s) · oldest {1} days overdue", [cust.overdue_count, cust.oldest_overdue_days])}</div>`
			: `<span class="sos-badge sos-badge-green">${__("Nil")}</span>`;
		outstanding = money(cust.total_outstanding, cur);
		if (cust.credit_limit > 0) {
			const exposure = cust.total_outstanding + flt(data.totals.pending_amount);
			limit = money(cust.credit_limit, cur) + (exposure > cust.credit_limit
				? ` <span class="sos-badge sos-badge-red">${__("Exceeded with this order")}</span>`
				: "");
		}
	}
	const freight = cust.freight_amount && flt(cust.freight_amount.value)
		? `${fmt(cust.freight_type)} <span class="sos-muted">· ${money(cust.freight_amount.value)}</span>`
		: fmt(cust.freight_type);
	const terms = (cust.payment_schedule || [])
		.map((p) => `<div class="sos-muted">${esc(p.payment_term || p.description || "")} · ${format_number(p.invoice_portion)}% · ${__("due {0}", [frappe.datetime.str_to_user(p.due_date)])}</div>`)
		.join("");

	const customer_panel = `
		<div class="sos-panel">
			<div class="sos-panel-title">${__("Customer Info")}</div>
			${kv(__("Customer"), `<b>${esc(cust.customer_name || cust.customer)}</b>${cust.customer_name && cust.customer_name !== cust.customer ? ` <span class="sos-muted">${esc(cust.customer)}</span>` : ""}`)}
			${kv(__("Payment Terms"), (cust.payment_terms_template ? esc(cust.payment_terms_template) : dash) + terms)}
			${kv(__("Freight"), freight)}
			${kv(__("Previous Overdue Amt"), overdue)}
			${kv(__("Total Outstanding"), outstanding)}
			${kv(__("Credit Limit"), limit)}
		</div>`;

	// Order requirements
	const target = order.target_date
		? fmt(order.target_date)
		: `${esc(frappe.datetime.str_to_user(data.delivery_date) || "")} <span class="sos-muted">${__("(delivery date)")}</span>`;
	const order_panel = `
		<div class="sos-panel">
			<div class="sos-panel-title">${__("Order Requirements")}</div>
			${kv(__("Target Date"), target)}
			${kv(__("Inspection Reqd"), fmt(order.inspection_reqd))}
			${kv(__("Reservation Reqd"), fmt(order.reservation_reqd))}
			${kv(__("GA/GTP Reference"), fmt(order.ga_gtp_reference))}
			${kv(__("Special Instruction"), fmt(order.special_instruction))}
		</div>`;

	// Items
	const item_rows = (data.items || [])
		.map((it) => `
			<tr class="${it.pending_qty > 0 ? "" : "sos-done"}">
				<td><b>${esc(it.item_name || it.item_code)}</b>${it.item_name && it.item_name !== it.item_code ? `<div class="sos-muted">${esc(it.item_code)}</div>` : ""}</td>
				<td class="sos-num">${format_number(it.pending_qty)} <span class="sos-muted">/ ${format_number(it.qty)} ${esc(it.uom || "")}</span></td>
				<td class="sos-num">${money(it.rate)}</td>
				<td class="sos-num">${money(it.pending_amount)}</td>
			</tr>`)
		.join("");
	const items_panel = `
		<div class="sos-panel sos-wide">
			<div class="sos-panel-title">${__("Items")}</div>
			<div class="sos-scroll">
				<table class="sos-table">
					<thead><tr>
						<th>${__("Item Name")}</th>
						<th class="sos-num">${__("Pending Qty")}</th>
						<th class="sos-num">${__("Rate")}</th>
						<th class="sos-num">${__("Pending Amt")}</th>
					</tr></thead>
					<tbody>${item_rows || `<tr><td colspan="4" class="sos-muted">${__("No items.")}</td></tr>`}</tbody>
					<tfoot><tr>
						<td>${__("Total")}</td>
						<td class="sos-num">${format_number(data.totals.pending_qty)}</td>
						<td></td>
						<td class="sos-num">${money(data.totals.pending_amount)}</td>
					</tr></tfoot>
				</table>
			</div>
		</div>`;

	// Salesperson
	const team = (data.sales_team || [])
		.map((s) => kv(s.sales_person, `${format_number(s.allocated_percentage)}%${flt(s.incentives) ? ` <span class="sos-muted">· ${__("incentive {0}", [money(s.incentives)])}</span>` : ""}`))
		.join("");
	const team_panel = `
		<div class="sos-panel">
			<div class="sos-panel-title">${__("Salesperson")}</div>
			${team || `<div class="sos-muted">${__("No sales team on this order.")}</div>`}
		</div>`;

	// External commissions
	const commission_panel = `
		<div class="sos-panel">
			<div class="sos-panel-title">${__("External Commissions")}</div>
			${kv(__("Sales Partner"), comm.sales_partner ? esc(comm.sales_partner) : dash)}
			${comm.sales_partner ? kv(__("Commission"), `${format_number(comm.commission_rate)}% · ${money(comm.total_commission)}`) : ""}
			${comm.external_commission ? kv(comm.external_commission.label, fmt(comm.external_commission)) : ""}
		</div>`;

	const state = data.workflow_state || data.status;
	return `
		<div class="sos-root">
			<div class="sos-head">
				<div>
					<div class="sos-head-title">${esc(cust.customer_name || cust.customer)}</div>
					<div class="sos-muted">${esc(data.name)} · ${esc(frappe.datetime.str_to_user(data.transaction_date))}</div>
				</div>
				<span class="sos-badge sos-badge-blue">${esc(__(state))}</span>
				<div class="sos-head-figs">
					<div><div class="sos-k">${__("Order Value")}</div><div class="sos-fig">${money(data.grand_total)}</div></div>
					<div><div class="sos-k">${__("Pending Amt")}</div><div class="sos-fig">${money(data.totals.pending_amount)}</div></div>
				</div>
			</div>
			<div class="sos-grid">
				${customer_panel}
				${order_panel}
				${items_panel}
				${team_panel}
				${commission_panel}
			</div>
		</div>`;
};

playground.so_summary.inject_styles = function () {
	if (document.getElementById("sos-styles")) {
		return;
	}
	const style = document.createElement("style");
	style.id = "sos-styles";
	style.textContent = `
		.sos-note { margin-bottom:10px; padding:8px 12px; border-radius:6px; background:#fff3e0; color:#8a5200; }
		.sos-msg { padding:32px; text-align:center; color:var(--text-muted,#8d99a6); }
		.sos-root { font-size:13px; color:var(--text-color,#1f272e); }
		.sos-head { display:flex; flex-wrap:wrap; align-items:center; gap:12px 16px; margin-bottom:14px; }
		.sos-head-title { font-size:17px; font-weight:700; color:var(--heading-color,var(--text-color,#1f272e)); }
		.sos-head-figs { display:flex; gap:24px; margin-left:auto; text-align:right; }
		.sos-fig { font-size:17px; font-weight:700; font-variant-numeric:tabular-nums; }
		.sos-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(300px,1fr)); gap:12px; }
		.sos-panel { background:var(--card-bg,var(--fg-color,#fff)); border:1px solid var(--border-color,#d1d8dd);
			border-radius:8px; padding:12px 14px; min-width:0; }
		.sos-wide { grid-column:1 / -1; }
		.sos-panel-title { font-size:11px; font-weight:600; text-transform:uppercase; letter-spacing:.3px;
			color:var(--text-muted,#8d99a6); margin-bottom:8px; }
		.sos-kv { display:grid; grid-template-columns:140px 1fr; gap:8px; padding:5px 0;
			border-bottom:1px solid var(--border-color,#ebeef0); }
		.sos-kv:last-child { border-bottom:0; }
		.sos-k { color:var(--text-muted,#8d99a6); font-size:12px; }
		.sos-v { min-width:0; overflow-wrap:anywhere; }
		.sos-text { white-space:pre-wrap; }
		.sos-muted { color:var(--text-muted,#8d99a6); font-size:11px; font-weight:400; }
		.sos-scroll { overflow-x:auto; }
		.sos-table { width:100%; border-collapse:collapse; }
		.sos-table th { text-align:left; font-weight:600; color:var(--text-muted,#8d99a6); font-size:12px;
			border-bottom:1px solid var(--border-color,#d1d8dd); padding:6px 8px; white-space:nowrap; }
		.sos-table td { padding:6px 8px; border-bottom:1px solid var(--border-color,#ebeef0); vertical-align:top; }
		.sos-table tfoot td { font-weight:700; border-bottom:0; }
		.sos-num { text-align:right !important; white-space:nowrap; font-variant-numeric:tabular-nums; }
		.sos-done td { opacity:.55; }
		.sos-badge { display:inline-block; padding:1px 8px; border-radius:9px; font-size:11px; font-weight:600;
			background:var(--control-bg,#f4f5f6); color:var(--text-muted,#525f6b); }
		.sos-badge-red { background:#fde2e7; color:#a01c33; }
		.sos-badge-orange { background:#fff3e0; color:#8a5200; }
		.sos-badge-green { background:#e4f5e9; color:#16794c; }
		.sos-badge-blue { background:#e5f0fd; color:#1a5fb4; }
		@media (max-width:600px) {
			.sos-kv { grid-template-columns:1fr; gap:2px; }
			.sos-head-figs { margin-left:0; text-align:left; }
		}
	`;
	document.head.appendChild(style);
};

frappe.ui.form.on("Sales Order", {
	refresh(frm) {
		playground.blanket_order.apply_lock(frm);
		playground.pending.apply(frm);
		playground.so_summary.setup(frm);
	},
	// Grid docfields are only fully wired after the child rows render, so re-apply.
	onload_post_render(frm) {
		playground.blanket_order.apply_lock(frm);
	},
});

// Keep a draft's pending columns in step as lines are edited.
frappe.ui.form.on("Sales Order Item", {
	qty(frm, cdt, cdn) {
		playground.pending.compute_row(locals[cdt][cdn]);
		frm.refresh_field("items");
	},
	rate(frm, cdt, cdn) {
		playground.pending.compute_row(locals[cdt][cdn]);
		frm.refresh_field("items");
	},
});
