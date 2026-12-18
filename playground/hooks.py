app_name = "playground"
app_title = "Playground"
app_publisher = "Your Name"
app_description = "Custom API scripts for ERPNext"
app_version = "0.0.1"
app_email = "you@example.com"
app_license = "MIT"

# Print view "Word" / "Excel" buttons: download any document as an editable
# .docx / .xlsx rendered from the selected print format (see
# playground/playground/office_export/).
app_include_js = ["/assets/playground/js/print_office_export.js"]

# Ships the "node" custom field on BOM Item with this app, so it travels
# with `bench migrate` / app installs rather than being a one-off manual
# customization that doesn't survive a fresh site.
doctype_js = {
	"Work Order": "public/js/work_order.js",
	# Adds the "Replace Component Item" action to ERPNext's native BOM Update
	# Tool - swap one component item for another across BOMs, raw materials and
	# sub-assemblies alike (see playground/playground/bom_component_replace.py).
	"BOM Update Tool": "public/js/bom_update_tool.js",
	# Role Profile permission workbook: Export/Import a 3-sheet .xlsx (Roles /
	# Permissions / Roll-up) to review and mirror a profile's permissions in bulk
	# (see playground/playground/role_profile_permissions.py).
	"Role Profile": "public/js/role_profile_permissions.js",
	# Blanket Order lock: on a Sales Order that draws down a Blanket Order, grey out
	# rate/discounting + payment-terms fields so only qty is editable (UX mirror of
	# the validate hook in playground/playground/blanket_order_lock.py). Also fills
	# the virtual Pending Qty / Pending Amount item columns + header totals.
	"Sales Order": "public/js/sales_order.js",
	# Provision Management: filter the "Provision Against" link to open (un-reversed)
	# provisions of the same company (see playground/public/js/provision_link.js).
	"Purchase Invoice": "public/js/provision_link.js",
	"Journal Entry": "public/js/provision_link.js",
	# ERP Backup: "Create Backup Now" + "Download" actions on the ERP Backup form
	# (see playground/public/js/erp_backup.js and playground/playground/erp_backup/).
	"ERP Backup": "public/js/erp_backup.js",
	# ERP -> editable Google Docs: adds the Create/Open/Update/Create-New "Google
	# Doc" actions to any doc that has an enabled Google Document Template. This
	# one generic file (playground/public/js/google_docs_button.js) is reused for
	# every supported doctype - enabling another doctype is a Template record plus
	# one line here, no new Python. See playground/playground/google_docs/.
	"Purchase Order": "public/js/google_docs_button.js",
}

# List-view customizations. Purchase Order gets the "Close Purchase Orders" bulk
# action (see playground/public/js/purchase_order_list.js).
doctype_list_js = {
	"Purchase Order": "public/js/purchase_order_list.js",
	# Renders the manual "Sales Status" custom field as coloured indicator pills.
	"Sales Order": "public/js/sales_order_list.js",
}

# Purchase Invoice controller override: Price Adjustment Debit Note GRNI
# reclassification (see playground/playground/overrides/purchase_invoice.py).
# NOTE: only one app may own a doctype class - if another custom app already
# overrides Purchase Invoice, merge that logic instead of setting this.
override_doctype_class = {
	"Purchase Invoice": "playground.playground.overrides.purchase_invoice.CustomPurchaseInvoice",
	# Incoming FG Valuation from Mfg: value a Manufacture entry's FG per the Item
	# setting (Std / Current / Fixed) and post the difference to the Company's
	# Manufacturing Valuation Variance account (see
	# playground/playground/overrides/stock_entry.py). Same one-owner caveat.
	"Stock Entry": "playground.playground.overrides.stock_entry.CustomStockEntry",
}

