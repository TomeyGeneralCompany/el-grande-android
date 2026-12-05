"""Power Dialer & Live Bridge web workspace and API routes."""

from __future__ import annotations

from datetime import datetime
import html
import json

from flask import Blueprint, Response, jsonify, request

from dialer import bridge
from storage import store
from webui.theme import EL_GRANDE_CSS, shell_close, shell_open

bp = Blueprint("dialer", __name__)


def _summary_payload(conn, cfg: dict) -> dict:
    today = datetime.now().strftime("%Y-%m-%d")
    ready, ready_detail = bridge.is_configured(cfg)
    in_hours, hours_detail = bridge.check_calling_hours(cfg=cfg)
    summary = store.dialer_summary(
        conn, day=today, daily_cap=int(cfg["daily_call_cap"])
    )
    return {
        "configured": ready,
        "config_detail": ready_detail,
        "in_calling_hours": in_hours,
        "calling_hours_detail": hours_detail,
        "mode": cfg["mode"],
        "from_number": cfg.get("from_number", ""),
        "agent_phone": cfg.get("agent_phone", ""),
        "summary": summary,
    }


@bp.route("/api/dialer/queue")
def api_dialer_queue():
    include_called = request.args.get("include_called") == "1"
    focus_key = str(request.args.get("lead") or "").strip()
    cfg = bridge.dialer_config()
    now_iso = datetime.now().isoformat(timespec="seconds")
    with store.connect() as conn:
        queue = store.dialer_queue(
            conn, now=now_iso, limit=80, include_called=include_called
        )
        if focus_key and not any(row["place_key"] == focus_key for row in queue):
            focused = store.get_lead_for_dialer(conn, focus_key)
            if focused and focused.get("dial_phone") and not focused.get("call_suppressed"):
                queue.insert(0, focused)
        elif focus_key:
            queue.sort(key=lambda row: 0 if row["place_key"] == focus_key else 1)
        calls = store.recent_calls(conn, limit=25)
        meta = _summary_payload(conn, cfg)
    return jsonify({"ok": True, **meta, "queue": queue, "recent_calls": calls})


@bp.route("/api/dialer/call", methods=["POST"])
def api_dialer_call():
    data = request.get_json(force=True, silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Call request must be a JSON object."}), 400
    place_key = str(data.get("place_key") or "").strip()
    if not place_key:
        return jsonify({"error": "Pick a prospect to dial first."}), 400
    mode_override = str(data.get("mode") or "").strip() or None
    ignore_hours = bool(data.get("ignore_hours", False))
    try:
        with store.connect() as conn:
            result = bridge.place_bridge_call(
                conn,
                place_key=place_key,
                mode_override=mode_override,
                ignore_hours=ignore_hours,
            )
    except bridge.DialerError as err:
        return jsonify({"ok": False, "error": str(err)}), 400
    return jsonify(result)


@bp.route("/api/dialer/status/<call_sid>")
def api_dialer_status(call_sid: str):
    try:
        with store.connect() as conn:
            result = bridge.fetch_call_status(call_sid, conn=conn)
    except bridge.DialerError as err:
        return jsonify({"ok": False, "error": str(err)}), 400
    return jsonify(result)


@bp.route("/api/dialer/hangup", methods=["POST"])
def api_dialer_hangup():
    data = request.get_json(force=True, silent=True) or {}
    call_sid = str((data if isinstance(data, dict) else {}).get("call_sid") or "").strip()
    if not call_sid:
        return jsonify({"ok": False, "error": "Missing active call ID."}), 400
    try:
        with store.connect() as conn:
            result = bridge.hangup_call(call_sid, conn=conn)
    except bridge.DialerError as err:
        return jsonify({"ok": False, "error": str(err)}), 400
    return jsonify(result)


@bp.route("/api/dialer/disposition", methods=["POST"])
def api_dialer_disposition():
    data = request.get_json(force=True, silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "Outcome payload must be a JSON object."}), 400
    place_key = str(data.get("place_key") or "").strip()
    disposition = str(data.get("disposition") or "").strip().lower()
    notes = str(data.get("notes") or "").strip()
    callback_at = str(data.get("callback_at") or "").strip()
    raw_call_id = data.get("call_id")
    call_id = int(raw_call_id) if isinstance(raw_call_id, int) else None
    if not place_key or not disposition:
        return jsonify({"ok": False, "error": "Select a prospect and call outcome."}), 400
    now_iso = datetime.now().isoformat(timespec="seconds")
    try:
        with store.connect() as conn:
            saved = store.record_call_disposition(
                conn,
                place_key=place_key,
                disposition=disposition,
                now=now_iso,
                call_id=call_id,
                notes=notes,
                callback_at=callback_at,
            )
    except ValueError as err:
        return jsonify({"ok": False, "error": str(err)}), 400
    return jsonify({"ok": True, **saved})


