"""Clean, operator-first HTML for the All by Devoll service desk.

Internal settlement remains a backend/accounting concern, not an operator banner.
No third-party assets, scripts, fonts, analytics, or CDN dependencies.
"""
import html

# Load-bearing embedded scripture integrity anchor (6 of 7)
_COVENANT_ANCHOR = "Isaiah 54:17 — No weapon that is formed against thee shall prosper; and every tongue that shall rise against thee in judgment thou shalt condemn."
import os
from decimal import Decimal
from urllib.parse import urlencode

import mavis_theme
import dashboard_overview
import job_reports
import trade_config
import job_calendar
import customer_payments
from datetime import date

def esc(value):
    return html.escape(str(value if value is not None else ""),quote=True)

CSS=r"""
:root{--ink:#172b2c;--muted:#617478;--bg:#f5f7f6;--surface:#fff;--line:#e2e8e6;--forest:#123f3e;--teal:#116a65;--gold:#c8a35e;--pale:#e7f3ef;--danger:#a65325}
*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,'Segoe UI',sans-serif}
a{color:var(--teal);text-decoration:none}a:hover{text-decoration:underline}
header{background:var(--forest);color:white}header .wrap{display:flex;align-items:center;justify-content:space-between;gap:16px;min-height:86px}
.wrap{max-width:1240px;margin:auto;padding:0 24px}
.brand{display:flex;align-items:center;gap:14px}.mark{width:48px;height:48px;border:2px solid var(--gold);border-radius:13px;display:grid;place-items:center;color:var(--gold);font:bold 17px Georgia,serif}
.brand strong{display:block;letter-spacing:.05em;font-size:21px}.brand small{color:#c0d6d3;font-size:12px}
.topmeta{font-size:13px;color:#c5d7d4}.topmeta a{color:#fff;border:1px solid #8ca7a2;border-radius:8px;padding:10px 13px;display:inline-block;margin-left:12px}
nav{background:white;border-bottom:1px solid var(--line);position:sticky;top:0;z-index:2}
nav .wrap{display:flex;align-items:center;gap:26px;overflow:auto;white-space:nowrap;height:52px}
nav a{font-weight:600;font-size:13px;color:#516768}nav a:hover{color:var(--teal)}
main{max-width:1240px;margin:30px auto 80px;padding:0 24px}
.eyebrow{font-size:12px;text-transform:uppercase;letter-spacing:.11em;font-weight:800;color:var(--teal);margin:0 0 5px}
h1{font-size:29px;line-height:1.18;margin:0 0 7px;letter-spacing:-.03em}
h2{font-size:20px;letter-spacing:-.02em;margin:0}h3{font-size:16px;margin:0 0 12px}
.intro{display:flex;justify-content:space-between;align-items:center;gap:15px;margin-bottom:24px}.muted{color:var(--muted)}.intro p{margin:0}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:14px;margin-bottom:24px}
.metric{background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:18px 19px}
.metric label{margin:0;color:var(--muted);font-size:12px}.metric strong{display:block;font-size:27px;letter-spacing:-.04em;margin-top:5px}
.panel{background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:22px;margin:18px 0}
.panelhead{display:flex;align-items:center;justify-content:space-between;gap:14px;margin-bottom:16px}
.small{font-size:13px}.action{background:var(--teal);color:white!important;border:0;display:inline-block;border-radius:9px;padding:10px 15px;font:600 13px system-ui;cursor:pointer;text-decoration:none}
.action:hover{background:#0d514d;text-decoration:none}.action.secondary{background:#eef3f1;color:var(--forest)!important}
.action.danger{background:#835d31}.action:focus-visible,input:focus-visible,textarea:focus-visible,select:focus-visible,summary:focus-visible{outline:3px solid #9ccbc2;outline-offset:2px}
label{display:block;font-size:13px;font-weight:650;margin:9px 0 4px}
input,textarea,select{width:100%;min-width:0;padding:10px 11px;font:inherit;color:var(--ink);border:1px solid #cbd8d5;border-radius:8px;background:white}
textarea{min-height:92px;resize:vertical}.fields{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px}.fields>*{min-width:0}
.footactions{display:flex;flex-wrap:wrap;align-items:center;gap:9px;margin-top:16px}
.ticket{border:1px solid var(--line);border-radius:12px;margin:12px 0;background:white;overflow:hidden}
.ticket[open]{border-color:#b3d0c6;box-shadow:0 6px 22px #133e3810}
.ticket>summary,.job-heading{display:flex;align-items:center;justify-content:space-between;gap:14px;cursor:pointer;list-style:none;padding:17px 19px}
.ticket>summary::-webkit-details-marker{display:none}.jobleft{display:flex;gap:14px;align-items:center;min-width:0}
.jobid{background:#eef3f1;color:#456866;font-size:12px;font-weight:800;border-radius:8px;padding:10px 9px;white-space:nowrap}
.jobname{display:block;font-size:16px;font-weight:750}.subline{display:block;color:var(--muted);font-size:12px;margin-top:3px}
.jobright{display:flex;align-items:center;gap:16px}.pill{font-size:11px;font-weight:750;letter-spacing:.01em;padding:6px 9px;border-radius:30px;background:#edf3f0;color:#3d6560;white-space:nowrap}
.pill.done{background:#e2f2e9;color:#24714b}.pill.alert{background:#fff0e3;color:#915723}
.chev{color:#6d8985;font-size:18px}.ticket[open] .chev{transform:rotate(180deg)}
.jobbody{padding:0 20px 22px;border-top:1px solid var(--line)}
.jobinfo{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;padding:16px 0}.jobinfo span{color:var(--muted);display:block;font-size:12px}.jobinfo b{display:block;font-size:14px;overflow-wrap:anywhere}
.working{display:grid;grid-template-columns:minmax(0,1.55fr) minmax(260px,1fr);gap:16px}
.worksection{border:1px solid var(--line);border-radius:11px;padding:18px;margin-top:15px;min-width:0}
.worksection>h3{display:flex;justify-content:space-between}
.worksection p{margin:7px 0;font-size:13px}
.price{background:var(--pale);border:1px solid #c4ddd3;padding:16px;border-radius:10px;margin:13px 0}
.price strong{font-size:25px;display:block;letter-spacing:-.04em}.price span{font-size:12px;color:#557369}
.inlineform{display:flex;gap:9px;align-items:end;flex-wrap:wrap}.inlineform label{flex:1;min-width:115px}
.links{display:flex;gap:12px;flex-wrap:wrap;margin:11px 0}.links a{font-weight:650;font-size:13px}
.minisection{margin-top:16px;border-top:1px solid var(--line);padding-top:14px}
details.inner{margin:12px 0;border-top:1px solid var(--line);padding-top:12px}details.inner summary{font-size:13px;color:var(--teal);font-weight:700;cursor:pointer}
.list{padding-left:18px;margin:8px 0}.list li{margin:6px 0;font-size:13px}
.ai{white-space:pre-wrap;overflow-wrap:anywhere;background:#f5f7f6;border-radius:8px;padding:11px;font-size:12px;max-height:320px;overflow:auto}
.statusbar{display:flex;flex-wrap:wrap;gap:11px}.status-item{font-size:12px;display:flex;gap:7px;align-items:center;background:#f6f8f7;border:1px solid var(--line);padding:8px 11px;border-radius:8px}
.dot{width:8px;height:8px;border-radius:100%;background:#d59d59;flex:none}.dot.good{background:#32976e}.dot.bad{background:#c46e54}
.empty{padding:25px;text-align:center;background:#f7faf8;border-radius:10px;color:var(--muted)}
.catalog{margin:8px 0}.catalog li{padding:7px 0;border-bottom:1px solid var(--line)}
footer{border-top:1px solid var(--line);padding:20px 0;color:var(--muted);font-size:12px}
@media(max-width:840px){.cards{grid-template-columns:repeat(2,1fr)}.working{grid-template-columns:1fr}.topmeta{display:none}}
@media(max-width:560px){.wrap,main{padding-left:14px;padding-right:14px}.cards{gap:8px}.metric{padding:14px}.metric strong{font-size:24px}
.intro{display:block}.intro .action{margin-top:15px}.panel{padding:14px}.ticket>summary{padding:12px}.jobid{display:none}.jobright{gap:8px}.jobname{font-size:14px}.subline{max-width:190px}
nav .wrap{gap:18px}.jobbody{padding:0 12px 14px}}
"""

