// Copyright (c) 2026, Frontec and contributors
// For license information, please see license.txt
//
// Print view: "Word" and "Excel" buttons next to "PDF" for every DocType. They
// download the document as an editable .docx / .xlsx rendered from the print
// format, letterhead and language currently selected in the print view
// (server side: playground/playground/office_export/api.py).
//
// The print page's PrintView class only exists once Frappe has loaded the print
// page, so we patch its show() on the first "page-change" to the print route.
// That event fires after the page script is evaluated and before the page's
// "show" handler calls print_view.show(frm), so the very first open is covered.

frappe.provide("playground.office_export");

playground.office_export.METHOD = "/api/method/playground.playground.office_export.api.download?";

playground.office_export.patch = function () {
	const PrintView = frappe.ui.form && frappe.ui.form.PrintView;
	if (!PrintView || PrintView.prototype.__office_export_patched) return;
	PrintView.prototype.__office_export_patched = true;

	const show = PrintView.prototype.show;
	PrintView.prototype.show = function (...args) {
		const out = show.apply(this, args);
		playground.office_export.add_buttons(this);
		return out;
	};
};

playground.office_export.add_buttons = function (view) {
	if (view.__office_export_buttons || !view.page) return;
	view.__office_export_buttons = true;
	view.page.add_button(__("Word"), () => playground.office_export.download(view, "docx"), {
		icon: "small-file",
	});
	view.page.add_button(__("Excel"), () => playground.office_export.download(view, "xlsx"), {
		icon: "small-file",
	});
};

playground.office_export.download = function (view, file_type) {
	if (view.is_raw_printing && view.is_raw_printing()) {
		frappe.msgprint(__("Raw printing formats can't be downloaded as Word or Excel."));
		return;
	}
	const params = new URLSearchParams({
		doctype: view.frm.doc.doctype,
		name: view.frm.doc.name,
		file_type: file_type,
		format: view.selected_format(),
		no_letterhead: view.with_letterhead() ? "0" : "1",
		letterhead: view.get_letterhead(),
		settings: JSON.stringify(view.additional_settings || {}),
	});
	if (view.lang_code) {
		params.set("language", view.lang_code);
		params.set("_lang", view.lang_code);
	}
	const w = window.open(frappe.urllib.get_full_url(playground.office_export.METHOD + params.toString()));
	if (!w) frappe.msgprint(__("Please enable pop-ups"));
};

$(document).on("page-change", () => {
	if (frappe.get_route()[0] === "print") playground.office_export.patch();
});
playground.office_export.patch();