@bp.route("/api/dialer/test-call", methods=["POST"])
def api_dialer_test_call():
    """Place a safe test call ONLY to the operator's own configured agent phone."""
    try:
        result = bridge.place_test_call()
    except bridge.DialerError as err:
        return jsonify({"ok": False, "error": str(err)}), 400
    return jsonify(result)


@bp.route("/dialer")
def dialer_page():
    cfg = bridge.dialer_config()
    ready, ready_detail = bridge.is_configured(cfg)
    mode = cfg["mode"]
    focus_lead = str(request.args.get("lead") or "").strip()
    page = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#000000">
<title>Power Dialer &amp; Live Bridge | El Grande</title>
<style>
""" + EL_GRANDE_CSS + """
</style><body>""" + shell_open(
        "dialer",
        "Power Dialer & Live Bridge",
        "Work down your compiled prospect list one live call at a time. Twilio dials through your business number and bridges straight to your phone — keeping you on the line, running light on your laptop, with zero robocalls and no public server required.",
    ) + """
  <div class="banner" id="config-banner">
    <strong>Bridge status:</strong>
    <span id="config-detail">""" + html.escape(ready_detail) + """</span>
    <span style="margin-left:10px"><a href="http://127.0.0.1:8765/settings#outreach-email">Configure phone bridge in Settings</a></span>
    <span style="margin-left:10px">
      <button type="button" class="secondary" id="test-call-btn" """ + ("" if ready else "disabled") + """>Test ring my phone</button>
    </span>
    <div id="test-call-msg" class="hint" aria-live="polite" style="margin-top:6px"></div>
  </div>

  <div class="stats">
    <div class="stat"><strong id="stat-waiting">—</strong><span class="muted">Callable in queue</span></div>
    <div class="stat"><strong id="stat-today">—</strong><span class="muted">Calls today / cap</span></div>
    <div class="stat"><strong id="stat-callbacks">—</strong><span class="muted">Callbacks due</span></div>
    <div class="stat"><strong id="stat-interested">—</strong><span class="muted">Interested / booked</span></div>
    <div class="stat"><strong id="stat-dnc">—</strong><span class="muted">Do-not-call numbers</span></div>
  </div>

  <div class="grid">
    <div>
      <section class="card" id="active-card">
        <div class="row" style="justify-content:space-between">
          <h2>Active prospect</h2>
          <div class="row">
            <label class="hint" for="bridge-mode">Bridge mode:</label>
            <select id="bridge-mode">
              <option value="prospect_first" """ + ("selected" if mode == "prospect_first" else "") + """>Dial prospect first → ring my phone on pickup</option>
              <option value="agent_first" """ + ("selected" if mode == "agent_first" else "") + """>Ring my phone first → dial prospect (zero delay)</option>
            </select>
          </div>
        </div>

        <div id="lead-empty" class="muted" style="margin:14px 0;display:none">
          No callable prospects are waiting right now. Import a CSV, run Chamber/Google discovery, or toggle “Include previously called” to review callbacks.
        </div>

        <div id="lead-box" style="margin-top:12px">
          <div class="lead-title" id="lead-name">Loading queue…</div>
          <div class="muted" id="lead-meta"></div>
          <div class="lead-phone" id="lead-phone"></div>
          <div class="row" id="lead-links" style="margin:6px 0 12px"></div>

          <div class="subcard">
            <strong>Researched talking points</strong>
            <ul class="points" id="lead-points"></ul>
          </div>

          <div class="status-bar" id="call-status" aria-live="polite">Ready to dial.</div>

          <div class="row" style="margin-bottom:10px">
            <button type="button" id="dial-btn">Call Now (Live Bridge)</button>
            <button type="button" class="danger" id="hangup-btn" disabled>Hang Up</button>
            <button type="button" class="secondary" id="skip-btn">Skip to Next</button>
            <a class="btn secondary" id="manual-tel" href="#">Dial manually (tel:)</a>
          </div>
          <label class="hint" style="display:flex;gap:8px;align-items:center;margin-bottom:12px">
            <input type="checkbox" id="ignore-hours">
            Allow dialing outside default local hours (8 AM – 8 PM) for another time zone
          </label>

          <hr class="eg-rule">
          <h3>Log call outcome</h3>
          <div class="disp-grid" id="disp-grid">
            <button type="button" class="disp-btn" data-disp="interested">Interested</button>
            <button type="button" class="disp-btn" data-disp="booked">Booked / Quote</button>
            <button type="button" class="disp-btn" data-disp="callback">Callback Later</button>
            <button type="button" class="disp-btn" data-disp="voicemail">Left Voicemail</button>
            <button type="button" class="disp-btn" data-disp="no_answer">No Answer</button>
            <button type="button" class="disp-btn" data-disp="busy">Busy</button>
            <button type="button" class="disp-btn" data-disp="wrong_number">Wrong Number</button>
            <button type="button" class="disp-btn" data-disp="not_interested">Not Interested</button>
            <button type="button" class="disp-btn" data-disp="do_not_call">Do Not Call (DNC)</button>
          </div>
          <div id="callback-row" style="display:none;margin:8px 0">
            <label class="hint" for="callback-at">Callback date &amp; time (optional): </label>
            <input type="datetime-local" id="callback-at">
          </div>
          <textarea id="call-notes" placeholder="Quick call notes (owner name, equipment/service needed, best time to follow up)…"></textarea>
          <div class="row" style="justify-content:space-between;margin-top:10px">
            <label class="hint" style="display:flex;gap:8px;align-items:center">
              <input type="checkbox" id="auto-advance" checked>
              Auto-advance to next prospect after saving outcome
            </label>
            <button type="button" id="save-disp-btn" disabled>Save Outcome</button>
          </div>
        </div>
      </section>

      <section class="card">
        <details open>
          <summary style="cursor:pointer;font-weight:700">Recent call log</summary>
          <div style="overflow:auto;margin-top:10px">
            <table>
              <thead>
                <tr><th>When</th><th>Business</th><th>Number</th><th>Status</th><th>Duration</th><th>Outcome &amp; notes</th></tr>
              </thead>
              <tbody id="recent-calls-body"></tbody>
            </table>
          </div>
        </details>
      </section>
    </div>

    <aside class="card">
      <div class="row" style="justify-content:space-between;margin-bottom:10px">
        <h2>Call queue</h2>
        <label class="hint" style="display:flex;gap:6px;align-items:center">
          <input type="checkbox" id="include-called"> Include called
        </label>
      </div>
      <div class="queue-list" id="queue-list"></div>
    </aside>
  </div>
