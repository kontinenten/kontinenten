/* Kontinenten contributor submissions and per-user application permissions.
   Load after editor-config.js and editor.js. No secrets in this public file. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const cfg = window.KONTINENTEN_AZURE;
  if (!cfg?.apiBase || !/^https:\/\//.test(cfg.apiBase)) return;
  const esc = text => String(text ?? '').replace(/[&<>"']/g,
    ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const token = () => sessionStorage.getItem('kontinenten_editor_session');
  let permissions = [], isAdmin = false, applicationRows = [], team = [];
  const can = p => permissions.includes(p);
  const notify = (id,message) => {if ($(id)) $(id).textContent = message;};
  async function request(path, method = 'GET', body = undefined, privateCall = true) {
    const headers = {};
    if (privateCall) {
      if (!token()) throw Error('Sign in first');
      headers.Authorization = `Bearer ${token()}`;
    }
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    const response = await fetch(cfg.apiBase + path, { method, headers,
      ...(body === undefined ? {} : {body: JSON.stringify(body)}), cache:'no-store' });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw Error(data.error || `Request failed (${response.status})`);
    return data;
  }

  // CAPTURE the existing form's submit BEFORE the old inline mailto handler runs.
  const form = $('volunteer-form');
  if (form) {
    const hiddenLabel = document.createElement('label');
    hiddenLabel.style.cssText = 'position:absolute;left:-10000px;top:auto;width:1px;height:1px;overflow:hidden';
    hiddenLabel.setAttribute('aria-hidden','true');
    hiddenLabel.innerHTML = 'Website (leave blank)<input name="website" tabindex="-1" autocomplete="off">';
    form.append(hiddenLabel);
    const submit = form.querySelector('button[type="submit"]');
    if (submit) submit.textContent = 'Send application';
    const intro = document.querySelector('.volunteer-intro');
    if (intro) {
      intro.querySelectorAll('p').forEach(p => {
        if (/Prepare my application|ready-to-send email/i.test(p.textContent))
          p.textContent = 'Complete the form below to send your application directly to the Kontinenten editorial team.';
      });
    }
    form.addEventListener('submit', async event => {
      event.preventDefault();
      event.stopImmediatePropagation();
      if (!form.reportValidity()) return;
      const fields = new FormData(form);
      const value = k => String(fields.get(k) || '').trim();
      const notice = $('volunteer-notice');
      if (submit) submit.disabled = true;
      if (notice) notice.textContent = 'Sending your application…';
      try {
        await request('/applications','POST', {
          name:value('name'),email:value('email'),location:value('location'),
          role:value('role'),ideas:value('ideas'),
          consent:fields.get('consent') === 'on',website:value('website')
        }, false);
        form.reset();
        if (notice) notice.textContent = 'Thank you! Your application was received by Kontinenten.';
      } catch (error) {
        if (notice) notice.textContent = 'Unable to send: ' + error.message;
      } finally { if (submit) submit.disabled = false; }
    }, true);
  }

  const workspace = $('editor-workspace');
  if (!workspace) return;
  const section = document.createElement('section');
  section.id = 'applications-area';
  section.hidden = true;
  section.className = 'editor-panel';
  section.innerHTML = `
    <div class="editor-toolbar"><h3 class="editor-subhead">Contributor applications</h3>
      <button class="editor-secondary" type="button" id="app-refresh">Refresh applications</button></div>
    <p class="small-print">Applicant information is confidential. Approval does not automatically create a newsroom account.</p>
    <p class="editor-message" id="app-notice" role="status" aria-live="polite"></p>
    <div class="editor-table-wrap"><table class="editor-table"><thead><tr>
    <th>Applicant</th><th>Preferred area</th><th>Status</th><th>Submitted</th><th>Details</th></tr></thead>
    <tbody id="app-rows"></tbody></table></div>
    <div id="app-details" hidden class="editor-panel"></div>
    <div id="app-team" hidden class="editor-panel">
      <h3>Manage application permissions</h3>
      <p class="small-print">Permissions are individual, regardless of Writer or Editor role. Administrators always have full access.</p>
      <label class="form-field">Team member<select id="app-member"></select></label>
      <div id="app-permissions"></div>
      <p id="app-permission-notice" class="editor-message" role="status"></p>
      <button id="app-save-permissions" class="form-submit" type="button">Save permissions</button>
    </div>`;
  workspace.append(section);
  const actions = workspace.querySelector('.editor-actions');
  const buttons = document.createElement('div');
  buttons.className = 'editor-actions';
  buttons.innerHTML = '<button type="button" id="app-toggle" class="editor-secondary" hidden>Applications</button> <button type="button" id="app-team-toggle" class="editor-secondary" hidden>Application permissions</button>';
  if (actions) actions.append(buttons);
  const labels = {
    view:'View applications',notes:'Add internal notes',approve:'Approve applications',
    reject:'Reject applications',delete:'Delete applications'
  };
  const valid = Object.keys(labels);
  const viewButtons = () => {
    $('app-toggle').hidden = !can('view');
    $('app-team-toggle').hidden = !isAdmin;
    if (!can('view')) section.hidden = true;
    if (!isAdmin) $('app-team').hidden = true;
  };
  const dates = iso => iso ? new Date(iso).toLocaleString() : '—';
  async function refreshPermissions() {
    if (!token()) return;
    const response = await request('/editor/application-permissions');
    permissions = response.permissions || [];
    isAdmin = !!response.is_admin;
    viewButtons();
  }
  async function refreshApplications() {
    if (!can('view')) return;
    const result = await request('/editor/applications');
    applicationRows = result.applications || [];
    $('app-rows').innerHTML = applicationRows.length ? applicationRows.map(a => `
      <tr><td><strong>${esc(a.name)}</strong></td><td>${esc(a.role)}</td>
      <td>${esc(a.status)}</td><td>${esc(dates(a.created_at))}</td>
      <td><button class="editor-row-button" data-open-application="${esc(a.id)}" type="button">Review</button></td></tr>`).join('')
      : '<tr><td colspan="5">No applications yet.</td></tr>';
    notify('app-notice', `${applicationRows.length} application(s)`);
  }
  const showError = e => notify('app-notice', e.message);
  const selected = () => applicationRows.find(a => a.id === $('app-details')?.dataset.currentId);
  function showApplication(id) {
    const a = applicationRows.find(r => r.id === id);
    if (!a) return;
    const detail = $('app-details');
    detail.dataset.currentId = id;
    detail.hidden = false;
    detail.innerHTML = `<h3>${esc(a.name)}</h3>
      <p><strong>Email:</strong> <a href="mailto:${encodeURIComponent(a.email)}">${esc(a.email)}</a></p>
      <p><strong>Location:</strong> ${esc(a.location || 'Not provided')}</p>
      <p><strong>Area:</strong> ${esc(a.role)} · <strong>Status:</strong> ${esc(a.status)}</p>
      <div><strong>Application</strong><p style="white-space:pre-wrap">${esc(a.ideas)}</p></div>
      <h4>Internal notes</h4>
      <div>${(a.notes || []).map(n => `<p><strong>${esc(n.author_name || 'Team member')}</strong> (${esc(dates(n.at))}): ${esc(n.text)}</p>`).join('') || '<p>No notes yet.</p>'}</div>
      <div class="editor-actions" style="margin-top:16px">
        ${can('approve') ? '<button type="button" class="form-submit" data-app-decision="approved">Approve</button>' : ''}
        ${can('reject') ? '<button type="button" class="editor-secondary" data-app-decision="rejected">Reject</button>' : ''}
        ${can('delete') ? '<button type="button" class="editor-secondary" data-app-delete>Delete application</button>' : ''}
      </div>
      ${can('notes') ? '<label class="form-field" style="margin-top:18px">Add internal note<textarea id="app-note-text" maxlength="1500" rows="3"></textarea></label><button class="editor-secondary" type="button" id="app-note-save">Save note</button>' : ''}`;
    detail.scrollIntoView({block:'nearest',behavior:'smooth'});
  }
  async function changeApplication(action, body, method) {
    const a = selected();
    if (!a) return;
    try {
      await request(`/editor/applications/${encodeURIComponent(a.id)}${action}`,method,body);
      await refreshApplications();
      if (method === 'DELETE') $('app-details').hidden = true;
      else showApplication(a.id);
    } catch(e) {showError(e);}
  }
  section.addEventListener('click', event => {
    const item = event.target.closest('[data-open-application]');
    if (item) showApplication(item.dataset.openApplication);
    const decision = event.target.closest('[data-app-decision]');
    if (decision && confirm(`Mark this application as ${decision.dataset.appDecision}?`))
      changeApplication('/decision',{decision:decision.dataset.appDecision},'POST');
    if (event.target.closest('[data-app-delete]') && confirm('Permanently delete this application?'))
      changeApplication('',undefined,'DELETE');
    if (event.target.closest('#app-note-save')) {
      const note = $('app-note-text')?.value.trim();
      if (note) changeApplication('/notes',{text:note},'POST');
    }
  });
  $('app-refresh').addEventListener('click', () => refreshApplications().catch(showError));
  $('app-toggle').addEventListener('click', async () => {
    try {
      await refreshPermissions();
      if (!can('view')) return;
      section.hidden = !section.hidden;
      if (!section.hidden) {await refreshApplications(); section.scrollIntoView({behavior:'smooth'});}
    } catch(e) {showError(e);}
  });
  async function refreshTeam() {
    const result = await request('/editor/application-team');
    team = result.users || [];
    $('app-member').innerHTML = team.map((u,i) =>
      `<option value="${i}">${esc(u.name)} (${esc(u.role)}) — ${esc(u.email)}</option>`).join('');
    showTeamPermissions();
  }
  function showTeamPermissions() {
    const u = team[Number($('app-member').value)];
    if (!u) return;
    $('app-permissions').innerHTML = valid.map(p =>
      `<label style="display:block;padding:9px 0;font:14px Arial,sans-serif"><input type="checkbox" data-permission="${p}" ${u.permissions.includes(p) ? 'checked' : ''} ${u.role === 'admin' ? 'disabled' : ''}> ${labels[p]}</label>`).join('');
    $('app-save-permissions').disabled = u.role === 'admin';
    notify('app-permission-notice',u.role === 'admin' ? 'Administrators always have all permissions.' : '');
  }
  $('app-member').addEventListener('change',showTeamPermissions);
  $('app-team-toggle').addEventListener('click',async () => {
    try {
      await refreshPermissions();
      if (!isAdmin) return;
      section.hidden = false;
      $('app-team').hidden = !$('app-team').hidden;
      if (!$('app-team').hidden) await refreshTeam();
    } catch(e) {showError(e);}
  });
  $('app-save-permissions').addEventListener('click',async () => {
    const u = team[Number($('app-member').value)];
    if (!u || u.role === 'admin') return;
    const enabled = Array.from($('app-permissions').querySelectorAll('input:checked')).map(x => x.dataset.permission);
    if (enabled.some(x => x !== 'view') && !enabled.includes('view')) {
      notify('app-permission-notice','View applications is required for other permissions.'); return;
    }
    try {
      await request(`/editor/application-team/${encodeURIComponent(u.id)}/permissions`,'PUT',{permissions:enabled});
      notify('app-permission-notice',`Permissions saved for ${u.name}.`);
      u.permissions = enabled;
    } catch(e) {notify('app-permission-notice',e.message);}
  });

  // The existing editor.js controls login. React to its workspace becoming visible.
  const observer = new MutationObserver(async () => {
    if (workspace.hidden || !token()) {
      permissions = []; isAdmin = false; viewButtons(); return;
    }
    try { await refreshPermissions(); }
    catch(e) { console.warn('Applications permissions unavailable:',e.message); }
  });
  observer.observe(workspace,{attributes:true,attributeFilter:['hidden']});
  if (!workspace.hidden && token()) refreshPermissions().catch(showError);
})();
