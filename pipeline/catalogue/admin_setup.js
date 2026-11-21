/** Local review setup. All writes require an explicit operator action. */
export function createSetup({api, el, text, announce, load}) {
  let presets, report, preview, inputs = [];
  const setMessage = (id, message, failed = false) => {
    const node = el(id);
    if (node) { node.textContent = message; node.className = failed ? 'fail' : 'pass'; }
  };
  function reviewer() {
    const value = el('reviewer').value.trim();
    if (!value) {
      el('reviewer').setAttribute('aria-invalid', 'true');
      el('reviewer').focus();
      throw new Error('Enter your reviewer name at the top of the page.');
    }
    el('reviewer').removeAttribute('aria-invalid');
    return value;
  }
  function changes() {
    return inputs.flatMap(({field, input}) => {
      let value;
      if (field.kind === 'text') value = input.value.trim();
      else {
        if (!input.value.trim() || !Number.isFinite(input.valueAsNumber)) throw new Error('Enter a number for ' + field.label);
        value = Number((input.valueAsNumber * field.scale).toPrecision(12));
      }
      return value === field.value ? [] : [{path:field.path, value}];
    });
  }
  function dirty() { try { return changes().length > 0; } catch { return true; } }
  function approvalState() {
    const button = el('feasibility-approve');
    if (!button || !report) return;
    const contextMissing=report.family_context?.status==='missing';
    const blocked = contextMissing||report.cells.some(c => c.blockers.includes('Start access awaits review'));
    const mismatch = presets.content_hash !== report.registry_hash;
    button.disabled = mismatch || blocked || dirty() || report.review_status === 'approved';
    button.textContent = report.review_status === 'approved' ? 'Feasibility approval saved' : 'Approve this exact feasibility report';
    el('feasibility-help').textContent = mismatch ? 'Saved presets changed in another session. Reload this page to inspect them before approval.' : report.review_status === 'approved' && !dirty() ? (presets.registry.characters.family_1h?.countryside?'Next: run ./infra/parco.ps1 family-pilot for the four reviewed starts. Expand only after pilot quality is accepted.':'Next: run ./infra/parco.ps1 build to generate candidates for route review. No routes have been published.') : dirty() ? 'Preview and save your preset edits before approving feasibility.' : contextMissing ? 'Prepare the current countryside context and refresh this report before approval.' : blocked ?
      'Finish the pending start reviews before approving feasibility.' :
      'This approves the search settings and data report. Individual routes still need evidence and approval.';
  }
  function renderStarts(data) {
    const saved = data.starts.filter(s => s.review_status === 'approved');
    const panel = el('start-review-status'); panel.replaceChildren();
    panel.append(text('p', `${saved.length}/${data.starts.length} start reviews saved. These are start approvals, separate from route approvals.`, saved.length === data.starts.length ? 'pass' : 'unknown'));
    const details = document.createElement('details'); details.append(text('summary', 'View saved accesses, reviewers and notes'));
    const table = document.createElement('table'), header = document.createElement('tr');
    ['Start', 'Saved access', 'Review', 'Reviewer / date', 'Saved note'].forEach(v => header.append(text('th', v))); table.append(header);
    for (const start of data.starts) {
      const row = document.createElement('tr');
      [start.name, start.access_name || '', start.review_status,
       start.access_reviewer ? start.access_reviewer + ' / ' + start.access_reviewed_at : 'Earlier network review', start.review_note || ''].forEach(v => row.append(text('td', v)));
      table.append(row);
    }
    details.append(table); panel.append(details);
  }
  function renderCoverage(data) {
    const chars = [...new Set(data.cells.map(c => c.character_id))];
    for (const [id, options] of [['start', data.starts.map(s => [s.id, s.name])], ['character', chars.map(c => [c,c])]]) {
      const selected = el(id).value;
      el(id).replaceChildren(text('option', id === 'start' ? 'All starts' : 'All characters')); el(id).firstChild.value = '';
      for (const [value,label] of options) { const option = text('option',label); option.value = value; el(id).append(option); }
      el(id).value = selected;
    }
    const panel = el('coverage'); panel.replaceChildren();
    panel.append(text('p', 'Coverage counts approved routes for each start and character. A target of 3 is a goal, not a count of start reviews. Empty cells are expected before candidate generation.'));
    const table = document.createElement('table'), header = document.createElement('tr'); header.append(text('th','Start')); chars.forEach(c => header.append(text('th',c))); table.append(header);
    for (const start of data.starts) {
      const row = document.createElement('tr'); row.append(text('th', start.name));
      for (const character of chars) {
        const cell = data.cells.find(c => c.start_id === start.id && c.character_id === character);
        const node = document.createElement('td');
        node.append(text('strong', cell.candidates === 0 ? 'No routes generated yet' : cell.approved + ' routes approved'),
          text('p', `${cell.approved} approved / ${cell.target} target; ${cell.candidates} candidates`));
        node.onclick = () => {el('start').value = start.id; el('character').value = character; load();}; row.append(node);
      }
      table.append(row);
    }
    panel.append(table);
    if(data.family_search){const search=data.family_search;const details=document.createElement('details');details.append(text('summary','Family search results for this preset'));if(search.status==='not_run')details.append(text('p','No family search has run for this preset. Existing route versions may use earlier rules. Review the current feasibility report before running the pilot.'));else for(const [start,body] of Object.entries(search.starts))details.append(text('h4',start),text('p',body.explanation),text('pre',JSON.stringify(body,null,2)));panel.append(details)}
  }
  function renderPresets() {
    const panel = el('presets'); panel.replaceChildren(); inputs = []; preview = null;
    panel.append(text('p', 'Saved preset: ' + presets.registry.preset_version + ' / ' + presets.content_hash.slice(0,12)));
    if (presets.last_saved) panel.append(text('p', 'Saved by ' + presets.last_saved.reviewer + ' at ' + presets.last_saved.reviewed_at + '. ' + presets.last_saved.note, 'pass'));
    panel.append(text('p', 'Edit the parameters, preview the exact changes, then save. Feasibility is recalculated from the saved parameters and network data. Saving settings never approves or generates routes.'));
    const groups = new Map();
    for (const field of presets.fields) {
      if (!groups.has(field.group)) {
        const group = document.createElement('details'); group.open = field.group !== 'Time models' && field.group !== 'Search settings';
        group.append(text('summary', field.group)); panel.append(group); groups.set(field.group, group);
      }
      const label = document.createElement('label'); label.className = 'preset-field';
      label.append(text('span', field.label + (field.unit ? ' (' + field.unit + ')' : '')));
      const input = document.createElement('input'); input.type = field.kind === 'text' ? 'text' : 'number';
      input.value = field.kind === 'text' ? field.value : Number((field.value / field.scale).toPrecision(12));
      if (field.kind !== 'text') {
        input.step = field.integer ? '1' : 'any'; input.min = field.minimum / field.scale;
        if (field.maximum !== null) input.max = field.maximum / field.scale;
      }
      input.dataset.path = JSON.stringify(field.path); label.append(input); groups.get(field.group).append(label); inputs.push({field,input});
      input.oninput = () => { preview = null; el('preset-save').disabled = true; el('preset-preview').replaceChildren(); setMessage('preset-notice','Unsaved changes. Preview before saving.'); approvalState(); };
    }
    const fixed = document.createElement('details'); fixed.append(text('summary', 'Required evidence and fixed rules'));
    fixed.append(text('p', 'Access legality, park rules, exposure checks, continuity, evidence, calibration and publication gates remain enforced. Their status comes from data and documented evidence; it cannot be changed by editing the feasibility label.'));
    const rules = {strict_overlap_limit:presets.registry.defaults.maximum_shared_length_fraction,common:presets.registry.common_rules, characters:Object.fromEntries(Object.entries(presets.registry.characters).map(([key,char]) => [key,char.rules.filter(r => typeof r.value !== 'number')]))};
    fixed.append(text('pre', JSON.stringify(rules,null,2))); panel.append(fixed);
    const noteLabel = document.createElement('label'); noteLabel.textContent = 'Why are you changing these parameters?';
    const note = document.createElement('textarea'); note.id = 'preset-note'; noteLabel.append(note); panel.append(noteLabel);
    const inspect = text('button','Preview preset changes'); inspect.id = 'preset-preview-button';
    const save = text('button','Save these preset changes'); save.id = 'preset-save'; save.disabled = true;
    const message = text('p',''); message.id = 'preset-notice'; message.setAttribute('role','status');
    const difference = document.createElement('div'); difference.id = 'preset-preview';
    panel.append(inspect,save,message,difference);
    inspect.onclick = async () => {
      try {
        preview = await api('/api/presets/preview',{content_hash:presets.content_hash,changes:changes()});
        difference.replaceChildren(text('p','Affected characters: ' + (preview.affected_characters.join(', ') || 'none (search settings only)') + '. Feasibility and calibration need review; affected routes require reassessment.'));
        for (const change of preview.changes) {
          const field = presets.fields.find(f => JSON.stringify(f.path) === JSON.stringify(change.path));
          const show = value => typeof value === 'number' ? Number((value / field.scale).toPrecision(12)) + (field.unit ? ' ' + field.unit : '') : value;
          difference.append(text('p', `${field.group}: ${field.label}: ${show(change.before)} → ${show(change.after)}`));
        }
        save.disabled = false; setMessage('preset-notice','Preview ready. Enter a reviewer and change note, then save.');
      } catch (error) { preview = null; save.disabled = true; setMessage('preset-notice',error.message,true); }
    };
    save.onclick = async () => {
      try {
        const who = reviewer(); if (!note.value.trim()) throw new Error('Add a note explaining this preset change.');
        if (!preview) throw new Error('Preview these changes before saving.');
        save.disabled = true;
        await api('/api/presets',{content_hash:presets.content_hash,preview_hash:preview.content_hash,changes:changes(),reviewer:who,note:note.value.trim(),reviewed_at:new Date().toISOString()});
        await refresh(); setMessage('preset-notice','Preset changes saved. Inspect and approve the refreshed feasibility report.'); announce('Preset changes saved. No routes generated or published.');
      } catch (error) { save.disabled = !preview; setMessage('preset-notice',error.message,true); }
    };
  }
  async function feasibility() {
    const panel = el('feasibility');
    try {
      report = await api('/api/feasibility'); panel.replaceChildren();
      panel.append(text('p','Search readiness is derived from the saved preset and network. “Possible” means the search can try; it does not promise that matching routes exist.'));
      if(report.family_context){const c=report.family_context;panel.append(text('p',c.status==='ready'?`Countryside context ready: ${c.green_km_lower.toFixed(1)} km of measured green-space network; ${c.unknown_context_km.toFixed(1)} km with unknown land context. Green/street coverage is separate from paving.`:'Countryside context is not ready: '+c.reason));const rules=report.cells.find(row=>row.character_id==='family_1h')?.rules||[];const value=field=>rules.find(r=>r.field===field)?.value;panel.append(text('p',`Family rules: at least ${100*value('nature_share_lower')}% green space; street walking at most both ${100*value('street_share_upper')}% and ${value('street_length_upper_m')} m total; loops first, then only highlighted out-and-backs.`))}
      const state = text('p',''); state.id = 'feasibility-notice'; state.setAttribute('role','status'); panel.append(state);
      const table = document.createElement('table'), header = document.createElement('tr'); ['Start','Character','Estimated time','Candidate search','Evidence / blockers'].forEach(v => header.append(text('th',v))); table.append(header);
      for (const cell of report.cells) {
        const row = document.createElement('tr');
        [cell.start_id, cell.character_id, cell.duration_minutes.join('–')+' min', cell.status === 'blocked' ? 'Blocked' : 'Search possible', [...cell.blockers,...(cell.warnings || [])].join('; ') || 'Individual candidates will be checked.'].forEach(v => row.append(text('td',v))); table.append(row);
      }
      const button = text('button','Approve this exact feasibility report'); button.id = 'feasibility-approve';
      const help = text('p',''); help.id = 'feasibility-help';
      panel.append(button,help,table);
      const details = document.createElement('details'); details.append(text('summary','Network totals, targets, rules and report hash'),text('pre',JSON.stringify(report,null,2))); panel.append(details);
      if (report.review_status === 'approved') setMessage('feasibility-notice','Approval saved by ' + report.approval.reviewer + ' at ' + report.approval.reviewed_at + '.');
      else setMessage('feasibility-notice','This report has not been approved yet.');
      approvalState();
      button.onclick = async () => {
        try {
          if (dirty()) throw new Error('Save or discard your preset edits before approving feasibility.');
          const who = reviewer(); button.disabled = true;
          const saved = await api('/api/feasibility-decisions',{content_hash:report.content_hash,decision:'approved',reviewer:who,reviewed_at:new Date().toISOString()});
          report.review_status = 'approved'; report.approval = saved; approvalState();
          setMessage('feasibility-notice','Feasibility approval saved by ' + saved.reviewer + '. No routes generated or published.');
          announce('Feasibility approval saved. You can now run candidate generation.');
        } catch (error) { approvalState(); setMessage('feasibility-notice',error.message,true); }
      };
    } catch (error) { panel.replaceChildren(text('p',error.message,'fail')); }
  }
  async function refresh() {
    try {
      const [coverage, current] = await Promise.all([api('/api/coverage'),api('/api/presets')]);
      presets = current; renderStarts(coverage); renderCoverage(coverage); renderPresets(); await feasibility();
    } catch (error) { announce(error.message); }
  }
  el('feasibility-load').onclick = feasibility;
  return {refresh};
}
