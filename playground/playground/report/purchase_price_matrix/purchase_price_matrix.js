// Copyright (c) 2026, Frontec and contributors
// For license information, please see license.txt

// Supplier cells are s0, s1, ...; everything else is a fixed column.
function ppm_is_cell(fieldname) {
	return /^s\d+$/.test(fieldname);
}

frappe.query_reports["Purchase Price Matrix"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			reqd: 1,
			default: frappe.defaults.get_user_default("Company"),
		},
		{
			fieldname: "based_on",
			label: __("Based On"),
			fieldtype: "Select",
			options: ["Purchase Invoice", "Purchase Receipt", "Purchase Order"],
			default: "Purchase Invoice",
			reqd: 1,
		},
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: frappe.datetime.add_months(frappe.datetime.get_today(), -24),
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
		},
		{ fieldname: "item_group", label: __("Item Group"), fieldtype: "Link", options: "Item Group" },
		{ fieldname: "item", label: __("Item"), fieldtype: "Link", options: "Item" },
		{ fieldname: "supplier_group", label: __("Supplier Group"), fieldtype: "Link", options: "Supplier Group" },
		{ fieldname: "supplier", label: __("Supplier"), fieldtype: "Link", options: "Supplier" },
		{
			fieldname: "min_suppliers",
			label: __("Min Suppliers per Item"),
			fieldtype: "Int",
			default: 1,
			description: __("Set to 2 to see only items you can compare across suppliers."),
		},
		{ fieldname: "ignore_zero_rate", label: __("Ignore Zero-Rate Lines"), fieldtype: "Check", default: 1 },
		{ fieldname: "highlight", label: __("Highlight Lowest / Highest"), fieldtype: "Check", default: 1 },
	],

	formatter(value, row, column, data, default_formatter) {
		if (ppm_is_cell(column.fieldname)) {
			if (!data || value == null || value === "") return "";
			const formatted = default_formatter(value, row, column, data);
			const cell = (data._cells || {})[column.fieldname];
			if (!cell) return formatted;

			let style = "";
			if (cint(frappe.query_report.get_filter_value("highlight"))) {
				if (data._low_col === column.fieldname) {
					style = "background-color: rgba(40, 167, 69, 0.18); font-weight: 600;";
				} else if (data._high_col === column.fieldname) {
					style = "background-color: rgba(220, 53, 69, 0.12);";
				}
			}

			const doctype = frappe.query_report.get_filter_value("based_on") || "Purchase Invoice";
			const tip = [
				`${doctype}: ${cell.doc}`,
				`${__("Date")}: ${frappe.datetime.str_to_user(cell.date)}`,
				`${__("Qty")}: ${cell.qty} ${cell.uom || ""}`,
				`${__("Rate")}: ${format_currency(cell.rate, cell.currency)} / ${cell.uom || ""}`,
			].join("\n");
			const href = `/app/${frappe.router.slug(doctype)}/${encodeURIComponent(cell.doc)}`;

			return `<a href="${href}" target="_blank"
				title="${frappe.utils.escape_html(tip)}"
				style="display:block;margin:-8px -12px;padding:8px 12px;text-align:right;color:inherit;${style}"
				>${formatted}</a>`;
		}

		if (column.fieldname === "spread_pct" && !flt(value)) return "";
		return default_formatter(value, row, column, data);
	},

	// Keep Item Code frozen during horizontal scroll across suppliers.
	get_datatable_options(options) {
		options.freezeColumns = 1;
		options.freezeColumn = 1;
		return options;
	},
};