# Purchase Receipt Connections: surface the Material Transfer Stock Entry created
# by ERPNext's native "Make Stock Entry" button (Gate Store -> Main Store). The
# link is already stored on Stock Entry Detail.reference_purchase_receipt; this
# just declares it on the dashboard (see
# playground/playground/overrides/purchase_receipt_dashboard.py).
# NOTE: Frappe allows only ONE app to override a given doctype's dashboard - if
# another app (e.g. DT-Frontec) later overrides Purchase Receipt, merge instead.
override_doctype_dashboards = {
	"Purchase Receipt": "playground.playground.overrides.purchase_receipt_dashboard.get_dashboard_data",
}

fixtures = [
	{
		"doctype": "Custom Field",
		"filters": [
			["dt", "in", ["BOM Item", "BOM"]],
			["fieldname", "in", ["node", "explosion_level"]],
		],
	},
	# Material Status fields on Sales Order - shipped so they travel with
	# `bench migrate` rather than being one-off Customize Form changes.
	{
		"doctype": "Custom Field",
		"filters": [
			["dt", "=", "Sales Order"],
			[
				"fieldname",
				"in",
				[
					"custom_material_status",
					"custom_needs_attention",
					"custom_sales_status",
					"custom_inspection_completed",
					"delivery_date_revision_count",
				],
			],
		],
	},
	# Non-COGS expense attribution: link a Journal Entry / Purchase Invoice to
	# Sales Invoices (and, on Journal Entry, Purchase Invoices) so expenses can be
	# tagged against specific invoices. Customer/Supplier are derived from the
	# linked invoices at report time, not stored on the expense document.
	{
		"doctype": "Custom Field",
		"filters": [
			["dt", "in", ["Journal Entry", "Purchase Invoice"]],
			[
				"fieldname",
				"in",
				[
					"custom_linked_sales_invoice",
					"custom_linked_purchase_invoice",
				],
			],
		],
	},
	# Production Plan demand source (FGSRM filters / snapshot) for rebuilding the
	# unified planning workbook from the plan's MR Hierarchy Excel button.
	{
		"doctype": "Custom Field",
		"filters": [
			["dt", "=", "Production Plan"],
			["fieldname", "=", "custom_planning_source"],
		],
	},
	# Audit trail for the Purchase Order bulk-close action.
	{
		"doctype": "Custom Field",
		"filters": [
			["dt", "=", "Purchase Order"],
			["fieldname", "=", "custom_closing_reason"],
		],
	},
	# Price Adjustment Debit Note GRNI reclassification: flag on Purchase Invoice
	# + the target account on Company.
	{
		"doctype": "Custom Field",
		"filters": [
			["name", "in", [
				"Purchase Invoice-custom_is_price_adjustment_debit_note",
				"Company-custom_purchase_rate_adjustment_account",
			]],
		],
	},
	# ERP -> Google Docs metadata fields, so the id/url/status fields created on
	# supported doctypes travel with the app (also created idempotently in
	# after_migrate via google_docs.setup.setup_google_docs).
	{
		"doctype": "Custom Field",
		"filters": [
			["fieldname", "in", [
				"custom_google_document_section",
				"custom_google_document_status",
				"custom_google_document_url",
				"custom_google_document_id",
				"custom_google_document_created_on",
				"custom_google_document_last_updated",
			]],
		],
	},
	# Print formats that were built directly on the live site and are set as
	# DocType defaults / called from code (frontec's FTPL-Dispatch Set uses
	# "DT - Guarantee Certificate"; the Sales Invoice dispatch email attaches
	# "Frontec - GST Invoice (Extra)"). Listed by name so `bench export-fixtures`
	# brings them under version control. Once exported, `bench migrate` re-syncs them
	# from playground/fixtures/print_format.json, so edit them here, not in the UI.
	{
		"doctype": "Print Format",
		"filters": [
			["name", "in", [
				"SDI",
				"FTPL - Packing List Consolidated",
				"Quotation-Frontec",
				"Blanket Order-Frontec",
				"Purchase Print",
				"DT Work Order",
				"FTPL-Inspection Call",
				"DT - Guarantee Certificate",
				"Frontec - GST Invoice (Extra)",
				"Stock Entry",
			]],
		],
	},
]