""" + shell_close() + """
<script>
const FOCUS_LEAD = """ + json.dumps(focus_lead).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026") + """;
let state = {
  queue: [],
  currentIndex: 0,
  configured: """ + ("true" if ready else "false") + """,
  activeCallSid: null,
  activeCallId: null,
  pollTimer: null,
  selectedDisp: null,
};

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (cls) node.className = cls;
  return node;
}

function currentLead() {
  return state.queue[state.currentIndex] || null;
}

function stopPolling() {
  if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

function setStatus(msg) {
  document.getElementById('call-status').textContent = msg;
}

function renderStats(data) {
  const s = data.summary || {};
  document.getElementById('stat-waiting').textContent = s.callable_waiting ?? 0;
  document.getElementById('stat-today').textContent = (s.calls_today ?? 0) + ' / ' + (s.daily_cap ?? 40);
  document.getElementById('stat-callbacks').textContent = s.callbacks_due ?? 0;
  document.getElementById('stat-interested').textContent = s.interested_or_booked ?? 0;
  document.getElementById('stat-dnc').textContent = s.suppressed_numbers ?? 0;
  state.configured = Boolean(data.configured);
  document.getElementById('config-detail').textContent = data.config_detail || '';
  document.getElementById('test-call-btn').disabled = !state.configured;
}

function renderActiveLead() {
  const lead = currentLead();
  const emptyBox = document.getElementById('lead-empty');
  const leadBox = document.getElementById('lead-box');
  if (!lead) {
    emptyBox.style.display = 'block';
    leadBox.style.display = 'none';
    return;
  }
  emptyBox.style.display = 'none';
  leadBox.style.display = 'block';
  document.getElementById('lead-name').textContent = lead.name || 'Unnamed business';
  const metaParts = [lead.category, lead.address, lead.discovery_source].filter(Boolean);
  if (lead.call_count > 0) metaParts.push('Prior calls: ' + lead.call_count);
  if (lead.last_call_disposition) metaParts.push('Last: ' + lead.last_call_disposition.replaceAll('_', ' '));
  document.getElementById('lead-meta').textContent = metaParts.join(' · ');
  document.getElementById('lead-phone').textContent = lead.dial_phone || '—';

  const links = document.getElementById('lead-links');
  links.replaceChildren();
  if (lead.website && /^https?:\/\//i.test(lead.website)) {
    const a = el('a', lead.website);
    a.href = lead.website;
    a.target = '_blank';
    a.rel = 'noreferrer';
    links.append(a);
  }
  if (lead.email) {
    links.append(el('span', 'Email: ' + lead.email + (lead.email_status ? ' (' + lead.email_status + ')' : ''), 'badge'));
  }
  if (lead.is_due_callback) {
    links.append(el('span', 'Callback due', 'badge'));
  }

  const pts = document.getElementById('lead-points');
  pts.replaceChildren();
  const list = lead.talking_points || [];
  if (list.length) {
    for (const p of list) pts.append(el('li', p));
  } else {
    pts.append(el('li', 'No website research saved yet — introduce your business and ask who handles facility/service quotes.', 'muted'));
  }

  const telLink = document.getElementById('manual-tel');
  telLink.href = 'tel:' + encodeURIComponent(lead.dial_phone || '');

  document.getElementById('call-notes').value = lead.call_notes || '';
  document.getElementById('dial-btn').disabled = !state.configured || Boolean(state.activeCallSid);
  document.getElementById('hangup-btn').disabled = !state.activeCallSid;

  // Reset disposition buttons for the loaded lead
  state.selectedDisp = null;
  document.querySelectorAll('.disp-btn').forEach(b => b.classList.remove('selected'));
  document.getElementById('callback-row').style.display = 'none';
  document.getElementById('save-disp-btn').disabled = true;
}

function renderQueue() {
  const box = document.getElementById('queue-list');
  box.replaceChildren();
  if (!state.queue.length) {
    box.append(el('div', 'Queue is empty.', 'muted'));
    return;
  }
  state.queue.forEach((lead, idx) => {
    const item = el('div', undefined, 'queue-item' + (idx === state.currentIndex ? ' active' : ''));
    const left = el('div');
    left.append(el('strong', lead.name || 'Unnamed business'));
    left.append(el('span', (lead.dial_phone || '') + (lead.category ? ' · ' + lead.category : ''), 'muted'));
    const right = el('div');
    if (lead.is_due_callback) {
      right.append(el('span', 'Callback', 'badge'));
    } else if (lead.last_call_disposition) {
      right.append(el('span', lead.last_call_disposition.replaceAll('_', ' '), 'badge'));
    } else {
      right.append(el('span', 'New', 'badge'));
    }
    item.append(left, right);
    item.onclick = () => {
      if (state.activeCallSid) return;
      state.currentIndex = idx;
      setStatus('Ready to dial ' + (lead.name || 'prospect') + '.');
      renderActiveLead();
      renderQueue();
    };
    box.append(item);
  });
}

function renderRecentCalls(calls) {
  const tbody = document.getElementById('recent-calls-body');
  tbody.replaceChildren();
  if (!calls || !calls.length) {
    const tr = document.createElement('tr');
    const td = el('td', 'No calls logged yet.', 'muted');
    td.colSpan = 6;
    tr.append(td);
    tbody.append(tr);
    return;
  }
  for (const c of calls) {
    const tr = document.createElement('tr');
    tr.append(el('td', (c.started_at || '').replace('T', ' ')));
    tr.append(el('td', c.business_name || c.place_key));
    tr.append(el('td', c.to_number || ''));
    tr.append(el('td', c.status || ''));
    tr.append(el('td', (c.duration_s || 0) + 's'));
    const summary = [c.disposition ? c.disposition.replaceAll('_', ' ') : '', c.notes || c.error || ''].filter(Boolean).join(' — ');
    tr.append(el('td', summary || '—'));
    tbody.append(tr);
  }
}

async function loadQueue(preservePlaceKey) {
  const inc = document.getElementById('include-called').checked ? '1' : '0';
  const focus = preservePlaceKey || FOCUS_LEAD || '';
  const qs = new URLSearchParams({include_called: inc});
  if (focus) qs.set('lead', focus);
  const resp = await fetch('/api/dialer/queue?' + qs.toString());
  const data = await resp.json();
  if (!resp.ok) throw new Error(data.error || 'Could not load dialer queue.');
  state.queue = data.queue || [];
  if (preservePlaceKey) {
    const idx = state.queue.findIndex(r => r.place_key === preservePlaceKey);
    state.currentIndex = idx >= 0 ? idx : 0;
  } else {
    state.currentIndex = 0;
  }
  renderStats(data);
  renderActiveLead();
  renderQueue();
  renderRecentCalls(data.recent_calls || []);
}

async function startCall() {
  const lead = currentLead();
  if (!lead) return;
  const dialBtn = document.getElementById('dial-btn');
  const hangupBtn = document.getElementById('hangup-btn');
  dialBtn.disabled = true;
  setStatus('Initiating live bridge to ' + lead.name + ' (' + lead.dial_phone + ')…');
  try {
    const resp = await fetch('/api/dialer/call', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        place_key: lead.place_key,
        mode: document.getElementById('bridge-mode').value,
        ignore_hours: document.getElementById('ignore-hours').checked,
      }),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || 'Could not start bridge call.');
    state.activeCallSid = data.call_sid || null;
    state.activeCallId = data.call_id || null;
    hangupBtn.disabled = !state.activeCallSid;
    const modeMsg = data.mode === 'prospect_first'
      ? 'Dialing ' + data.to_number + ' — your phone (' + data.agent_number + ') will ring when they pick up.'
      : 'Ringing your phone (' + data.agent_number + ') first — answer to connect straight to ' + data.to_number + '.';
    setStatus('Call status: ' + data.status + '. ' + modeMsg);
    if (state.activeCallSid) {
      stopPolling();
      state.pollTimer = setInterval(pollActiveCall, 2000);
    }
  } catch (err) {
    setStatus('Call blocked: ' + err.message);
    dialBtn.disabled = !state.configured;
  }
}

