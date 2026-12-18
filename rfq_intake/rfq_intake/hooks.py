app_name = "rfq_intake"
app_title = "RFQ Intake"
app_publisher = "Your Company"
app_description = "Email RFQ / quotation intake into ERPNext Opportunities"
app_license = "mit"

required_apps = ["erpnext"]

# Every received email on the intake mailbox is queued for processing.
doc_events = {
	"Communication": {
		"after_insert": "rfq_intake.handler.on_email",
	}
}

# Custom fields added to Opportunity (see fixtures/custom_field.json).
fixtures = [
	{"dt": "Custom Field", "filters": [["module", "=", "RFQ Intake"]]},
]
