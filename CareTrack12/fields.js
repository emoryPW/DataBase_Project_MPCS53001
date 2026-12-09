function renderClinicalFields(q) {
  const box = $('q-inputs');
  clear(box);
  const values = state.inputs[q.qid] ||= {};
  for (const field of q.inputs) {
    const id = 'clinic-' + field.name;
    const input = h('input', {id, type: field.kind, 'aria-label': field.label});
    if (field.kind === 'number') {
      input.min = '1';
      input.step = '1';
    }
    input.value = values[field.name] ?? field.default;
    values[field.name] = input.value;
    input.addEventListener('input', () => {
      values[field.name] = input.value;
      delete state.results[q.qid];
      clear($('result'));
    });
    box.append(h('div', {class: 'field'}, h('label', {for: id}, field.label), input));
  }
  $('q-form').append(runButton);
}