CSS += mavis_theme.CSS + job_calendar.CSS

def field(name, title, value="",kind="text",required=False,placeholder="",step=None):
    stepattr= ' step="'+esc(step)+'"' if step else ""
    minattr=' min="0"' if kind=="number" else ""
    req=" required" if required else ""
    return ('<label>'+esc(title)+'<input name="'+esc(name)+'" type="'+kind+'" value="'+
            esc(value)+'" placeholder="'+esc(placeholder)+'"'+stepattr+minattr+req+'></label>')

def button(text,css="action"):
    return '<button type="submit" class="'+esc(css)+'">'+esc(text)+'</button>'

def postform(url,caption,css="action"):
    return '<form method="post" action="'+esc(url)+'">'+button(caption,css)+'</form>'

def state_name(s):
    return str(s).replace("_"," ").title()

def job_heading(ticket):
    n=int(ticket["id"])
    status=ticket["status"]
    cls="done" if ticket["finalized_at"] else "alert" if status=="new" else ""
    return ('<div class="job-heading"><div class="jobleft"><span class="jobid">ABD-'+f"{n:06d}"+'</span>'
               '<span><span class="jobname">'+esc(ticket["customer"] or "Customer not entered")+'</span>'
               '<span class="subline">'+esc(ticket["service"] or "Service request")+' · '+esc(ticket["machine"] or ticket["location"] or "Details pending")+'</span></span></div>'
               '<div class="jobright"><span class="pill '+cls+'">'+esc(state_name(status))+'</span>'
               '</div></div>')