# The Production Plan form's "MR Hierarchy Excel" button (frontec) downloads the
# full unified planning workbook instead - the same file FGSRM / Weekly Planning
# Snapshot produce, rebuilt from the plan's stored demand source, with frontec's
# own MR Hierarchy sheets kept at the end. See unified_planning_workbook.py.
override_whitelisted_methods = {
	"frontec.doc_event.production_plan.hierarchy_excel.download_mr_hierarchy_excel": (
		"playground.playground.unified_planning_workbook.download_plan_workbook"
	),
}

# First doc_events / scheduler_events in this app - drives Sales Order Material
# Status (see playground/playground/sales_order_hooks.py).
doc_events = {
	"Sales Order": {
		"validate": [
			"playground.playground.sales_order_hooks.on_sales_order_validate",
			# Blanket Order lock: pin blanket-line rates to the negotiated rate and
			# freeze the commercial terms — only qty may change.
			"playground.playground.blanket_order_lock.enforce_blanket_order_lock",
		],
		"on_update": "playground.playground.sales_order_hooks.on_sales_order_update",
	},
	"Stock Reservation Entry": {
		"on_submit": "playground.playground.sales_order_hooks.recompute_from_sre",
		"on_cancel": "playground.playground.sales_order_hooks.recompute_from_sre",
	},
	"Weekly Planning Snapshot": {
		"on_submit": "playground.playground.sales_order_hooks.recompute_from_snapshot",
	},
	# Provision Management: a Journal Entry linking an open Expense Provision
	# (custom_provision_against) reverses that provision IN FULL on submit (and
	# reopens it on cancel). Purchase Invoice is handled in the
	# CustomPurchaseInvoice override above.
	"Journal Entry": {
		"validate": "playground.playground.provision_management.on_journal_entry_validate",
		"on_submit": "playground.playground.provision_management.on_journal_entry_submit",
		"on_cancel": "playground.playground.provision_management.on_journal_entry_cancel",
	},
	# Finished Kit Label Printing: when a Work Order reaches "In Process", queue a
	# Label Print Request for the local print agent to print (idempotent per Work
	# Order; never blocks the Work Order). See playground.playground.label_printing.
	#
	# ERPNext sets the Work Order status to "In Process" with db_set (which does NOT
	# fire Work Order.on_update), so the real trigger is the material-transfer Stock
	# Entry submit. We hook both: Stock Entry.on_submit catches the automatic
	# transition, and Work Order.on_update catches any manual status change. The
	# dedup guard keeps it print-once even when both fire.
	"Work Order": {
		"on_update": "playground.playground.label_printing.on_work_order_update",
		# Reason for Deviation is mandatory when frontec's "Is Repack" is checked, and
		# every save that edits Required Items appends to the Changelog field (who,
		# when, what). See playground.playground.work_order_repack.
		"validate": "playground.playground.work_order_repack.validate_work_order",
		"before_update_after_submit": "playground.playground.work_order_repack.before_update_after_submit",
	},
	"Stock Entry": {
		# Production User guard: a user restricted to the "Production User" role
		# profile may only ever have Stock Entries created via a Work Order or a
		# Purchase Receipt transfer - never a stand-alone one (see
		# playground.playground.production_user).
		"validate": "playground.playground.production_user.guard_stock_entry_origin",
		"on_submit": "playground.playground.label_printing.on_stock_entry_submit",
	},
	# Purchase Order live stock: recompute the item "Available Qty at Warehouse /
	# at Company" columns whenever a draft PO is opened/reloaded, and on save/submit
	# (see playground.playground.purchase_order_stock).
	"Purchase Order": {
		"onload": "playground.playground.purchase_order_stock.on_purchase_order_onload",
		"validate": "playground.playground.purchase_order_stock.on_purchase_order_validate",
	},
	# RFQ Intake: emails forwarded to the intake mailbox (RFQ Intake Settings) are
	# queued for a background job that saves an email PDF + attachments, extracts
	# Title/Customer/Territory/Target Date/Value with Claude, and creates/updates an
	# Opportunity + linked CRM Opportunity. Self-gates on settings (enabled + account),
	# so every other received email is a no-op. See playground/playground/rfq_intake/.
	"Communication": {
		"after_insert": "playground.playground.rfq_intake.handler.on_email",
	},
	# Incoming FG Valuation from Mfg: "Fixed / Manual" needs a rate > 0.
	"Item": {
		"validate": "playground.playground.fg_valuation.valuation.validate_item",
	},
}