async function pollActiveCall() {
  if (!state.activeCallSid) return;
  try {
    const resp = await fetch('/api/dialer/status/' + encodeURIComponent(state.activeCallSid));
    const data = await resp.json();
    if (!resp.ok) return;
    setStatus('Call status: ' + data.status + (data.duration_s ? ' (' + data.duration_s + 's)' : ''));
    if (data.terminal) {
      stopPolling();
      state.activeCallSid = null;
      document.getElementById('hangup-btn').disabled = true;
      document.getElementById('dial-btn').disabled = !state.configured;
    }
  } catch (_) {}
}

async function hangupActiveCall() {
  if (!state.activeCallSid) return;
  const sid = state.activeCallSid;
  document.getElementById('hangup-btn').disabled = true;
  setStatus('Hanging up…');
  try {
    const resp = await fetch('/api/dialer/hangup', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({call_sid: sid}),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || 'Hangup failed.');
    stopPolling();
    state.activeCallSid = null;
    setStatus('Call ended (' + data.status + '). Log the outcome below.');
  } catch (err) {
    setStatus('Hangup note: ' + err.message);
  } finally {
    document.getElementById('dial-btn').disabled = !state.configured;
  }
}

async function saveDisposition() {
  const lead = currentLead();
  if (!lead || !state.selectedDisp) return;
  const btn = document.getElementById('save-disp-btn');
  btn.disabled = true;
  try {
    const resp = await fetch('/api/dialer/disposition', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        place_key: lead.place_key,
        call_id: state.activeCallId,
        disposition: state.selectedDisp,
        notes: document.getElementById('call-notes').value.trim(),
        callback_at: document.getElementById('callback-at').value.trim(),
      }),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || 'Could not save outcome.');
    state.activeCallId = null;
    stopPolling();
    state.activeCallSid = null;
    const autoAdv = document.getElementById('auto-advance').checked;
    await loadQueue(autoAdv ? '' : lead.place_key);
    setStatus('Saved outcome (' + data.disposition.replaceAll('_', ' ') + ').' + (autoAdv ? ' Loaded next prospect.' : ''));
  } catch (err) {
    setStatus('Could not save outcome: ' + err.message);
    btn.disabled = false;
  }
}

