#!/usr/bin/env python3
"""Offline Chromium form regression on an extracted BT10 www tree.

python3 tools/test-bt10-page-matrix.py "$ROOTFS/www" --baseline "$R37/www" --out report

Requires Python Playwright and Chromium. No server, credentials or device needed.
A nonzero exit means an assertion failed or the native form contract changed.
A source-only change is listed for the separate JavaScript and device tests.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import shutil

from playwright.sync_api import sync_playwright


# Only this harness runs. DOMParser produces a document with no browsing
# context. Never insert the markup into the Playwright page or call submit().
PROBE = r"""
source => {
  const doc = new DOMParser().parseFromString(source, "text/html");
  const counts = {assertions:0, mutations:0, resets:0, manual:0, payloadChanges:0,
                  optionTrials:0, formDataChecks:0, dirtyResets:0, auxiliaryTrials:0};
  let where = "document";
  function check(ok, what) {
    counts.assertions++;
    if (!ok) throw new Error(where + ": " + what);
  }
  check(doc.defaultView === null && location.href === "about:blank", "live document");
  const same = (a,b) => JSON.stringify(a) === JSON.stringify(b);
  const safe = s => !s || /^[a-zA-Z0-9_./[\]-]{1,100}$/.test(s) ? s : "[omitted]";
  const enumValue = value => /^[a-zA-Z0-9_.,+()/ :\-]{0,32}$/.test(value) ? value : "[omitted]";
  const ident = el => ({id:safe(el.getAttribute("id")),name:safe(el.getAttribute("name"))});
  const disabled = e => e.matches(":disabled");
  const flag = (e, name) => e.hasAttribute(name);
  const file = f => [f.name, f.size, f.type];
  const state = e => [e.value, e.checked, e.disabled, disabled(e), e.getAttribute("value"),
    e.options && Array.from(e.options, o => o.selected), e.files && Array.from(e.files, file)];

  // Independent model of successful controls, in document order. Compare
  // ordered pairs (including duplicate keys), never Object.fromEntries().
  function model(elements, submitter) {
    const entries = [];
    for (const el of elements) {
      const t = el.type;
      if (!el.name || disabled(el) || el.closest("datalist")) continue;
      if (["checkbox","radio"].includes(t) && !el.checked) continue;
      if (["button","submit","reset"].includes(t) && el !== submitter) continue;
      if (el.options) {
        for (const o of el.options)
          if (o.selected && !disabled(o)) entries.push([el.name,o.value]);
      } else if (t === "file") {
        if (!el.files.length) entries.push([el.name,["",0,"application/octet-stream"]]);
        for (const f of el.files) entries.push([el.name,file(f)]);
      } else {
        entries.push([el.name,el.value]);
      }
    }
    return entries;
  }
  function payload(form, elements, submitter) {
    const data = submitter ? new FormData(form,submitter) : new FormData(form);
    const actual = Array.from(data, ([k,v]) => [k,typeof v === "string" ? v : file(v)]);
    check(same(actual,model(elements,submitter)), "ordered FormData mismatch");
    counts.formDataChecks++;
    return actual;
  }

  const result = {forms:[],controls:[],sections:[],auxiliary:[],counts,
    scripts:doc.scripts.length,inlineBuilders:Array.from(doc.scripts)
      .filter(s => /<(?:form|input|textarea|select|option|button)\b/i.test(s.textContent)).length,
    handlers:doc.querySelectorAll("[onchange],[onclick],[onsubmit],[oninput]").length,
    objects:doc.querySelectorAll("object").length};
  // Kept only for in-memory baseline equality. Never write initial values,
  // option labels, payloads, script contents or local paths into the report.
  const initial = [];
  function exercise(root, template) {
    const all = sel => Array.from(root.querySelectorAll(sel));
    const sourceFields = all("input,select,textarea,button");
    const sourceForms = all("form");
    // Chromium skips form.reset() on a document with no frame. Build a
    // detached fragment owned by about:blank, copying only semantic nodes
    // and inert attributes. No script, URL or event attribute is ever copied.
    const fragment = document.createDocumentFragment();
    const copies = new Map([[root,fragment]]);
    const attrs = ["name","id","type","value","disabled","readonly","required","checked",
      "multiple","selected","form","min","max","step","maxlength","minlength","size",
      "pattern","label","data-field","accept","wrap","cols","rows","dirname"];
    for (const node of all("form,input,select,textarea,button,option,optgroup,datalist,fieldset,legend,output")) {
      let ancestor = node.parentNode;
      while (!copies.has(ancestor)) ancestor = ancestor.parentNode;
      const copy = document.createElement(node.localName);
      for (const name of attrs)
        if (flag(node,name)) copy.setAttribute(name,node.getAttribute(name));
      if (["textarea","option","output"].includes(node.localName)) copy.textContent=node.textContent;
      copies.get(ancestor).appendChild(copy);
      copies.set(node,copy);
    }
    // Explicit form= IDs resolve only while connected (WAN AdGuard account).
    document.body.replaceChildren(fragment);
    const fields = sourceFields.map(e=>copies.get(e));
    const forms = sourceForms.map(f=>copies.get(f));
    for (const e of sourceFields) {
      const copy=copies.get(e);
      check((copies.get(e.form)||null)===copy.form, "form association changed in copy");
      check(same(state(e),state(copy)), "initial state changed in copy");
    }
    const formOffset = result.forms.length;
    const index = f => f ? formOffset + forms.indexOf(f) + 1 : null;
    const members = new Map(forms.map(f => [f,fields.filter(e=>e.form===f)]));
    const sections = all('[data-role="page"],dialog,[role="tabpanel"],details[id],section[id]');
    for (const tab of all("[aria-controls][aria-pressed]")) {
      const panel = root.getElementById(tab.getAttribute("aria-controls"));
      if (panel && !sections.includes(panel)) sections.push(panel);
    }
    const sectionsByNode = new Map();
    for (const element of sections) {
      const section = {id:safe(element.id), kind:element.dataset.role || element.localName,
                       index:result.sections.length+1, fields:0};
      sectionsByNode.set(element,section);
      result.sections.push(section);
    }
    const baseline = new Map();
    for (const f of forms) {
      const actual = payload(f,members.get(f));
      baseline.set(f,actual);
      const src = sourceForms[forms.indexOf(f)];
      check(same(actual,payload(src,sourceFields.filter(e=>e.form===src))),"copy differs from source form");
      const action = src.getAttribute("action");
      result.forms.push({...ident(src),index:index(f), action:safe(action),
        method:safe(src.getAttribute("method")) || "get",
        encoding:safe(src.getAttribute("enctype")) || "application/x-www-form-urlencoded",
        target:safe(src.getAttribute("target")), fields:members.get(f).length, pairs:actual.length});
      initial.push(["form", action, actual]);
    }
    // Non-submitting elements such as sing-box fieldsets and status outputs
    // are not input fields. Exercise and count their state changes separately.
    for (const node of all("fieldset,output")) {
      const el=copies.get(node);
      result.auxiliary.push({...ident(el),tag:el.localName,form:index(el.form),
        disabled:disabled(el), template});
      if (el.localName==="fieldset") {
        const old=el.disabled;
        el.disabled=!old;
        check(el.disabled!==old, "fieldset disabled");
        if (el.form) payload(el.form,members.get(el.form));
        el.disabled=old;
      } else {
        const value=el.value;
        el.value="offline";
        check(el.value==="offline", "output mutation");
        if (el.form) payload(el.form,members.get(el.form));
        el.value=value;
      }
      if (el.form) check(same(payload(el.form,members.get(el.form)),baseline.get(el.form)), "auxiliary restore");
      counts.auxiliaryTrials++;
    }
    const original = fields.map(state);
    const snapshot = JSON.stringify(original);
    const chk = (el, submitter) => {
      if (el.form) {
        const data = payload(el.form,members.get(el.form),submitter);
        if (!same(data,baseline.get(el.form))) counts.payloadChanges++;
      }
      counts.mutations++;
    };
    for (const [i,el] of fields.entries()) {
      const type = el.type;
      const record = {...ident(el),index:result.controls.length+1, tag:el.localName,
        type, form:index(el.form), template, sections:[], disabled:disabled(el),
        readonly:flag(el,"readonly"), required:flag(el,"required")};
      if (el.dataset.field) record.field = safe(el.dataset.field);
      if (!record.name && !record.id)
        record.container = safe(sourceFields[i].parentElement?.closest("[id]")?.id || null);
      for (const a of ["min","max","step","maxlength","minlength","multiple"])
        if (flag(el,a)) record[a] = safe(el.getAttribute(a));
      for (let n=sourceFields[i].parentElement; n; n=n.parentElement) {
        const section = sectionsByNode.get(n);
        if (section) { record.sections.unshift(section.index); section.fields++; }
      }
      result.controls.push(record);
      where = "control " + record.index + " (" + type + ")";
      check(!el.form || members.has(el.form), "missing form owner");
      const before = original[i];
      initial.push(["field",before,el.getAttribute("pattern"),el.name,el.id]);
      const group = type==="radio" && el.name
        ? fields.filter(e=>e.type==="radio" && e.form===el.form && e.name===el.name) : [el];
      const wasChecked = group.filter(e=>e.checked);
      const oldValue = el.getAttribute("value");
      const oldDisabled = el.disabled;
      const manual = !el.form || ["hidden","button","submit","reset"].includes(type);
      record.restore = manual ? "explicit" : "reset";
      const start = counts.mutations;
      const previousChanges = counts.payloadChanges;
      if (el.options) {
        record.scenario = el.options.length ? "select-all" : "empty-select-fixture";
        record.options = Array.from(el.options, (o,k) => ({
          index:k, selected:o.selected, disabled:disabled(o),
          enum:enumValue(o.value), dictionaryIds:Array.from(o.label.matchAll(/<#(\d+)#>/g),m=>m[1])
        }));
        initial.push(["options",Array.from(el.options,o=>[o.value,o.label,o.defaultSelected])]);
        const selected = Array.from(el.options,o=>o.selected);
        if (!record.options.length) {
          check(el.selectedIndex===-1 && el.value==="", "empty select has a value");
          for (const s of ["fixture-a","fixture-b"]) {
            const o=document.createElement("option"); o.value=s; el.appendChild(o);
          }
        }
        el.selectedIndex = -1;
        check(el.selectedIndex===-1 && !el.selectedOptions.length,"clear selection");
        chk(el);
        for (let j=0;j<el.options.length;j++) {
          el.selectedIndex = j;
          check(el.selectedIndex===j && el.selectedOptions.length===1 &&
            el.selectedOptions[0]===el.options[j] && el.value===el.options[j].value,"option round trip");
          chk(el);
          if (record.options.length) counts.optionTrials++;
        }
        if (!record.options.length) el.replaceChildren();
        if (!el.form) {
          el.selectedIndex = -1;
          selected.forEach((v,k)=>{ el.options[k].selected=v; });
        }
      } else if (type==="radio" || type==="checkbox") {
        record.scenario = type==="radio" ? "radio-exclusive" : "check-both";
        record.checked = el.checked;
        record.enum = enumValue(el.value);
        for (const v of [el.checked,!el.checked]) {
          el.checked=v;
          check(el.checked===v && (!v || group.every(x=>x===el || !x.checked)), "checked group");
          chk(el);
        }
        if (!el.form) for (const e of group) e.checked = wasChecked.includes(e);
      } else if (type==="file") {
        record.scenario="memory-file";
        const transfer = new DataTransfer();
        transfer.items.add(new File(["offline"],"fixture.txt",{type:"text/plain"}));
        el.files=transfer.files;
        check(el.files.length===1 && el.files[0].size===7, "file assignment");
        chk(el);
        if (!el.form) el.value="";
      } else if (["submit","button","reset"].includes(type)) {
        record.scenario=type==="submit" && el.form ? "submitter" : "button-state";
        if (type==="submit" && el.form) chk(el,el);
        el.disabled=!oldDisabled;
        check(el.disabled!==oldDisabled,"button disabled property");
        chk(el);
        el.disabled=oldDisabled;
      } else {
        check(["hidden","text","search","textarea","password","number","email","url","tel"].includes(type),
              "unhandled input type");
        record.scenario = type==="number" ? "number" : "write-clear";
        const value = type==="number" ? (el.value==="7" ? "8":"7") :
          (el.value==="中&=+%" ? "b" : "中&=+%") + (type==="textarea" ? "\nnext" : "");
        for (const v of el.value ? [value,""] : ["",value]) {
          el.value=v;
          check(el.value===v, "value assignment");
          chk(el);
        }
        if (type==="number") {
          for (const [attr,delta,invalid] of [["min",-1,"rangeUnderflow"],["max",1,"rangeOverflow"]]) {
            if (!el[attr]) continue;
            el.value = String(Number(el[attr])+delta);
            check(el.validity[invalid], "numeric boundary");
            chk(el);
          }
        }
        // Hidden inputs reflect the value attribute; reset alone cannot
        // restore their original markup. Preserve absent vs empty attributes.
        if (type==="hidden") {
          if (oldValue===null) el.removeAttribute("value"); else el.setAttribute("value",oldValue);
        } else if (!el.form) el.value=before[0];
      }
      record.trials=counts.mutations-start;
      record.payloadChanges=counts.payloadChanges-previousChanges;
      check(record.trials>0, "no trial");
      if (record.disabled && type!=="radio")
        check(!record.payloadChanges, "disabled control affected FormData");
      if (manual) counts.manual++;
      else {
        if (!same(state(el),before)) counts.dirtyResets++;
        HTMLFormElement.prototype.reset.call(el.form);
        counts.resets++;
      }
      check(JSON.stringify(fields.map(state))===snapshot, "field or sibling not restored");
      if (el.form) check(same(payload(el.form,members.get(el.form)),baseline.get(el.form)), "payload not restored");
    }
    for (const f of forms) {
      HTMLFormElement.prototype.reset.call(f);
      check(same(payload(f,members.get(f)),baseline.get(f)), "final reset");
    }
    document.body.replaceChildren();
    for (const t of all("template")) exercise(t.content,safe(t.id) || "anonymous");
  }
  exercise(doc,null);
  return {result,initial};
}
"""


def inventory(root):
    files = {}
    for item in sorted(root.rglob('*')):
        if item.suffix.lower() not in {'.asp', '.htm', '.html'}:
            continue
        name = item.relative_to(root).as_posix()
        if not re.fullmatch(r'[A-Za-z0-9_.\-/]+', name) or item.is_symlink() or not item.is_file():
            raise ValueError(f'Expected ordinary extracted page, got {name!r}')
        files[name] = item.read_bytes()
    if not files:
        raise ValueError('No ASP/HTML/HTM files found')
    return files


def exercise(page, name, data):
    markup, replacements = re.subn(r'<%.*?%>', '', data.decode('utf-8-sig'), flags=re.S)
    try:
        probe = page.evaluate(PROBE, markup)
    except Exception:
        print(f'Failed during {name}')
        raise
    result = probe['result']
    result.update(path=name, serverTagsRemoved=replacements)
    controls = result['controls']
    fields = [c for c in controls if c['template'] is None]
    result['scope'] = ('form' if result['forms'] else 'standalone' if fields else
                       'template' if controls else 'inventory')
    result['counts'].update(
        forms=len(result['forms']), fields=len(fields), templateFields=len(controls)-len(fields),
        owned=sum(c['form'] is not None for c in fields),
        disabled=sum(c['disabled'] for c in fields), readonly=sum(c['readonly'] for c in fields),
        emptySelects=sum(c.get('options') == [] for c in fields),
        staticOptions=sum(len(c.get('options', [])) for c in fields),
        wizardPages=sum(s['kind'] == 'page' for s in result['sections']))
    return result, probe['initial']


def compare(old, new):
    # Includes order, associations, initial values (private), option values
    # and labels, form attributes and native constraints. Scripts are separate.
    before, defaults = old
    after, current = new
    changed = [k for k in ('forms', 'sections', 'controls', 'auxiliary') if before[k] != after[k]]
    if defaults != current:
        changed.append('initialStateOrOptions')
    return changed


def run(target, baseline):
    report = {'schema': 1, 'pages': [], 'compared': baseline is not None}
    differences = {}
    totals = Counter()
    types = Counter()
    requests = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which('chromium'))
        report['chromium'] = browser.version
        context = browser.new_context(java_script_enabled=False, offline=True, service_workers='block')
        context.on('request', lambda request: requests.append(request.resource_type))
        context.route('**/*', lambda route: route.abort())
        page = context.new_page()
        # Run both trees independently, including byte-identical pages.
        for name in sorted(set(target) | set(baseline or {})):
            old = exercise(page, name, baseline[name]) if baseline and name in baseline else None
            if name not in target:
                differences[name] = ['removed']
                continue
            new = exercise(page, name, target[name])
            result = new[0]
            if baseline is not None:
                result['bytesChanged'] = baseline.get(name) != target[name]
                changed = compare(old, new) if old else ['added']
                if changed:
                    differences[name] = changed
            report['pages'].append(result)
            totals.update(result['counts'])
            totals['files'] += 1
            totals['withFields'] += bool(result['counts']['fields'])
            totals['withForms'] += bool(result['forms'])
            totals['inlineBuilderFiles'] += bool(result['inlineBuilders'])
            types.update(c['type'] for c in result['controls'] if c['template'] is None)
        if page.url != 'about:blank' or len(context.pages) != 1 or len(page.frames) != 1 or requests:
            raise RuntimeError(f'Unexpected navigation or requests ({len(requests)})')
        context.close()
        browser.close()
    if not totals['forms'] or not totals['fields']:
        raise RuntimeError('Input has no testable forms')
    expected = totals['fields'] + totals['templateFields']
    if (totals['resets'] + totals['manual'] != expected or totals['mutations'] < expected
            or totals['optionTrials'] < totals['staticOptions']):
        raise RuntimeError('Incomplete native control trials')
    # Literal references describe possible page relationships, not executed
    # navigation. The mobile wizard also loads pages by section ID at runtime.
    refs = {path: set() for path in target}
    for parent, source in target.items():
        for token in re.findall(rb'(?<![\w./-])/?[\w./-]+\.(?:asp|html?)\b', source, re.I):
            path = token.decode('ascii').lstrip('/')
            if '/' not in path and not token.startswith(b'/'):
                relative = (Path(parent).parent / path).as_posix()
                if relative in target:
                    path = relative
            if path in refs and path != parent:
                refs[path].add(parent)
    for result in report['pages']:
        result['referencedBy'] = sorted(refs[result['path']])
        for section in result['sections']:
            fragment = f"mobile/pages/{section['id']}.html"
            if section['kind'] == 'page' and fragment in target:
                section['fragment'] = fragment
    report.update(counts=dict(totals), types=dict(types), requests=len(requests), differences=differences)
    return report


def markdown(report):
    n = report['counts']
    lines = [
        '# BT10 离线网页与表单验收',
        '',
        f"Chromium {report['chromium']}。扫描 {n['files']} 个 ASP / HTML / HTM 文件。"
        f"其中 {n['withForms']} 个文件含 {n['forms']} 个表单，"
        f"{n['withFields']-n['withForms']} 个文件只有独立控件，"
        f"其余 {n['files']-n['withFields']} 个文件无原生输入控件，仅作清点。",
        '',
        f"{n['fields']} 个控件中 {n['owned']} 个有表单归属，"
        f"{n['fields']-n['owned']} 个独立。另测 {n['templateFields']} 个 template 内控件。"
        f"逐项选择 {n['staticOptions']} 个静态选项。"
        f"{n['emptySelects']} 个空选择框仅验证空状态、临时填入两项及恢复。"
        f"向导识别 {n['wizardPages']} 个 data-role=page 子页。",
        '',
        f"共执行 {n['mutations']} 次控件状态或提交按钮试验，"
        f"{n['formDataChecks']} 次有序 FormData 核对，"
        f"{n['payloadChanges']} 次产生表单数据差异。"
        f"{n['resets']} 个控件使用原生表单重置，其中 {n['dirtyResets']} 个在重置前与初始状态不同。"
        f"{n['manual']} 个显式还原。另测 {n['auxiliaryTrials']} 个 fieldset 或 output 的状态变化。"
        "以上试验次数包括模板，只有候选版本计入统计。",
        '',
        '## 复跑',
        '',
        '使用 Python 3、Playwright 和 Chromium，在仓库根目录执行。'
        '将 ROOTFS 和 R37 分别指向候选固件和基准固件解包后的根目录。单版本可省略 --baseline。',
        '',
        '```bash',
        'python3 -B tools/test-bt10-page-matrix.py "$ROOTFS/www" --baseline "$R37/www" --out report',
        '```',
        '',
        '## 验收范围',
        '',
        '- 禁用页面脚本、网络和 Service Worker。观察到的网络请求为 0。移除 ASP 服务端标签，保留语言占位符。'
        '仅把表单结构和安全属性复制到空白页，核对原始 DOM 的字段归属、初始状态和表单数据。',
        '- 写入并清空文本，测试数字上下界、内存文件、单选互斥、复选开关、逐项选择与按钮禁用。'
        '每轮检查同页控件完整还原。按文档顺序独立计算可提交字段，保留重名项，核对变更和复原后的 FormData。'
        '不点击、不提交、不上传。',
        '- matrix.json 按相对路径列出表单、字段、场景、恢复方式和选项。form、sections 引用本页从 1 开始的索引，'
        '选项从 0 开始。enum 仅列静态短枚举，container 标出匿名控件最近的上级 ID。'
        '控件清单包含隐藏、禁用及只读项。程序赋值不代表用户可编辑。',
        '- referencedBy 来自其他页面中的文件名引用，fragment 是与向导子页同名的独立文件。'
        '这些关联只用于定位。dictionaryIds 列出选项文字中的语言包编号。',
        '- inventory 仅做结构清点。inlineBuilders 是内联脚本含控件标记的线索，不能证明动态覆盖。'
        '未执行 JS、动态渲染、机型分支、事件处理、服务端校验、NVRAM 保存、设备联动或网络通信。',
        '',
    ]
    if report['compared']:
        changed = [p['path'] for p in report['pages'] if p['bytesChanged']]
        lines.extend([
            '## 基准差分',
            '',
            f"原生表单或页面清单差异共 {len(report['differences'])} 项。"
            '新增、删除或表单结构、默认值、选项有变化时返回非零。'
            '脚本源码等字节变化单独列出，需另做业务回归。',
            '',
            '候选中新增或字节变化的文件为 ' + '、'.join(changed) + '。' if changed else '没有新增或字节变化的页面文件。',
            '',
        ])
        for name, reasons in report['differences'].items():
            lines.append(f"- {name}（{', '.join(reasons)}）")
    lines.extend(['', '## 逐文件清单', '',
                  '| 相对路径 | 范围 | 表单 | 控件 | 静态选项 | 空选择框 | 试验 |',
                  '|---|---|---:|---:|---:|---:|---:|'])
    for p in report['pages']:
        c = p['counts']
        lines.append(f"| {p['path']} | {p['scope']} | {c['forms']} | {c['fields']} | "
                     f"{c['staticOptions']} | {c['emptySelects']} | {c['mutations']} |")
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('www', type=Path)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    report = run(inventory(args.www), inventory(args.baseline) if args.baseline else None)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / 'matrix.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    (args.out / 'README.md').write_text(markdown(report), encoding='utf-8')
    print(json.dumps(report['counts'], sort_keys=True))
    if report['differences']:
        raise SystemExit(f"Native page differences: {report['differences']}")
    print('PASS offline native controls; no page scripts or network requests')


if __name__ == '__main__':
    main()
