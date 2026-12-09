/* Shared client helpers: API calls, toasts, flash messages. Vanilla JS + Alpine. */
(function () {
  window.clientId = (crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2));
  // Fetch wrapper. Throws {message, errors} with a friendly message on any failure.
  window.api = async function (url, { method = 'GET', body } = {}) {
    let res;
    try {
      res = await fetch(url, {
        method,
        headers: { Accept: 'application/json', 'X-Client-Id': window.clientId, ...(body ? { 'Content-Type': 'application/json' } : {}) },
        body: body ? JSON.stringify(body) : undefined,
        credentials: 'same-origin',
      });
    } catch (e) {
      throw { message: 'Could not reach the server. Check your connection and try again.', errors: {} };
    }
    if (res.status === 401) { window.location = '/login?next=' + encodeURIComponent(location.pathname); throw { message: 'Signed out', errors: {} }; }
    let data = null;
    try { data = await res.json(); } catch (e) { /* non-JSON */ }
    if (!res.ok) throw { message: (data && data.detail) || 'Something went wrong. Please try again.', errors: (data && data.errors) || {}, status: res.status, data };
    return data;
  };

  window.toast = function (message, kind = 'success') {
    if (window.Alpine) Alpine.store('ui').push(message, kind);
  };
  // Show a toast after the next page load (used with location.reload()).
  window.flash = function (message, kind = 'success') {
    sessionStorage.setItem('flash', JSON.stringify({ message, kind }));
  };

  document.addEventListener('alpine:init', () => {
    Alpine.store('ui', {
      toasts: [],
      nextId: 1,
      push(message, kind = 'success') {
        const id = this.nextId++;
        this.toasts.push({ id, message, kind });
        setTimeout(() => { this.toasts = this.toasts.filter(t => t.id !== id); }, 4500);
      },
    });
    const f = sessionStorage.getItem('flash');
    if (f) { sessionStorage.removeItem('flash'); const { message, kind } = JSON.parse(f); setTimeout(() => toast(message, kind), 50); }
  });


  // Generic create/edit modal logic for simple CRUD pages (branches, doctors).
  document.addEventListener('alpine:init', () => {
    Alpine.data('crud', (base, blank, noun) => ({
      open: false, editing: null, form: { ...blank }, errors: {}, formError: '', saving: false,
      add() { this.editing = null; this.form = { ...blank }; this.errors = {}; this.formError = ''; this.open = true; },
      edit(item) { this.editing = item.id; this.form = { ...blank, ...item }; this.errors = {}; this.formError = ''; this.open = true; },
      async save() {
        this.saving = true; this.errors = {}; this.formError = '';
        try {
          await api(this.editing ? `${base}/${this.editing}` : base, { method: this.editing ? 'PUT' : 'POST', body: this.form });
          flash(this.editing ? `${noun} updated` : `${noun} added`);
          location.reload();
        } catch (e) { this.errors = e.errors || {}; this.formError = Object.keys(this.errors).length ? '' : e.message; this.saving = false; }
      },
    }));
  });


  // ---- Live updates over WebSocket -------------------------------------------------
  // Pages listen for the 'clinic-event' DOM event ({event, data}) and refresh themselves.
  // Toasts are shown here for changes made in OTHER tabs/sessions (own changes already toast).
  function describe(msg) {
    const a = (msg.data || {}).appointment;
    if (msg.event === 'appointment.created' && a) return `New appointment: ${a.patient_name} with ${a.doctor_name}, ${a.day_label} ${a.time_label}`;
    if (msg.event === 'appointment.cancelled' && a) return `${a.patient_name}'s appointment on ${a.day_label} ${a.time_label} was cancelled`;
    if (msg.event === 'appointment.updated' && a) {
      const verb = { rescheduled: 'was rescheduled to ' + a.day_label + ' ' + a.time_label, confirmed: 'was confirmed', completed: 'was marked completed', no_show: 'was marked no-show' }[msg.data.action] || 'was updated';
      return `${a.patient_name}'s appointment ${verb}`;
    }
    if (msg.event === 'schedule.changed') return 'A doctor schedule was changed';
    if (msg.event === 'leave.changed') return 'Doctor leave was changed' + (msg.data.affected ? ` (${msg.data.affected} appointment${msg.data.affected === 1 ? '' : 's'} affected)` : '');
    return null;
  }
  function setDot(on) {
    const el = document.getElementById('live-dot');
    if (!el) return;
    document.getElementById('live-dot-i').className = 'h-2 w-2 rounded-full ' + (on ? 'bg-green-500' : 'bg-amber-400');
    document.getElementById('live-dot-t').textContent = on ? 'Live' : 'Reconnecting…';
  }
  let socket, delay = 1000, wasDown = false;
  function connect() {
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    socket = new WebSocket(`${proto}//${location.host}/ws`);
    socket.onopen = () => {
      delay = 1000; setDot(true);
      if (wasDown) window.dispatchEvent(new CustomEvent('clinic-reconnected'));  // catch up on what we missed
      wasDown = false;
    };
    socket.onclose = () => { setDot(false); wasDown = true; setTimeout(connect, delay); delay = Math.min(delay * 2, 15000); };
    socket.onmessage = (ev) => {
      let msg; try { msg = JSON.parse(ev.data); } catch (e) { return; }
      if (msg.event === 'pong') return;
      window.dispatchEvent(new CustomEvent('clinic-event', { detail: msg }));
      const text = describe(msg);
      if (text && (msg.data || {}).origin !== window.clientId) toast(text, 'info');
    };
  }
  document.addEventListener('DOMContentLoaded', () => { connect(); setInterval(() => { if (socket && socket.readyState === 1) socket.send('ping'); }, 25000); });

  document.addEventListener('DOMContentLoaded', () => { if (window.lucide) lucide.createIcons(); });
})();
