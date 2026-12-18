# RFQ Intake for ERPNext

Forward a customer RFQ, or one of your own quotations, to `rfq@yourco.com`. Within a few minutes ERPNext does the following:

1. Saves a **PDF of the email**, with its header, body, inline images and a list of attachments.
2. Keeps **every attachment** and attaches it to both the email and the Opportunity.
3. Uses Claude to read the email and its attachments (PDF, XLSX, DOCX, images, text) and extract the **Title, Customer, Territory, Target Date and Overall Value**, plus line items and a reference number.
4. **Creates an Opportunity**. For one of your own quotes, it **updates the matching open Opportunity** instead.
5. Optionally **replies to the forwarder** with the summary and a link.

```
Gmail rfq@ ─IMAP─► ERPNext Email Account ─► Communication + Files
                                              │ after_insert hook → background job
                                              ▼
                     email PDF ─► Claude extraction ─► Customer/Lead + Territory ─► Opportunity
```

## Install

### Frappe Cloud
Custom apps require a **private bench**.

1. Push this folder to a GitHub repo.
2. In Frappe Cloud, go to Bench → Apps → Add App → *from GitHub*.
3. Deploy the bench, then install the app on your site.

### Self-hosted or local bench
```bash
bench get-app https://github.com/<you>/rfq_intake
```
```bash
bench --site yoursite install-app rfq_intake
```

## Configure

1. **Email Account** (ERPNext → Email Account → New):
   - Service: GSuite / Gmail. Authenticate with Google OAuth, which needs a *Connected App* for Google.
   - Tick **Enable Incoming**.
   - Leave **Append To** empty. This app creates the Opportunities itself.
   - Untick **Create Contacts from Incoming Emails**.
2. **RFQ Intake Settings** (search for it in the awesome bar):
   - Tick Enabled.
   - Set Intake Email Account, Company, Default Territory and Default Currency.
   - Enter the Anthropic API key.
   - Model defaults to `claude-opus-5`. You can switch it to `claude-sonnet-5` to cut cost.
   - Confidence threshold (default 0.7), quote match window (default 90 days), and summary reply on or off.
3. Make sure your **Territory** tree has leaf territories. The AI may only choose from existing leaf territories.

## How the key decisions are made

| Question | Logic |
|---|---|
| Who is the customer? | Claude reads the *forwarded* header block, because the forwarder is not the customer. ERPNext then tries, in order: (1) the email domain matched against Contacts linked to a Customer, skipping free-mail and your own domains; (2) a fuzzy match on the customer name (≥ 0.85); (3) an existing Lead found by email or company name; (4) a new Lead. |
| Territory | The Customer's territory if it is set, otherwise the AI's pick from your leaf territories, otherwise the default. |
| Target date | For an RFQ: the quote deadline if there is one, otherwise the required delivery date. For our quote: the validity date or decision date. |
| Overall value | The stated total or budget excluding tax. If there is none, qty × rate summed over line items. If there are no prices, the value is left empty and the Opportunity is flagged for review. The AI never guesses a value. |
| Our quote vs RFQ | For our quote, the app looks for an open Opportunity for the same party: first by reference number, then by title similarity, then the only open one. If it finds one, it updates the amount and date and sets status to Quotation. |
| Duplicates | A fingerprint made from the cleaned subject and attachment hashes (or the body, when there are no attachments). If the same RFQ is forwarded again, the new email is linked to the existing Opportunity and nothing new is created. |
| Needs Review | Set when confidence is below the threshold, the customer is new (a Lead), the value is missing, or no customer name was found. Filter on **Needs Review = 1** in the Opportunity list. |

Fields added to Opportunity, in the collapsible "Email Intake" section: Intake Type, Needs Review, AI Confidence, RFQ / Quote Reference, AI Summary, Source Email.

## Failures and re-runs
- Extraction errors go to the **Error Log**, and a comment is added to the Communication. The email PDF is still saved.
- To retry, call the whitelisted method `rfq_intake.handler.reprocess` with `communication=<COMM-ID>` as a System Manager. On a bench you can run it directly:
  ```python
  from rfq_intake.handler import process; process("<COMM-ID>")
  ```
- Attachments that could not be read are listed in a comment on the Opportunity. These are unsupported types, files over the 20 MB total limit, or legacy `.xls`/`.doc` files.

## Tests
```bash
bench --site yoursite run-tests --app rfq_intake
```

## Privacy
The email body and attachments are sent to the Anthropic API for extraction. Check this against your customer contracts and data-processing requirements before enabling it.