async function testRingPhone() {
  const btn = document.getElementById('test-call-btn');
  const msg = document.getElementById('test-call-msg');
  btn.disabled = true;
  msg.textContent = 'Placing test call to your configured phone…';
  try {
    const resp = await fetch('/api/dialer/test-call', {method: 'POST'});
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || 'Test call failed.');
    msg.textContent = data.message || 'Test call started.';
  } catch (err) {
    msg.textContent = err.message;
  } finally {
    btn.disabled = !state.configured;
  }
}

document.getElementById('dial-btn').addEventListener('click', startCall);
document.getElementById('hangup-btn').addEventListener('click', hangupActiveCall);
document.getElementById('save-disp-btn').addEventListener('click', saveDisposition);
document.getElementById('test-call-btn').addEventListener('click', testRingPhone);
document.getElementById('include-called').addEventListener('change', () => loadQueue());
document.getElementById('skip-btn').addEventListener('click', () => {
  if (state.activeCallSid || !state.queue.length) return;
  state.currentIndex = (state.currentIndex + 1) % state.queue.length;
  setStatus('Skipped to next prospect.');
  renderActiveLead();
  renderQueue();
});
document.querySelectorAll('.disp-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    state.selectedDisp = btn.dataset.disp;
    document.querySelectorAll('.disp-btn').forEach(b => b.classList.toggle('selected', b === btn));
    document.getElementById('callback-row').style.display = state.selectedDisp === 'callback' ? 'block' : 'none';
    document.getElementById('save-disp-btn').disabled = false;
  });
});

loadQueue().catch(err => setStatus(err.message));
</script>
</body>
</html>"""
    return Response(page, mimetype="text/html")
