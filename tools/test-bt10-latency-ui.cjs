// Exercise the actual ASP controller, including its confirmation read.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const file = process.argv[2] || path.join(__dirname,'../asuswrt/release/src/router/www/QoS_EZQoS.asp');
const asp = fs.readFileSync(file,'utf8');
const controller = asp.slice(asp.indexOf('function initBt10Latency()'),asp.indexOf('function initial()'));
assert.match(asp,/function initial\(\)\s*\{\s*initBt10Latency\(\);/);
assert.match(asp,/<button type="button" id="bt10LatencySwitch" role="switch"/);
assert.match(controller,/<% nvram_match\("bt10_latency", "0", "off"\); %>/);
function mount(saved, model='BT10', mode='RT', re='0', lang='CN') {
  const requests=[];
  const button = {setAttribute(k,v) { this[k]=v; }};
  const dom = {
    bt10LatencySwitch:button, bt10LatencyHint:{}, bt10LatencyTitle:{},
    preferred_lang:{value:lang}, bt10LatencyRow:{style:{display:'none'}}
  };
  const code=controller.replace(/<%.*?%>/g,saved==='0'?'off':'');
  vm.runInNewContext(code+'\ninitBt10Latency();',{
    based_modelid:model, re_mode:re, isSwMode:m=>mode===m,
    document:{getElementById:id=>dom[id]}, $:{ajax:opts=>requests.push(opts)}
  });
  return {button,requests,row:dom.bt10LatencyRow,hint:dom.bt10LatencyHint,title:dom.bt10LatencyTitle};
}
for (const args of [['1','BT10','RT','1'],['1','BT10','AP'],['1','Other']]) {
  const {button,row}=mount(...args);
  assert.equal(row.style.display,'none');
  assert.equal(button.onclick,undefined);
}
for (const saved of [undefined,'','0','1']) {
  const {button,row,title,requests,hint}=mount(saved);
  assert.equal(row.style.display,'');
  assert.equal(title.innerText,'智能低延迟');
  assert.equal(requests.length,0);
  assert.equal(button.innerText,saved==='0'?'OFF':'ON');
  for (const next of (saved==='0'?['1','0']:['0','1'])) {
    button.onclick();
    button.onclick();
    assert.equal(button.disabled,true);
    assert.equal(requests.length,1);
    const post=requests.shift();
    assert.equal(post.url,'/applyapp.cgi');
    assert.equal(post.type,'POST');
    assert.deepEqual(JSON.parse(decodeURIComponent(post.data)),{
      action_mode:'apply',rc_service:'restart_bt10latency',bt10_latency:next
    });
    post.success({modify:'1'});
    assert.equal(button.disabled,true);
    const read=requests.shift();
    assert.equal(read.url,'/appGet.cgi?hook=nvram_get(bt10_latency)');
    assert.equal(read.cache,false);
    read.success({bt10_latency:next});
    assert.equal(button.disabled,false);
    assert.equal(button['aria-checked'],String(next==='1'));
    assert.equal(button.innerText,next==='1'?'ON':'OFF');
    assert.match(hint.innerText,/保存/);
  }
}
for (const failure of ['timeout','error','mismatch','read']) {
  const {button,requests,hint,title}=mount('0','BT10','RT','0','EN');
  assert.equal(title.innerText,'Smart low latency');
  button.onclick();
  const post=requests.shift();
  if (failure==='timeout') post.error();
  else if (failure==='error') post.success({error:'bad_setting'});
  else {
    post.success({modify:'0'});
    const get=requests.shift();
    if (failure==='read') get.error();
    else get.success({bt10_latency:'0'});
  }
  assert.equal(button.disabled,false);
  assert.equal(button.innerText,'OFF');
  assert.match(hint.innerText,/Refresh/);
  assert.equal(requests.length,0);
}
console.log('PASS low-latency UI visibility, defaults, save/readback, duplicate clicks and failures');
