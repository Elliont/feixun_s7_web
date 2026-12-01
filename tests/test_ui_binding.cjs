// 执行实际 app.js，通过 DOM 替身验证连续保存、失败保留与重试；不是浏览器布局测试。
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

class Element {
  constructor() { this.listeners = {}; this.attributes = {}; this.textContent = ''; this.hidden = false; this.checked = false; this.disabled = false; }
  addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); }
  setAttribute(name, value) { this.attributes[name] = value; }
  removeAttribute(name) { delete this.attributes[name]; }
  emit(name, event = {}) { (this.listeners[name] || []).forEach(fn => fn(event)); }
}

async function run() {
  const form = new Element(), all = new Element(), status = new Element(), feedback = new Element(), summary = new Element(), retry = new Element();
  const members = ['甲', '乙'].map(name => {
    const box = new Element();
    box.value = name;
    box.closest = () => ({ querySelector: () => ({ textContent: name }) });
    return box;
  });
  summary.textContent = '上次保存的成员';
  form.action = 'http://localhost/device/bind';
  form.querySelector = () => all;
  form.querySelectorAll = () => members;
  status.classList = { toggle() {} };
  const requests = [];
  const document = {
    getElementById(id) { return { 'app-status': status, 'binding-feedback': feedback }[id] || null; },
    querySelector(selector) { return { 'form.dev-pick-body': form, '[data-pick-sum]': summary, '[data-binding-retry]': retry }[selector] || null; },
    querySelectorAll() { return []; }, addEventListener() {},
  };
  class FormData {
    constructor() { this.members = members.filter(b => b.checked && !b.disabled).map(b => b.value); }
  }
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../s7/static/app.js'), 'utf8'), {
    document, window: { addEventListener() {} }, navigator: {}, console, FormData,
    fetch(url, options) { return new Promise((resolve, reject) => requests.push({ options, resolve, reject })); },
  });
  const tick = () => new Promise(resolve => setImmediate(resolve));
  const success = { ok: true, redirected: false, json: async () => ({ ok: true }) };

  members[0].checked = true;
  form.emit('change', { target: members[0] });
  assert.equal(requests.length, 1);
  assert.equal(summary.textContent, '上次保存的成员', '请求完成前不能显示为已保存');
  members[1].checked = true;
  form.emit('change', { target: members[1] });
  assert.equal(requests.length, 1, '连续选择要串行保存');
  requests[0].resolve(success); await tick();
  assert.equal(requests.length, 2);
  assert.equal(requests[1].options.body.members.join(','), '甲,乙');
  requests[1].resolve(success); await tick();
  assert.equal(summary.textContent, '甲、乙');
  assert.equal(feedback.textContent, '已保存');

  members[0].checked = false;
  form.emit('change', { target: members[0] });
  requests[2].reject(new Error('offline')); await tick();
  assert.equal(summary.textContent, '甲、乙', '断网不能用未确认的选择覆盖保存摘要');
  assert.equal(retry.hidden, false);
  assert.equal(members[1].checked, true);
  assert.match(feedback.textContent, /已保留/);
  retry.emit('click');
  requests[3].resolve(success); await tick();
  assert.equal(summary.textContent, '乙');
  assert.equal(retry.hidden, true);

  members[0].checked = true;
  form.emit('change', { target: members[0] });
  requests[4].resolve({ ok: true, redirected: true }); await tick();
  assert.equal(retry.hidden, false, '跳到登录页不能当作保存成功');
  assert.equal(summary.textContent, '乙');
  console.log('PASS: continuous selection is serialized; failure retains selection; retry works; login redirect is rejected');
}
run().catch(error => { console.error(error); process.exitCode = 1; });