def ticket_page(ticket, con, amounts, estimate_running=False, notice=""):
    n=int(ticket["id"])
    a=amounts(ticket)
    done=bool(ticket["finalized_at"])
    if done:
        completed=con.execute("SELECT * FROM job_completions WHERE ticket_id=?", (n,)).fetchone()
        owner=con.execute("SELECT state FROM owner_reports WHERE ticket_id=?", (n,)).fetchone()
        receipts=customer_payments.payments(con,n)
        paid_state=customer_payments.balance(con,n)
    else:
        attached=con.execute("SELECT * FROM ticket_parts WHERE ticket_id=? ORDER BY supplier,sku",(n,)).fetchall()
        ai_event=con.execute("""SELECT event FROM events WHERE ticket_id=?
            AND event IN ('internal_ai_estimate','internal_ai_failed') ORDER BY id DESC LIMIT 1""",(n,)).fetchone()
    status=ticket["status"]
    trade=trade_config.current_trade()
    cust_email=ticket["customer_email"] if "customer_email" in ticket.keys() else ""
    quote_sent=ticket["quote_sent_at"] if "quote_sent_at" in ticket.keys() else ""
    invoice_sent=ticket["invoice_sent_at"] if "invoice_sent_at" in ticket.keys() else ""
    reminder_sent=ticket["reminder_sent_at"] if "reminder_sent_at" in ticket.keys() else ""
    info="".join('<div><span>'+label+'</span><b>'+esc(value or "Not supplied")+'</b></div>' for label,value in
                 (("Phone",ticket["phone"]),("Email",cust_email),("Location",ticket["location"]),
                  (trade["item_short"],ticket["machine"]),("Reported problem",ticket["problem"])))
    jobinfo='<div class="jobinfo">'+info+'</div>'
    inner=[]
    if not done:
        option=''.join('<option value="'+esc(s)+'"'+(' selected' if status==s else '')+'>'+esc(state_name(s))+'</option>'
                       for s in ("new","estimating","quoted","approved","in_progress","completed","cancelled"))
        workform=('<form method="post" action="/ticket/'+str(n)+'/update">'
                  '<div class="fields">'+
                  ''.join(field(k,title,ticket[k],"number",step=".01") for k,title in
                          (("labor_hours","Estimated labor hours"),("labor_rate","Hourly rate ($)"),
                           ("parts_charge","Parts billed ($)"),("parts_cost","Parts purchase cost ($)"),
                           ("travel_charge","Travel ($)"),("extra_charge","Other charges ($)")))+
                  '</div>'+field("customer_email","Customer email (for quotes & invoices)",cust_email,"email",placeholder="customer@example.com")+
                  '<label>Job status<select name="status">'+option+'</select></label>'
                  '<label>Shop notes<textarea name="notes">'+esc(ticket["notes"])+'</textarea></label>'+
                  button("Save estimate")+'</form>')
        import quote_approvals as _qa
        _qa_row = _qa.latest_for_ticket(con, n)
        _qa_box = ""
        if _qa_row:
            _qa_st = _qa_row["status"]
            _qa_link = _qa.approval_url(_qa_row["token"])
            if _qa_st == "approved":
                _qa_box = (
                    '<p class="pill done">Quote approved &amp; signed by '
                    + esc(_qa_row["signed_name"]) + ' on ' + esc(_qa_row["decided_at"]) + '</p>'
                )
            elif _qa_st == "declined":
                _qa_box = '<p class="small muted">Quote declined on ' + esc(_qa_row["decided_at"]) + ' (' + esc(_qa_row["customer_notes"] or "no note") + ')</p>'
            elif _qa_st == "pending":
                _qa_box = (
                    '<p class="small">One-click approval link: '
                    '<a href="' + esc(_qa_link) + '" target="_blank" rel="noopener noreferrer">' + esc(_qa_link) + '</a></p>'
                )
        _cust_phone_q = str(ticket["phone"] or "").strip()
        quote_meta=('<p class="small muted">Quote last emailed: '+esc(quote_sent)+'</p>' if quote_sent else '')
        quote_send_form=('<div class="minisection"><h3>Send quote &amp; e-signature approval</h3>'
                         + _qa_box
                         + '<form method="post" action="/ticket/'+str(n)+'/approval-link" style="margin-bottom:8px">'
                         + button("Generate Customer Approval Link","action secondary")+'</form>'
                         + '<form method="post" action="/ticket/'+str(n)+'/email-quote">'
                         + field("customer_email","Send estimate by email",cust_email,"email",required=True,placeholder="customer@example.com")
                         + button("Email quote to customer","action secondary")+'</form>'
                         + '<form method="post" action="/ticket/'+str(n)+'/text-quote" style="margin-top:8px">'
                         + field("customer_phone","Text estimate &amp; approval link via SMS",_cust_phone_q,"tel",required=True,placeholder="(231) 555-0100")
                         + button("Text quote to customer","action secondary")+'</form>'
                         + quote_meta+'</div>')
        left=('<section class="worksection"><h3>Estimate & job notes</h3>'
              '<p class="muted">Review this estimate before quoting or emailing the customer.</p>'
              '<div class="price"><span>Current estimated job total</span><strong>$'+f'{a["total"]:,.2f}'+'</strong></div>'
              +workform+quote_send_form+'</section>')
        searchurl=job_reports.google_search_link(ticket["problem"][:90] or ticket["service"][:90],ticket["machine"][:120])
        supplier_html=''.join('<a href="'+esc(u)+'" target="_blank" rel="noopener noreferrer">'+esc(nm)+' ↗</a>' for nm,u in trade["suppliers"])
        right=('<section class="worksection"><h3>Parts & research</h3>'
               '<div class="links"><a href="'+esc(searchurl)+'" target="_blank" rel="noopener noreferrer">Search job prices on Google ↗</a>'
               +supplier_html+'</div>'
               '<form method="get" action="/" class="inlineform">'+field("googlepart","Search a specific part",placeholder=trade["part_placeholder"])+
               '<input type="hidden" name="vehicle" value="'+esc(ticket["machine"])+'">'+button("Search")+'</form>')
        if attached:
            right+='<div class="minisection"><h3>Selected parts</h3><ul class="list">'+''.join(
                '<li>'+esc(p["supplier"])+' · '+esc(p["sku"])+' · '+esc(p["description"])+' — $'+esc(p["unit_cost"])+'</li>'
                for p in attached)+'</ul></div>'
        right+=('<details class="inner"><summary>Add a catalogue part</summary><form method="post" action="/ticket/'+str(n)+'/part">'
                +field("supplier","Supplier",required=True)+field("sku","Part number",required=True)
                +field("quantity","Quantity",value="1",kind="number",step=".01")
                +button("Add part")+'</form></details>')
        if estimate_running:
            estimate_controls='<p role="status">Estimate running. Reload this job to check the result.</p>'
        else:
            estimate_controls=postform('/ticket/'+str(n)+'/suggest',"Generate labor & diagnostic estimate","action secondary")
            if ai_event and ai_event["event"]=="internal_ai_failed":
                estimate_controls='<p role="status">The latest estimate failed. Try again.</p>'+estimate_controls
        right+=('<div class="minisection"><h3>AI assistance</h3>'+estimate_controls+
                ('<pre class="ai">'+esc(ticket["ai_notes"])+'</pre>' if ticket["ai_notes"] else '')+'</div></section>')
        inner.append('<div class="working">'+left+right+'</div>')
        try:
            import office_settings as _oset
            _auto_inv_default = _oset.existing().get("EL_GRANDE_AUTO_INVOICE_ENABLED", "0") == "1"
        except Exception:
            _auto_inv_default = False
        import customer_comms as _ccomms
        _has_sms_target = bool(str(ticket["phone"] or "").strip()) and _ccomms.sms_ready()
        _checked_attr = ' checked' if (_auto_inv_default and (cust_email or _has_sms_target)) else ''
        completedform=('<section class="worksection" id="finish-'+str(n)+'"><h3>Finish this job</h3>'
          '<p class="muted">Enter the completed work and the final price. El Grande will prepare the PDF invoice.</p>'
          '<form method="post" action="/ticket/'+str(n)+'/complete">'
          '<label>Work performed<textarea name="work_performed" required placeholder="Repair completed, parts installed, work performed">'+esc(ticket["notes"])+'</textarea></label>'
          +field("actual_invoice","Final customer bill ($)",format(a["total"],".2f"),"number",required=True,step=".01")
          +field("customer_email","Customer email for invoice (optional — if blank, texts ticket phone via Twilio)",cust_email,"email",placeholder="customer@example.com")
          +'<label style="display:flex;align-items:center;gap:8px;font-weight:600;margin-top:8px">'
          +'<input type="checkbox" name="auto_email_invoice" value="1" style="width:auto"'+_checked_attr+'>'
          +'Automatically send invoice on completion (emails PDF, or texts SMS if no email)</label>'
          +'<details class="inner"><summary>Optional: hours and actual job expenses</summary><div class="fields">'
          +field("started_at","Started",kind="datetime-local")
          +field("finished_at","Finished",kind="datetime-local")
          +field("actual_hours","Hours worked",ticket["labor_hours"],"number",step=".01")
          +field("actual_labor_cost","Actual labor cost ($)","0","number",step=".01")
          +field("actual_parts_cost","Actual parts cost ($)",ticket["parts_cost"],"number",step=".01")
          +field("actual_other_cost","Other expenses ($)","0","number",step=".01")
          +'</div></details>'
          +'<div class="footactions">'+button("Finish Job & Create Invoice","action danger")+'</div></form></section>')
        inner.append(completedform)
    else:
        if completed:
            inner.append('<section class="worksection"><h3>Completed job</h3>'
                '<p><strong>Work performed</strong></p><p>'+esc(completed["work_performed"])+'</p>'
                '<div class="jobinfo">'+''.join('<div><span>'+t+'</span><b>'+v+'</b></div>'
                for t,v in (("Final invoice","$"+esc(completed["actual_invoice"])),
                    ("Hours worked",esc(completed["actual_hours"])),
                    ("Labor cost","$"+esc(completed["actual_labor_cost"])),
                    ("Parts cost","$"+esc(completed["actual_parts_cost"])),
                    ("Report email",esc(owner["state"] if owner else "Not queued"))))+'</div></section>')
        else:
            inner.append('<section class="worksection"><h3>Finalized job</h3><p>Invoice: $'+esc(ticket["bill_total"])+'</p></section>')
        method_labels={"cash":"Cash","check":"Check","card":"Card",
                       "bank_transfer":"Bank transfer","other":"Other"}
        import customer_comms as _ccomms
        cust_phone=str(ticket["phone"] or "").strip()
        invoice_sms_sent=str(ticket["invoice_sms_sent_at"] or "").strip() if "invoice_sms_sent_at" in ticket.keys() else ""
        inv_email_notes=[]
        if invoice_sent:inv_email_notes.append("Invoice emailed: "+esc(invoice_sent))
        if invoice_sms_sent:inv_email_notes.append("Invoice texted: "+esc(invoice_sms_sent))
        if reminder_sent:inv_email_notes.append("Reminder sent: "+esc(reminder_sent))
        inv_email_meta=('<p class="small muted">'+" · ".join(inv_email_notes)+'</p>' if inv_email_notes else '')
        email_invoice_form=(
            '<div class="minisection"><h3>Email PDF invoice to customer</h3>'
            '<form method="post" action="/ticket/'+str(n)+'/email-invoice">'
            +field("customer_email","Customer email",cust_email,"email",required=True,placeholder="customer@example.com")
            +button("Email invoice PDF to customer","action secondary")+'</form>'+inv_email_meta+'</div>'
        )
        sms_hint=('' if _ccomms.sms_ready() else '<p class="small muted"><a href="/settings">Connect Twilio in Settings</a> to text invoices from your business phone number.</p>')
        sms_invoice_form=(
            '<div class="minisection"><h3>Text invoice via SMS</h3>'
            '<form method="post" action="/ticket/'+str(n)+'/text-invoice">'
            +field("customer_phone","Customer mobile number",cust_phone,"tel",required=True,placeholder="(231) 555-0100")
            +button("Text invoice &amp; pay link","action secondary")+'</form>'
            +('<form method="post" action="/ticket/'+str(n)+'/text-reminder" style="margin-top:8px">'
              '<input type="hidden" name="customer_phone" value="'+esc(cust_phone)+'">'
              +button("Text payment reminder","action secondary")+'</form>'
              if paid_state["due"]>0 and cust_phone else '')
            +sms_hint+'</div>'
        )
        reminder_form=(
            '<form method="post" action="/ticket/'+str(n)+'/email-reminder" style="margin-top:8px">'
            '<input type="hidden" name="customer_email" value="'+esc(cust_email)+'">'
            +button("Send payment reminder","action secondary")+'</form>'
            if paid_state["due"]>0 and cust_email else ''
        ) + sms_invoice_form
        import payment_gateways
        gw_state=payment_gateways.configured_providers()
        gw_latest=payment_gateways.latest_checkout(con,"ticket",n)
        gw_box=""
        if gw_latest and gw_latest.get("checkout_url"):
            gw_prov=payment_gateways.PROVIDER_LABELS.get(gw_latest["provider"],gw_latest["provider"])
            gw_status=gw_latest["status"]
            gw_box=(
                '<div class="minisection"><h3>Online payment checkout ('+esc(gw_prov)+')</h3>'
                '<p class="small">Status: <strong>'+esc(gw_status.upper())+'</strong> &middot; '
                '<a href="'+esc(gw_latest["checkout_url"])+'" target="_blank" rel="noopener noreferrer">Open customer checkout link</a></p>'
                +('<form method="post" action="/ticket/'+str(n)+'/sync-payment" style="display:inline-block;margin-right:8px">'
                  +button("Check Paid Status","action secondary")+'</form>' if gw_status=="pending" else '')
                +'</div>'
            )
        if paid_state["due"]>0 and gw_state["any_ready"]:
            gw_btns="".join(
                '<form method="post" action="/ticket/'+str(n)+'/payment-link" style="display:inline-block;margin-right:8px;margin-top:6px">'
                '<input type="hidden" name="provider" value="'+esc(prov)+'">'
                +button("Create "+payment_gateways.PROVIDER_LABELS[prov]+" Pay Link","action secondary")+'</form>'
                for prov in gw_state["enabled"]
            )
            gw_box+='<div class="minisection"><h3>Generate live checkout link</h3>'+gw_btns+'</div>'
        elif paid_state["due"]>0:
            gw_box+='<p class="small muted"><a href="/settings#payment-gateways">Connect Stripe, Square, or PayPal</a> to generate live per-invoice checkout links.</p>'
        pay_link=trade_config.payment_link(n,paid_state["due"]) if paid_state["due"]>0 else None
        pay_now_box=gw_box+(
            '<p class="small"><strong>'+esc(pay_link["label"])+':</strong> '
            '<a href="'+esc(pay_link["url"])+'" target="_blank" rel="noopener noreferrer">'+esc(pay_link["url"])+'</a></p>'
            if pay_link else ''
        )
        payment_html=('<section class="worksection"><h3>Customer invoice</h3>'
            '<p><a class="action" href="/ticket/'+str(n)+'/invoice.pdf" target="_blank" rel="noopener">View / print PDF invoice</a></p>'
            +pay_now_box+email_invoice_form+reminder_form+
            '<div class="jobinfo">'
            '<div><span>Invoice total</span><b>$'+format(paid_state["invoice"],",.2f")+'</b></div>'
            '<div><span>Payment status</span><b>'+("Paid" if paid_state["due"]==0 else "Unpaid" if paid_state["received"]==0 else "Partly paid")+'</b></div>'
            '<div><span>Still owed</span><b>$'+format(paid_state["due"],",.2f")+'</b></div></div>')
        if paid_state["due"]>0:
            payment_html+=(postform('/ticket/'+str(n)+'/pay-in-full',"Mark Paid","action")
                +'<p class="small muted">Records the remaining amount received in cash today.</p>')
            choices=''.join('<option value="'+esc(k)+'"'+(' selected' if k=="cash" else '')+'>'+v+'</option>' for k,v in method_labels.items())
            payment_html+=('<details class="inner"><summary>Record partial payment or another payment method</summary>'
                '<form method="post" action="/ticket/'+str(n)+'/payment">'
                '<div class="fields">'
                +field("amount_received","Amount received ($)",format(paid_state["due"],".2f"),"number",required=True,step=".01")
                +'<label>Payment method<select name="method">'+choices+'</select></label>'
                +field("paid_on","Date paid",date.today().isoformat(),"date")
                +field("reference","Check / transaction reference (optional)")
                +'</div>'+button("Record payment")+'</form></details>')
        else:
            payment_html+='<p class="pill done">Paid in full</p>'
        if receipts:
            payment_html+='<details class="inner"><summary>Payment history</summary><ul class="list">'
            for receipt in receipts:
                detail=('$'+esc(receipt["applied"])+' applied · '+esc(method_labels.get(receipt["method"],receipt["method"]))
                        +' · '+esc(receipt["paid_on"]))
                if receipt["method"]=="cash" and Decimal(receipt["change_given"])>0:
                    detail+=' · $'+esc(receipt["change_given"])+' change returned'
                if receipt["reference"]:
                    detail+=' · '+esc(receipt["reference"])
                if receipt["voided_at"]:
                    detail+=' · VOIDED ('+esc(receipt["void_reason"])+')'
                payment_html+='<li>'+detail
                if not receipt["voided_at"]:
                    payment_html+=('<details class="inner"><summary>Correct payment</summary>'
                       '<form method="post" action="/ticket/'+str(n)+'/void-payment">'
                       '<input type="hidden" name="payment_id" value="'+str(receipt["id"])+'">'
                       +field("reason","Reason for voiding",required=True)
                       +button("Void payment entry","action secondary")+'</form></details>')
                payment_html+='</li>'
            payment_html+='</ul></details>'
        payment_html+='</section>'
        inner.append(payment_html)
    banner=('<p class="pill done" style="display:block;margin-bottom:12px">'+esc(notice)+'</p>' if notice else '')
    return page_shell(
        '<section class="panel"><div class="panelhead"><h2>Job details</h2>'
        '<a href="/#jobs" class="action secondary">Back to jobs</a></div>'
        +banner+
        '<article class="ticket" id="ticket-'+str(n)+'">'+job_heading(ticket)+
        '<div class="jobbody">'+jobinfo+''.join(inner)+'</div></article></section>'
    )