scheduler_events = {
	"hourly": [
		"playground.playground.sales_order_hooks.recompute_all_open_so_material_status",
		# ERP Backup: check every hour whether the configured monthly backup is due.
		# The task self-gates on ERP Backup Settings (enabled + day-of-month + hour)
		# and no-ops otherwise, so it stays dormant until an admin enables backups.
		"playground.playground.erp_backup.tasks.scheduled_backup_check",
	],
	# Refresh BOM valuations on the 1st of every month: fire an "Update Cost"
	# across all BOMs (same as the BOM Update Tool button). "0 2 1 * *" =
	# 02:00 on the 1st - off-peak so the level-wise recost doesn't fight the
	# midnight scheduler traffic.
	"cron": {
		"0 2 1 * *": [
			"playground.playground.bom_cost.update_cost_for_all_boms",
		],
	},
}

# Provision Management: create the "Provision Against" link on Purchase Invoice
# and Journal Entry so it travels with the app (idempotent - runs every migrate).
after_migrate = [
	"playground.playground.provision_management.create_provision_custom_fields",
	# Finished Kit Label Printing: create the Item Master label fields
	# (custom_enable_finished_label / custom_label_template / custom_labels_per_unit)
	# and the Label Printer role (idempotent - runs every migrate).
	"playground.playground.label_printing.setup_label_printing",
	# Sales Order "Ultimate Owner" field below Customer, defaulting to the customer's
	# name, plus virtual Pending Qty / Pending Amount on Sales Order Item (idempotent).
	"playground.playground.sales_order_custom_fields.setup_sales_order_custom_fields",
	# Production User: create the restricted "Production User" role, role profile and
	# permission grid (create-if-missing; maintained via the workbook thereafter).
	"playground.playground.production_user.setup_production_user",
	# ERP -> Google Docs: provision the Google Document metadata custom fields on
	# every DocType that has an enabled Google Document Template (idempotent).
	"playground.playground.google_docs.setup.setup_google_docs",
	# ERP Backup: create the "Backup Manager" role and seed the default export
	# DocType list into ERP Backup Settings the first time (idempotent).
	"playground.playground.erp_backup.setup.setup_erp_backup",
	# RFQ Intake: create the "Email Intake" custom fields on Opportunity (idempotent).
	"playground.playground.rfq_intake.setup.setup_rfq_intake",
	# Incoming FG Valuation from Mfg: Item method/rate, Company variance account and
	# the Stock Entry audit fields (idempotent).
	"playground.playground.fg_valuation.setup.setup_fg_valuation",
	# Work Order: "Reason for Deviation" (mandatory when Is Repack is checked) and the
	# read-only Required Items "Changelog" (idempotent).
	"playground.playground.work_order_repack.setup_work_order_repack_fields",
]

# WA-AKG WhatsApp integration: Log Settings prunes WhatsApp Query Log rows older
# than 90 days (adjustable in Log Settings). The endpoint itself is
# playground.api.whatsapp.handle_message - see playground/playground/whatsapp/README.md.
default_log_clearing_doctypes = {
	"WhatsApp Query Log": 90,
}

# Read-only leave calendar for the WhatsApp leave flow: /leave-calendar?key=...
# (playground/www/leave_calendar.py, guarded by leave_calendar_key in site config).
website_route_rules = [
	{"from_route": "/leave-calendar", "to_route": "leave_calendar"},
]
