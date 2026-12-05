# Crayon Sales — Sales to Dispatch

The sales-to-dispatch app for Crayon Roofings & Structures, at **app.crayonroofings.com**.

**Flow:** Enquiry → Quotation → Sales Order (approval) → Cutting Program → Dispatch

**Stack:** FastAPI (Python) + Neon Postgres, hosted on Vercel. Build **C04**.

## Folder layout
```
api/index.py        backend (all API routes + quote/DC print pages)
public/index.html   frontend (single page)
public/logo.png     Crayon logo
requirements.txt    Python packages
vercel.json         routing for Vercel
.env.example        environment variables to set in Vercel
```

## Deploy
1. **Neon:** create a database called `crayon_sales` and copy its connection string.
2. **Vercel:** Add New → Project → import `BSC23609/crayon-sales`. Framework preset: **Other**.
3. **Environment variables** (Settings → Environment Variables):
   - `DATABASE_URL`: the Neon connection string
   - `SECRET_KEY`: any long random text
   - `ADMIN_EMAIL` / `ADMIN_PASSWORD`: the first admin login. This account is created automatically on the first visit.
   - `WATI_API_URL`, `WATI_TOKEN`: needed for **Forgot password**. The 6-digit code is sent on WhatsApp through WATI using the `otp_password2` template, which you can change with `WATI_OTP_TEMPLATE`. It goes to the mobile number saved on the user in Admin → Users. If these aren't set, users are told to ask their admin, who can reset passwords in Admin → Users.
4. Deploy, then open the site. Tables and sample products are created automatically.
5. **Domain:** Vercel → Settings → Domains → add `app.crayonroofings.com`, then add the CNAME record it shows (`app` → `cname.vercel-dns.com`) in the crayonroofings.com DNS.

## First-time setup in the app
1. **Settings:** enter the company address and GSTIN, the maximum discount without approval (default 3%) and the quotation terms.
2. **Products & Rates:** replace the sample items with the real rate list and set rates.
   - **Sell by:** running ft (`rft`), sq ft, kg, nos or box.
   - **Kg per rft:** needed only when a sheet is priced per kg.
   - **Cover width:** needed only when a sheet is priced per sq ft.
3. **Users:** add staff with roles `sales`, `approver`, `production`, `dispatch` or `admin`. Separate roles with commas.
4. **Customers:** enter a credit limit for each customer. A limit of 0 means cash or advance only.

## Rules built in
- **Numbering:** `CRS/ENQ|QT|SO|DC/26-27/0001`, resetting each financial year.
- **Quotes:** quantity = length × pieces for rft, kg and sq ft items. GST is applied line by line after the discount, and freight is added at the end. A revision creates R1, R2 and so on, and marks the old version as Revised.
- **Approval:** a sales order goes to **Pending Approval** when the discount is above the limit, or when the customer's open order balance minus the advance is above their credit limit. Otherwise it is approved automatically.
- **Production status:** planning cutting moves the order to *In Production*. When every cutting line is Done, the order becomes *Ready*.
- **Dispatch:** partial dispatches are allowed, and the app won't let you load more pieces than are left on the order. When everything has gone out, the order becomes *Dispatched*. The DC prints on Crayon letterhead.
- **Printing:** quotes and DCs print from the browser (Print → Save as PDF).

## Next phases
- WATI WhatsApp: send the quote or DC to the customer and use OTP login.
- Push invoices to Tally.
- Generate e-way bills through a GST provider. Until then, the e-way bill number is typed in by hand.
- Add a tile on the group app hub.

## Production (build C14)
- **Job Cards** (Production → Job Cards): Crayon format `CRS / dd / mm / yyyy / nnn` (numbering restarts every day). Created from a Sales Order or standalone. Sheet lines follow the Excel formula: qty = (ft + in/12) × 0.305 × coil SW × nos (SQM uses coil SW 4 = 1.22 m coil; KG uses kg per metre). Coil in / out weight per line reduces the coil balance. Print layout matches the paper job card.
- **Purlin job cards**: choose a section (Masters → Purlin sections); weight = length mm / 1000 × kg/m × nos. Customer drawings are attached as PDFs.
- **Coil Stock**: every JSW coil with invoice, rate, grade, TC no and the invoice + test certificate PDF. Balance updates from job cards. The delivery challan lists the coils / TCs used for that order.
- **Production Analysis**: monthly SQM and KG, colours, thickness, types, brands, top customers (history 2023 – Sept 2026 imported from RETAIL_MASTER_2.xlsx).
- **Admin → Import Data**: upload `crayon_import.json` once (safe to repeat).
- New role: `purchase` (coil inward).


## Four modules (builds C23-C26)

- **CRM**: Lead Inbox (WATI WhatsApp + website forms -> leads for the lead owner, WhatsApp alert), Leads, Follow-ups, Visits, Travel / KM.
- **Sales -> Dispatch**: Enquiries, Quotations, Sales Orders uploaded as Tally PDFs, Production Program (job cards from the SO cut list),
  Dispatch Program (SO qty vs produced vs dispatched, +-2%), Dispatches, Customers, Products.
- **Purchase**: JSW purchase register (coil level, JSW despatch Excel upload), credit notes receivable, JSW price lists, purchase vs sales,
  job-work coils, coil stock.
- **Requests**: gate pass / outpass / late arrival and expense claims (reporting-manager approval, one-tap WhatsApp links), claim payments,
  gate pass register, petty cash.

Extra Vercel environment variables:

| Name | Use |
|---|---|
| `APP_URL` | `https://app.crayonroofings.com` (links in WhatsApp messages) |
| `WATI_API_URL`, `WATI_TOKEN` | same WATI account as Bharat Steel - needed for every WhatsApp message |
| `ANTHROPIC_API_KEY` (optional) | sorts unclear WhatsApp chats (Crayon / not ours) |

WATI templates to create (Utility). Button URLs: `APP_URL/r/ga/{{token}}` approve, `/r/gr/{{token}}` reject (gate pass),
`/r/ca/{{token}}`, `/r/cr/{{token}}` (claims).

| Template | Variables |
|---|---|
| crayon_lead_assigned | name, lead, phone, message, source |
| crayon_followup_reminder | name, customer, task, time |
| crayon_gatepass_request | name, ref, requester, type, purpose, date, time, token |
| crayon_gatepass_result | name, ref, type, status, approver, reason |
| crayon_claim_request | name, ref, requester, form, period, total, token |
| crayon_claim_result | name, ref, status, by, total, note |

Webhooks: WATI > Webhooks > `APP_URL/hook/wati?t=<token>` (Message Received). Website forms POST to `APP_URL/hook/web`.
Daily follow-up reminder: external cron opens `APP_URL/api/cron/daily?t=<token>` each morning. The token is shown in CRM > Lead Inbox (admin).