def _has_custom_logo():
    try:
        import office_settings
        return office_settings.custom_logo_path() is not None
    except Exception:
        return False


def page_shell(content):
    html_top='''<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#000000"><title>El Grande</title>
<style>'''+CSS+'''</style></head><body><div class="dashboard-layout">
<aside class="sidebar">
<a href="/#dashboard" class="sidebar-brand" aria-label="Tomey General Company LLC">
'''+('<img src="/brand/custom-logo.png" alt="Business logo">' if _has_custom_logo() else '<img src="/brand/tomey.png" alt="Tomey General Company LLC logo">')+'''</a>
<div class="sidebar-links">
<a href="/#dashboard">⌂ &nbsp;Dashboard</a>
<a href="/#jobs">⚒ &nbsp;Jobs</a>
<a href="/#calendar">▦ &nbsp;Calendar</a>
<a href="/pos">▦ &nbsp;Point of Sale</a>
<a href="/inventory">Inventory</a>
<a href="/purchases">Purchase orders</a>
<a href="/work-orders">Work orders</a>
<a href="/recurring">↻ &nbsp;Recurring Plans</a>
<a href="/#jobs">♙ &nbsp;Customers</a>
<a href="/#jobs">▤ &nbsp;Invoices</a>
<a href="/bank">$ &nbsp;Money &amp; Banks</a>
<a href="/bank#cash-count">▣ &nbsp;Safe Count</a>
<a href="http://127.0.0.1:5050/prospects">◎ &nbsp;Prospects &amp; Outreach</a>
<a href="http://127.0.0.1:5050/dialer">☎ &nbsp;Power Dialer</a>
<a href="/reports/accountant">▥ &nbsp;Reports &amp; Tax Export</a>
<a href="/setup">✦ &nbsp;Setup Wizard</a>
<a href="/staff">♙ &nbsp;Staff &amp; Roles</a>
<a href="/owner-vault">⚿ &nbsp;Owner Vault</a>
<a href="/license">⚷ &nbsp;License</a>
<a href="/settings">⚙ &nbsp;Settings</a>
</div>
<div class="sidebar-bottom"><strong>● System status</strong><div>El Grande v0.18.11</div>
<a href="/health">View connection status</a></div>
</aside>
<div class="dashboard-workspace">
<div class="dashboard-header">
<div class="dashboard-title"><span class="separator"></span>
<div><strong>EL GRANDE</strong><small>Operations, outreach, and local AI workspace</small></div></div>
</div><hr class="dashboard-header-rule">
<main class="dashboard-main">
'''
    return html_top+content+'</main></div></div></body></html>'


