(() => {
  'use strict';
  const byId = (id) => document.getElementById(id);
  const panel = byId('assistant-panel');
  const toggle = byId('assistant-toggle');
  if (!panel || !toggle) return;
  const form = byId('assistant-form');
  const input = byId('assistant-question');
  const log = byId('assistant-messages');
  const body = panel.querySelector('.assistant-body');
  const status = byId('assistant-status');
  const more = byId('assistant-more');
  const back = byId('assistant-back');
  const welcome = log.firstElementChild.cloneNode(true);
  const small = matchMedia('(max-width: 575px)');
  let trail = [];
  let busy = false;
  let started = false;
  let latest = null;
  // Solo en memoria: evita pedir dos veces los mismos datos en esta página.
  const remembered = {};

  const el = (tag, text, className) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const button = (label, action, className) => {
    const node = el('button', label, className);
    node.type = 'button';
    if (action) node.dataset.action = action;
    return node;
  };
  const safeURL = (value) => {
    try {
      const url = new URL(value, location.origin);
      return url.origin === location.origin ? url.href : null;
    } catch {
      return null;
    }
  };
  function link(label, url) {
    const node = el('a', label);
    const target = safeURL(url);
    if (target) node.href = target;
    return node;
  }

  // --- Ventana ---------------------------------------------------------------
  function open() {
    panel.hidden = false;
    toggle.setAttribute('aria-expanded', 'true');
    document.documentElement.classList.add('assistant-open');
    fit();
    if (small.matches) panel.querySelector('.assistant-body').focus({ preventScroll: true });
    else input.focus({ preventScroll: true });
    if (!started) {
      started = true;
      send({ action: 'inicio' }, { first: true });
    }
  }
  function hide() {
    panel.hidden = true;
    toggle.setAttribute('aria-expanded', 'false');
    document.documentElement.classList.remove('assistant-open');
    toggle.classList.remove('is-away');
    toggle.focus({ preventScroll: true });
  }
  function clear() {
    log.replaceChildren(welcome.cloneNode(true));
    trail = [];
    latest = null;
    back.hidden = true;
    more.hidden = true;
    status.textContent = '';
  }
  // En el teléfono la ventana ocupa solo lo que deja libre el teclado.
  function fit() {
    const view = window.visualViewport;
    if (!view || panel.hidden) return;
    const covered = Math.max(0, innerHeight - view.height - view.offsetTop);
    const typing = covered > 120;
    panel.classList.toggle('is-typing', typing);
    panel.style.setProperty('--assistant-bottom', typing ? `${covered + 4}px` : '');
    panel.style.setProperty('--assistant-height', typing ? `${view.height - 8}px` : '');
  }
  if (window.visualViewport) {
    visualViewport.addEventListener('resize', fit);
    visualViewport.addEventListener('scroll', fit);
  }
  toggle.addEventListener('click', () => (panel.hidden ? open() : hide()));
  byId('assistant-minimize').addEventListener('click', hide);
  byId('assistant-close').addEventListener('click', () => {
    hide();
    clear();
    started = false;
  });
  byId('assistant-restart').addEventListener('click', () => {
    if (busy) return;
    clear();
    send({ action: 'reiniciar' }, { first: true });
  });
  panel.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      hide();
      event.preventDefault();
    }
  });

  // --- Lectura ---------------------------------------------------------------
  const atEnd = () => body.scrollHeight - body.scrollTop - body.clientHeight < 60;
  const reveal = (node) => { body.scrollTop = node.offsetTop - body.offsetTop - 10; };
  more.addEventListener('click', () => {
    more.hidden = true;
    if (latest) reveal(latest);
  });
  body.addEventListener('scroll', () => { if (atEnd()) more.hidden = true; }, { passive: true });

  function compare(data) {
    const wrapper = el('div', undefined, 'assistant-compare');
    const table = el('table');
    const header = el('tr');
    header.append(el('th', 'Aspecto'), ...data.products.map((product) => el('th', product.name)));
    const head = el('thead');
    head.append(header);
    const rows = el('tbody');
    for (const row of data.comparison) {
      const tr = el('tr');
      tr.append(el('th', row.label));
      row.values.forEach((value, index) => {
        const cell = el('td', value);
        cell.dataset.product = data.products[index].name;
        tr.append(cell);
      });
      rows.append(tr);
    }
    table.append(head, rows);
    wrapper.append(table);
    return wrapper;
  }
  function render(data) {
    const node = el('div', undefined, 'assistant-message');
    if (data.product_name) node.append(el('span', data.product_name, 'assistant-kicker'));
    if (data.title) node.append(el('h3', data.title));
    for (const line of (data.text || '').split('\n')) if (line.trim()) node.append(el('p', line));
    if (data.notice) node.append(el('p', data.notice, 'assistant-notice'));
    if (data.steps?.length) {
      const list = el('ol');
      for (const step of data.steps) list.append(el('li', step));
      node.append(list);
    }
    if (data.checks?.length) {
      const list = el('ul');
      for (const check of data.checks) list.append(el('li', check));
      node.append(list);
    }
    for (const detail of data.details || []) {
      const line = el('p', undefined, 'assistant-detail');
      line.append(el('strong', detail.label.replace(/[.:]$/, '') + ': '), detail.text);
      node.append(line);
    }
    if (data.comparison?.length) node.append(compare(data));
    for (const service of data.services || []) {
      const item = el('p', undefined, 'assistant-detail');
      item.append(el('strong', service.name + ': '), service.description + ' ', link('Ver servicio', service.url));
      node.append(item);
    }
    const links = [...(data.links || []), ...(data.sources || [])];
    if (links.length) {
      const list = el('div', undefined, 'assistant-links');
      for (const item of links) list.append(link(item.label, item.url));
      node.append(list);
    }
    if (data.form) node.append(requestForm(data.form));
    if (data.options?.length) {
      const list = el('div', undefined, 'assistant-options');
      data.options.forEach((option) => list.append(button(option.label, option.action)));
      node.append(list);
    }
    return node;
  }
  function show(data, options) {
    const reading = options.wasReading && !atEnd();
    const node = render(data);
    if (options.first) log.replaceChildren(node);
    else log.append(node);
    while (log.children.length > 40) log.firstElementChild.remove();
    latest = options.asked && !options.first ? options.asked : node;
    if (reading) more.hidden = false;
    else reveal(latest);
    if (data.here) {
      if (trail[trail.length - 1] !== data.here) trail.push(data.here);
      trail = trail.slice(-30);
    }
    back.hidden = trail.length < 2;
  }

  // --- Consultas -------------------------------------------------------------
  async function post(url, values) {
    const data = new FormData();
    for (const [key, value] of Object.entries(values)) data.set(key, value);
    data.set('_csrf_token', window.AFCYBER.csrf);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 20000);
    try {
      const response = await fetch(url, { method: 'POST', body: data, credentials: 'same-origin', signal: controller.signal });
      if (!response.headers.get('content-type')?.includes('application/json')) throw new Error('La sesión cambió. Recarga la página e inténtalo de nuevo.');
      return { ok: response.ok, status: response.status, data: await response.json() };
    } catch (error) {
      if (error.name === 'AbortError') throw new Error('La respuesta tardó demasiado. Inténtalo de nuevo.');
      if (error instanceof TypeError) throw new Error('No hay conexión. Inténtalo de nuevo.');
      throw error;
    } finally {
      clearTimeout(timer);
    }
  }
  async function send(values, options = {}) {
    if (busy) return;
    busy = true;
    const submit = form.querySelector('button');
    submit.disabled = true;
    panel.setAttribute('aria-busy', 'true');
    status.textContent = options.first ? '' : 'Buscando…';
    if (options.label) {
      options.asked = el('div', options.label, 'assistant-message user');
      log.append(options.asked);
      reveal(options.asked);
    }
    const start = body.scrollTop;
    try {
      const result = await post('/asistente/responder', { ...values, page: location.pathname });
      if (!result.ok) throw new Error(result.data.error || 'No se pudo responder.');
      options.wasReading = Math.abs(body.scrollTop - start) > 40;
      show(result.data, options);
      status.textContent = '';
    } catch (error) {
      status.textContent = error.message;
      if (values.message && !input.value) input.value = values.message;
      if (options.first) started = false;
    } finally {
      busy = false;
      submit.disabled = false;
      panel.removeAttribute('aria-busy');
    }
  }
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const message = input.value.trim();
    if (!message || busy) return;
    input.value = '';
    send({ message }, { label: message });
  });
  back.addEventListener('click', () => {
    if (busy || trail.length < 2) return;
    trail.pop();
    send({ action: trail[trail.length - 1] }, { label: 'Volver' });
  });
  panel.addEventListener('click', (event) => {
    const option = event.target.closest('button[data-action]');
    if (option) send({ action: option.dataset.action }, { label: option.textContent });
    const anchor = event.target.closest('a[href]');
    // Si la fuente está en esta misma página, la ventana se aparta para poder leerla.
    if (anchor && anchor.hash && new URL(anchor.href).pathname === location.pathname) hide();
  });

  // --- Solicitudes -----------------------------------------------------------
  const KINDS = { cotizacion: 'Cotización', licencia: 'Licencia', soporte: 'Soporte', asesor: 'Hablar con un asesor' };
  const FIELDS = [
    ['name', 'Nombre', { autocomplete: 'name', maxLength: 160 }],
    ['phone', 'Teléfono o WhatsApp', { type: 'tel', autocomplete: 'tel', maxLength: 60 }],
    ['email', 'Correo', { type: 'email', autocomplete: 'email', maxLength: 160 }],
    ['company', 'Empresa (opcional)', { autocomplete: 'organization', maxLength: 160 }],
    ['budget', 'Presupuesto (opcional)', { maxLength: 120 }],
  ];
  let formNumber = 0;
  function requestForm(config) {
    const prefix = `solicitud-${++formNumber}-`;
    const box = el('form', undefined, 'assistant-request');
    box.noValidate = true;
    const errors = {};
    const add = (name, label, control, parent = box) => {
      control.id = prefix + name;
      control.name = name;
      const caption = el('label', label);
      caption.htmlFor = control.id;
      const error = el('span', '', 'assistant-error');
      error.id = control.id + '-error';
      control.setAttribute('aria-describedby', error.id);
      errors[name] = error;
      parent.append(caption, control, error);
      return control;
    };
    const select = (values, chosen) => {
      const node = el('select');
      for (const [value, label] of values) {
        const option = el('option', label);
        option.value = value;
        option.selected = value === chosen;
        node.append(option);
      }
      return node;
    };
    const kind = add('kind', 'Qué necesitas', select(Object.entries(KINDS), config.kind));
    add('product', 'Programa', select([['', 'Todavía no lo sé'], ...config.products.map((product) => [product.id, product.name])], config.product));
    add('platform', 'Equipo', select([['', 'Sin indicar'], ['windows', 'Computadora con Windows'], ['android', 'Teléfono o tableta Android']], config.platform));
    const need = el('textarea');
    need.rows = 3;
    need.maxLength = 3000;
    need.value = remembered.need || '';
    add('need', 'Cuéntanos qué necesitas', need);
    if (config.summary) {
      const summary = el('input');
      summary.maxLength = 400;
      summary.value = config.summary;
      add('summary', 'Resumen de la conversación (puedes cambiarlo)', summary);
    }
    for (const [name, label, options] of FIELDS) {
      const control = Object.assign(el('input'), options);
      control.value = remembered[name] || '';
      add(name, label, control);
    }
    const trap = el('div', undefined, 'quote-trap');
    trap.setAttribute('aria-hidden', 'true');
    const website = el('input');
    website.name = 'website';
    website.tabIndex = -1;
    website.autocomplete = 'off';
    trap.append(website);
    const note = el('p', '', 'assistant-error');
    note.setAttribute('role', 'alert');
    const actions = el('div', undefined, 'assistant-options');
    const next = button('Revisar resumen', null, 'is-primary');
    next.type = 'submit';
    const cancel = button('Cancelar');
    const whatsapp = button('Prefiero WhatsApp');
    actions.append(next, whatsapp, cancel);
    box.append(trap, note, actions);

    const review = el('div', undefined, 'assistant-review');
    review.hidden = true;
    review.tabIndex = -1;
    const shell = el('div');
    shell.append(box, review);

    const values = () => Object.fromEntries([...new FormData(box)].map(([key, value]) => [key, String(value)]));
    const remember = () => Object.assign(remembered, values());
    const mark = (found) => {
      for (const [name, node] of Object.entries(errors)) {
        node.textContent = found[name] || '';
        box.elements[name].toggleAttribute('aria-invalid', Boolean(found[name]));
      }
      const first = Object.keys(errors).find((name) => found[name]);
      if (first) box.elements[first].focus();
    };
    const finish = (text) => {
      const done = el('p', text);
      shell.replaceChildren(done);
      reveal(shell);
    };
    box.addEventListener('input', (event) => {
      const error = errors[event.target.name];
      if (error) error.textContent = '';
      event.target.removeAttribute('aria-invalid');
    });
    const drop = () => {
      delete remembered.need;
      finish('Solicitud cancelada. No se guardó ni se envió nada.');
    };
    cancel.addEventListener('click', drop);
    whatsapp.addEventListener('click', () => {
      remember();
      const current = values();
      const product = config.products.find((item) => item.id === current.product);
      const area = el('textarea');
      area.rows = 5;
      area.maxLength = 1000;
      area.value = [`Hola AFCyber Solutions. ${KINDS[current.kind]}${product ? ` sobre ${product.name}` : ''}.`, current.need, current.summary].filter(Boolean).join('\n');
      area.id = prefix + 'wa';
      const caption = el('label', 'Revisa el mensaje antes de abrir WhatsApp');
      caption.htmlFor = area.id;
      const go = el('a', 'Abrir WhatsApp', 'assistant-primary-link');
      go.target = '_blank';
      go.rel = 'noopener';
      const update = () => { go.href = `https://wa.me/${window.AFCYBER.whatsapp}?text=${encodeURIComponent(area.value)}`; };
      area.addEventListener('input', update);
      update();
      const edit = button('Volver al formulario');
      edit.addEventListener('click', () => { review.hidden = true; box.hidden = false; });
      const row = el('div', undefined, 'assistant-options');
      row.append(go, edit);
      review.replaceChildren(caption, area, el('p', 'El mensaje sale solo cuando tú lo envías en WhatsApp. Aquí no se guarda ninguna solicitud.'), row);
      box.hidden = true;
      review.hidden = false;
      review.focus({ preventScroll: true });
      reveal(shell);
    });
    let working = false;
    box.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (working) return;
      working = true;
      next.disabled = true;
      note.textContent = '';
      remember();
      try {
        const result = await post('/asistente/solicitud', { ...values(), nonce: config.nonce, step: 'revisar' });
        if (!result.ok) {
          mark(result.data.errors || {});
          note.textContent = result.data.error;
        } else if (result.data.saved) {
          finish(`Solicitud registrada: ${result.data.reference}.`);
        } else {
          mark({});
          confirm(result.data.review);
        }
      } catch (error) {
        note.textContent = error.message;
      } finally {
        working = false;
        next.disabled = false;
      }
    });
    function confirm(rows) {
      const list = el('dl');
      for (const row of rows) list.append(el('dt', row.label), el('dd', row.value));
      const consents = [['accepted_privacy', 'He leído y acepto la ']];
      if (kind.value === 'soporte') consents.push(['accepted_contact', 'Autorizo que soporte me contacte por estos datos.'], ['confirmed_accuracy', 'Confirmo que los datos son correctos.']);
      const checks = consents.map(([name, text]) => {
        const label = el('label', undefined, 'assistant-consent');
        const check = el('input');
        check.type = 'checkbox';
        check.name = name;
        const caption = el('span', text);
        if (name === 'accepted_privacy') {
          const policy = link('Política de Privacidad', panel.dataset.privacy);
          policy.target = '_blank';
          caption.append(policy, '.');
        }
        label.append(check, caption);
        return label;
      });
      const problem = el('p', '', 'assistant-error');
      problem.setAttribute('role', 'alert');
      const ok = button('Confirmar solicitud', null, 'is-primary');
      const edit = button('Editar');
      const quit = button('Cancelar');
      edit.addEventListener('click', () => { review.hidden = true; box.hidden = false; box.elements.need.focus(); });
      quit.addEventListener('click', drop);
      ok.addEventListener('click', async () => {
        if (working) return;
        working = true;
        ok.disabled = edit.disabled = quit.disabled = true;
        problem.textContent = '';
        ok.textContent = 'Guardando…';
        const agreed = Object.fromEntries(checks.map((label) => label.firstElementChild).filter((check) => check.checked).map((check) => [check.name, 'on']));
        try {
          const result = await post('/asistente/solicitud', { ...values(), ...agreed, nonce: config.nonce, step: 'confirmar' });
          if (!result.ok) throw new Error(result.data.error || 'No se pudo guardar.');
          delete remembered.need;
          const done = el('div', undefined, 'assistant-done');
          done.append(el('strong', result.data.status), el('p', `Referencia: ${result.data.reference}`), el('p', result.data.text));
          if (result.data.mail) done.append(el('p', result.data.mail));
          shell.replaceChildren(done);
          reveal(shell);
        } catch (error) {
          problem.textContent = `${error.message}`;
          ok.disabled = edit.disabled = quit.disabled = false;
          ok.textContent = 'Confirmar solicitud';
        } finally {
          working = false;
        }
      });
      const row = el('div', undefined, 'assistant-options');
      row.append(ok, edit, quit);
      review.replaceChildren(el('strong', 'Revisa tu solicitud'), list, ...checks, problem, row);
      box.hidden = true;
      review.hidden = false;
      review.focus({ preventScroll: true });
      reveal(shell);
    }
    return shell;
  }
})();