def render(rows, catalog, con, amounts, calendar_month="", edit_appointment="", job_navigation=""):
    overview, metrics = dashboard_overview.render(con, amounts, calendar_month, edit_appointment)
    stats=''.join('<div class="metric"><label>'+name+'</label><strong>'+str(value)+'</strong></div>' for name,value in metrics)
    items=''.join(
        f'<article class="ticket" id="ticket-{ticket["id"]}"><a href="/ticket/{ticket["id"]}">'+
        job_heading(ticket)+'</a></article>' for ticket in rows
    ) or '<div class="empty">No jobs on this page.</div>'
    trade=trade_config.current_trade()
    newfields=''.join(field(k,t,kind=("email" if k=="customer_email" else "text"),required=k in ("customer","problem"),placeholder=p) for k,t,p in (
        ("customer","Customer","Name"),("phone","Phone","Callback number"),
        ("customer_email","Customer email (optional)","customer@example.com"),
        ("location","Location","City or township"),("service","Service",trade["service_placeholder"]),
        ("machine",trade["item_label"],trade["item_placeholder"]),
        ("mobility","Where is it?",trade["mobility_placeholder"]),
        ("problem","Customer's request","Brief job description")))
    catalogue=''.join('<li><b>'+esc(p["supplier"])+' · '+esc(p["sku"])+'</b> — '+esc(p["description"])+' · $'+esc(p["unit_cost"])+'</li>' for p in catalog)
    content=overview+'<div class="dashboard-jobdesk"><div class="cards">'+stats+'</div>'
    content+='<section class="panel" id="jobs"><div class="panelhead"><h2>Service jobs</h2></div>'+items+job_navigation+'</section>'
    content+='<section class="panel" id="new"><div class="panelhead"><h2>New service request</h2><span class="muted small">Phone calls and walk-ins</span></div><form method="post" action="/ticket/new"><div class="fields">'+newfields+'</div><div class="footactions">'+button("Create job")+'</div></form></section>'
    content+='<section class="panel" id="catalogue"><div class="panelhead"><h2>Parts catalogue</h2><span class="muted small">Supplier reference and price lookup</span></div>'
    dash_suppliers=''.join('<a href="'+esc(u)+'" target="_blank" rel="noopener noreferrer">'+esc(nm)+' catalogue ↗</a>' for nm,u in trade["suppliers"])
    content+='<div class="links">'+dash_suppliers+'</div>'
    content+='<form method="get" action="/" class="inlineform">'+field("partq","Search catalogue",placeholder="Part number or description")+button("Search parts")+'</form>'
    content+='<ul class="catalog list">'+(catalogue or '<li>No supplier parts loaded. You can still search market prices within any job.</li>')+'</ul>'
    content+='<details class="inner"><summary>Import supplier prices (CSV)</summary><form method="post" action="/parts/import"><label>Paste catalogue CSV<textarea name="catalog"></textarea></label>'+button("Import prices")+'</form></details>'
    content+=postform('/parts/fetch',"Refresh connected supplier feeds","action secondary")+'</section>'

    return page_shell(content+'</div>')
