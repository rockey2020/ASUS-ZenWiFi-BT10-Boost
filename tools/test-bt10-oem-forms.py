#!/usr/bin/env python3
"""Offline Chromium regression tests for the original ASUS forms and quick switches.

    python3 tools/test-bt10-oem-forms.py [extracted/www]

Requires Python Playwright and a Chromium browser. Run the original page
fragments, switch plugin, validators and FormData with mocked router state,
navigation and peripheral APIs. The browser cannot reach external services.
"""
import os
import re
import shutil
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

WWW = (Path(sys.argv[1]) if len(sys.argv) > 1 else
       Path(__file__).resolve().parents[1] / "asuswrt/release/src/router/www")
SOURCE = (WWW / "sysdep/FUNCTION/QIS_V3").exists()


def read(path):
    if SOURCE:
        if path == "QIS_wizard.htm" or path.startswith("mobile/"):
            path = "sysdep/FUNCTION/QIS_V3/" + path
        if path.startswith("VPN/"):
            path = "sysdep/FUNCTION/VPNS_V2/" + path
    return (WWW / path).read_text(encoding="utf-8-sig")


def span(text, start, end):
    pos = text.index(start)
    return text[pos:text.index(end, pos)]


def render(text):
    # Save the relevant nvram_get hooks for substitution in each test.
    text = re.sub(r'<%\s*nvram_get\("([^"]+)"\);\s*%>', r'@@\1@@', text)
    return re.sub(r'<%.*?%>', '', text, flags=re.S)


def body(path):
    src = re.sub(r'<script\b.*?</script>', '', read(path), flags=re.I | re.S)
    src = re.sub(r'\b(src|href)="[^"]*"', '', src, flags=re.I)
    return render(re.split(r'<body\b[^>]*>', src, flags=re.I)[1].split('</body>')[0])


STATE = read("state.js")
SETUP = r"""
$.fx.off = true;
var saved, payload, warning, next, curState, nav, based_modelid, re_mode;
var systemVariable={}, apply={}, qisPostData={}, twoPorts=false;
var goTo={Wireless(){next++}};
var httpApi={nvramGet(keys){return Object.fromEntries(keys.map(k=>[k,saved[k]]))},nvramSet(data){payload=data}};
function isSupport(name){return name==="openvpnd" || (twoPorts && name==="port2_device")}
function is_cloud_profile(){return false}
function useDefaultWAN(){return true}
function isWANChanged(){return false}
function hadPlugged(){return false}
function showLoading(){}
function inputRCtrl1(){}
function show_customize_alert(msg){warning=msg}
window.alert=show_customize_alert;
HTMLFormElement.prototype.submit=function(){payload=Object.fromEntries(new FormData(this))};
function fill(source){return source.replace(/@@(\w+)@@/g,(_,key)=>saved[key]??"")}
function reset(values={}){
    saved=values; payload=warning=null; curState=next=0; nav={};
}
var total=0, failed=[];
function check(ok, ...info){
    ++total;
    if(!ok) failed.push([based_modelid,systemVariable.opMode,re_mode,...info]);
}
function warned(){return warning && warning.includes("17300") && warning.includes("AdGuard Home")}
"""


def switches(page):
    vpn = span(read("VPN/vpns.html"), "function show_vpn_serverlist()", "function initial()")
    cloud = read("cloud_main.asp")
    wizard = span(read("aicloud_qis.asp"), "function initial()", "function open_aicloud(")
    switches = {name: render(span(cloud, "$('#" + name + "').iphoneSwitch", "</script>"))
                for name in ("radio_clouddisk_enable", "radio_smartAccess_enable")}
    page.evaluate("""([vpn, cloudHtml, switches, quickHtml, wizard, guard])=>{
        document.body.innerHTML='<div id="srv_profile_list"></div>';
        (0,eval)(vpn);
        for(const proto of ['tcp-server','udp']) for(const port of ['','17299','17300','17301']){
            for(const on of ['0','1']){
                reset({vpn_server_port:port, vpn_server_proto:proto, VPNServer_enable:on, vpn_serverx_dns:'',
                    vpn_server_unit:'1', vpn_server1_port:port, vpn_server1_proto:proto});
                show_vpn_serverlist();
                const toggle=$('[type=openvpn] .svr_item_switch_container');
                toggle.click();
                const stop=on==='1', blocked=bt10AdGuardHome && !stop && proto!=='udp' && port==='17300';
                const blank=port==='' && !(bt10AdGuardHome && stop);
                check(blank ? !payload && warning && !warned() && toggle.find('.switch').hasClass(stop?'on':'off')
                    : blocked ? !payload && warned() && toggle.find('.switch').hasClass('off')
                    : !warning && payload && payload.VPNServer_enable===(stop?'0':'1')
                      && payload.rc_service.includes(stop?'stop_openvpnd':'restart_openvpnd'),
                    'OpenVPN',proto,port,on,payload);
            }
        }
        // rc starts the selected numbered instance. The editor's mirror can be stale.
        if(bt10AdGuardHome) for(const unit of ['1','2']) for(const on of ['0','1']){
            for(const proto of ['tcp-server','udp']) for(const port of ['1194','17300','','2.5','65536']){
                const stale=port==='1194'?'17300':'1194';
                reset({vpn_server_unit:unit, VPNServer_enable:on, vpn_serverx_dns:'',
                       vpn_server_port:stale, vpn_server_proto:'tcp-server',
                       ['vpn_server'+unit+'_port']:port, ['vpn_server'+unit+'_proto']:proto,
                       ['vpn_server'+(3-unit)+'_port']:stale, ['vpn_server'+(3-unit)+'_proto']:'tcp-server'});
                show_vpn_serverlist();
                const toggle=$('[type=openvpn] .svr_item_switch_container');
                toggle.click();
                const invalid=!['1194','17300'].includes(port) || (proto==='tcp-server' && port==='17300');
                check(on==='0' && invalid ? !payload && !!warning && toggle.find('.switch').hasClass('off') :
                      !warning && payload?.VPNServer_enable===(on==='1'?'0':'1'), 'OpenVPN instance',unit,on,proto,port);
            }
        }
        for(const mode of ['0','1','2']) for(const http of ['8082','17300']) for(const https of ['443','17300']){
            const ports={st_webdav_mode:mode,webdav_http_port:http,webdav_https_port:https};
            const conflict=bt10AdGuardHome && (http==='17300' || https==='17300');
            for(const [id,code] of Object.entries(switches)) for(const on of ['0','1']){
                reset({...ports,enable_webdav:on,webdav_aidisk:on,webdav_proxy:on});
                document.body.innerHTML=fill(cloudHtml);
                curState=on;
                const key=id.includes('clouddisk')?'webdav_aidisk':'webdav_proxy';
                new Function('location',fill(guard+code))(nav);
                $('#'+id).click();
                check(conflict && on==='0' ? !payload && warned() && nav.href==='cloud_settings.asp'
                    : !warning && payload && payload[key]===(on==='0'?'1':'0')
                      && payload.action_script==='restart_webdav', id,mode,http,https,on);
            }
            reset(ports);
            document.body.innerHTML=fill(quickHtml);
            const run=new Function('location','enable_webdav','wanlink_ipaddr','setTimeout',
                fill(guard+wizard)+';initial()');
            run(nav,'0',()=> '192.0.2.2',()=>next++);
            check(conflict ? !payload && !next && warned() && nav.href==='cloud_settings.asp'
                : !warning && next===1 && payload && payload.enable_webdav==='1',
                'AiCloud wizard',mode,http,https);
            for(const ddns of ['0','1']){
                reset(ports);
                document.body.innerHTML=fill(quickHtml);
                const resume=new Function('location','enable_webdav','wanlink_ipaddr','setTimeout',
                    'ddns_enable_x','ddns_hostname_x','restart_time',fill(guard+wizard)+';initial()');
                resume(nav,'1',()=> '192.0.2.2',()=>next++,ddns,'router.example',0);
                check(conflict ? !payload && !next && warned() && nav.href==='cloud_settings.asp'
                    : !warning && (ddns==='1' ? !payload && next===1 : payload?.action_script==='adm_asusddns_register'),
                    'AiCloud already enabled',mode,http,https,ddns);
            }
        }
    }""", [vpn, body("cloud_main.asp"), switches, body("aicloud_qis.asp"), render(wizard),
           render(span(STATE, "function isPortConflict(", "var isNotIE"))])



def webdav_ports(page):
    for disk in (True, False):
        path = "Advanced_AiDisk_webdav.asp" if disk else "cloud_settings.asp"
        code = span(read(path), "function hideAll(" if disk else "function applyRule()", "</script>")
        page.evaluate("""([html,code,disk])=>{
            document.body.innerHTML=fill(html);
            (0,eval)(code);
            const f=document.form;
            if(disk) {
                f.enable_webdav.value='1'; f.st_webdav_mode.value='2'; hideAll('1');
            } else {
                f.webdav_lock_times.value='5'; f.webdav_lock_interval.value='10';
            }
            for(const field of ['webdav_http_port','webdav_https_port']){
                const valid=['1','17299','17301','65535'];
                if(bt10AdGuardHome) valid.push(field==='webdav_http_port'?'08082':'00443');
                const invalid=['','0','65536','655360','2.5','10:20','2e2','0x1f',' 80','+20','17300'];
                for(const value of (bt10AdGuardHome ? valid.concat(invalid) : valid)){
                    reset();
                    f.webdav_http_port.value='8082'; f.webdav_https_port.value='443';
                    if(disk && !bt10AdGuardHome){
                        f.st_webdav_mode.value=field==='webdav_http_port'?'0':'1';
                        hideAll('1');
                    }
                    f[field].value=value;
                    applyRule();
                    check(valid.includes(value) ? !warning && payload?.[field]===String(+value) : !!warning && !payload,
                          'WebDAV decimal',disk,field,value);
                }
            }
        }""", [body(path), render(code), disk])


def webdav_visibility(page):
    firewall = "Advanced_BasicFirewall_Content.asp"
    disk = "Advanced_AiDisk_webdav.asp"
    page.evaluate("""([fw,fwCode,disk,diskCode])=>{
        reset({webdav_http_port:'17300',webdav_https_port:'443'});
        document.body.innerHTML=fill(fw);
        for(const id of ['ipv4_fw_rulelist_table','ipv6_fw_rulelist_table'])
            if(!document.getElementById(id)) $('body').append('<table id="'+id+'"><tr><td></td></tr></table>');
        const fields=['st_webdav_mode','webdav_http_port','webdav_https_port'];
        new Function(fwCode+';applyRule()')();
        check(payload && payload.action_script==='restart_firewall' &&
            fields.every(k=>(k in payload)===!bt10AdGuardHome), 'firewall',payload);
        for(const mode of ['0','1','2']){
            document.body.innerHTML=fill(disk);
            const f=document.form;
            (0,eval)(diskCode);
            f.st_webdav_mode.value=mode;
            f.enable_webdav.value='1'; hideAll('1');
            f.enable_webdav.value='0'; hideAll('0');
            if(bt10AdGuardHome) f.webdav_https_port.value='';
            payload=null;
            applyRule();
            check(payload && payload.enable_webdav==='0' && (bt10AdGuardHome ?
                fields.every(k=>!(k in payload)) && payload.webdav_aidisk==='0' && payload.webdav_proxy==='0'
                : payload.st_webdav_mode===mode), 'AiDisk stop',mode,payload);
            f.enable_webdav.value='1'; hideAll('1');
            check(!f.st_webdav_mode.disabled && f.webdav_https_port.disabled===(!bt10AdGuardHome && mode==='0') &&
                f.webdav_http_port.disabled===(!bt10AdGuardHome && mode!=='0'),
                'AiDisk restore',mode);
            for(const [http, https] of [['17300','443'],['8082','17300'],['8082','443'], ['8082','08082']]){
                payload=null; warning='';
                f.webdav_http_port.value=http;
                f.webdav_https_port.value=https;
                applyRule();
                const collision=bt10AdGuardHome && (http==='17300' || https==='17300' || +http===+https);
                check(collision ? !payload && !!warning :
                    payload && !('webdav_aidisk' in payload) && !('webdav_proxy' in payload) && !warning,
                    'AiDisk enable',mode,http,https);
            }
        }
    }""", [body(firewall), span(read(firewall), "function applyRule()", "function hideport("),
           body(disk), span(read(disk), "function hideAll(", "</script>")])


def qis(page):
    plugin = read("mobile/js/plugins.js")
    handler = read("mobile/js/handler.js")
    code = (span(plugin, "jQuery.fn.showTextHint", "jQuery.fn.showSelectorHint") +
            span(plugin, "function hasBlank(", "function hadPlugged(") +
            span(handler, "function useBt10AdGuardHome(", "apply.v6plus =") +
            span(handler, "apply.iptv =", "apply.wan_dhcp_option ="))
    page.evaluate("""([html,code])=>{
        reset();
        document.body.innerHTML=fill(html);
        (0,eval)(code);
        const strict=systemVariable.productid==='BT10' && systemVariable.opMode==='RT';
        for(const two of [true,false]){
            twoPorts=two;
            for(const [i,name] of (two?['internet','stb']:['internet','stb','voip']).entries()){
                for(const tag of [true,false]){
                    const field='#'+name+(tag?'_vid':'_prio');
                    const key='switch_wan'+i+(tag?'tagid':'prio');
                    const valid=tag?['','2','0020','4094']:['','0','7'];
                    const bad=tag?['1','4095','a']:['8','-1','a'];
                    const coerced=tag?['2.5','2e2','0x20','+20',' 20','00020']:['0.5','07',' ','+1','1e0'];
                    for(const value of valid.concat(bad,coerced)){
                        qisPostData={switch_wantag:'manual',wan_proto:'dhcp'};
                        next=0;
                        $('.textInputIptv').val('');
                        $(field).val(value);
                        apply.iptv();
                        const reject=bad.includes(value) || (strict && coerced.includes(value));
                        check(reject ? next===0 && !(key in qisPostData) && $(field).parent().find('.hint').length>0
                            : next===1 && qisPostData[key]===value && !$('.hint').length,
                            'QIS manual VLAN',two,field,value,next);
                    }
                }
            }
        }
        for(const staticIP of [true,false]){
            next=0;
            qisPostData=staticIP ? {wan_ipaddr_x:''} : {switch_wantag:'movistar',wan_proto:'dhcp'};
            $('#static_ipaddr,#iptv_ipaddr').val('192.0.2.2');
            $('#static_subnet,#iptv_netmask').val('255.255.255.0');
            $('#static_gateway,#iptv_gateway').val('192.0.2.1');
            $('#static_dns1,#iptv_dns1').val('');
            if(staticIP) apply.static(); else apply.iptv();
            check(next===(strict?1:0), 'QIS static IP without DNS',staticIP,next);
        }
    }""", [body("QIS_wizard.htm"), code])


def management(page):
    src = read("Advanced_System_Content.asp")
    page.evaluate("""([html,code])=>{
        reset({http_lanport:'80',http_autologout:'20'});
        document.body.innerHTML=fill(html);
        const f=document.form;
        Object.assign(window,{hdspindown_support:false,change_url(){}, wan0_proto:'dhcp', HTTPS_support:true,
            tmo_support:false,orig_shell_timeout_x:'60', pagecache_ratio_support:false,
            reboot_schedule_support:false,restrict_rulelist_array:[], WebDav_support:true,
            ssh_support:true, openvpnd_support:true, nodm_support:true});
        (0,eval)(fill(code));
        f.sshd_enable.value='1';
        f.sshd_pass[0].checked=true;
        f.misc_http_x[0].checked=true;
        f.shell_timeout_x.value='60';
        const defaults={sshd_port:'22',https_lanport:'8443',misc_httpport_x:'8080',misc_httpsport_x:'8444'};
        for(const k of Object.keys(defaults)) for(const port of ['17299','17300','17301']){
            for(const [id,value] of Object.entries(defaults)){
                f[id].disabled=false;
                f[id].value=value;
            }
            warning=null;
            f[k].value=port;
            const ok=validForm();
            const conflict=bt10AdGuardHome && port==='17300';
            check(conflict?!ok && warned():ok&&!warning,'management',k,port,ok,warning);
        }
    }""", [body("Advanced_System_Content.asp"), render(span(src, "function validForm()", "function done_validating("))])


def ipv6(page):
    # Exercise real mode changes. inputCtrl() can individually re-enable DNS
    # controls even on BT10, so check FormData after every transition.
    for unit, name in [("ipv6", "Advanced_IPv6_Content.asp"), ("ipv61", "Advanced_IPv61_Content.asp")]:
        src = read(name)
        code = render(span(src, "function initial()", "function validForm()"))
        input_ctl = span(STATE, "function inputCtrl(", "function inputHideCtrl(")
        page.evaluate("""([html,code,unit,name])=>{
            for(const wan of ['dhcp','pppoe']){
                reset();
                document.body.innerHTML=fill(html);
                Object.assign(window,{rog_support:false,tuf_support:false,current_url:name, wan_proto_orig:wan,
                    IPv6_Only_support:true, IPv6_Passthrough_support:true, yadns_support:false,
                    ipv6_unit:unit==='ipv6'?'0':'1', wans_flag:false, faq_href:'#', genWANSoption(){}, show_menu(){}, update_info(){},
                    [unit+'_proto_orig']:'disabled',[unit+'_tun6rd_dhcp']:'0',wan0_ipaddr:'192.0.2.1',wan1_ipaddr:'192.0.2.2',
                    [unit+'_dhcp_start_orig']:'',[unit+'_dhcp_end_orig']:''});
                (0,eval)(fill(code));
                initial();
                const f=document.form;
                for(const value of ['dhcp6','ipv6pt','flets','6to4','6in4','6rd','other','disabled']){
                    f[unit+'_service'].value=value;
                    f[unit+'_dnsenable'][1].checked=true;
                    showInputfield(value);
                    const data=new FormData(f);
                    const dns=data.has(unit+'_dns1')||data.has(unit+'_dns2')||data.has(unit+'_dns3')||data.has(unit+'_dnsenable');
                    check(dns===(!bt10AdGuardHome && value!=='disabled') && data.has(unit+'_service'),
                        name,wan,value,dns,data.get(unit+'_service'));
                }
            }
        }""", [body(name), input_ctl + code, unit, name])


def lan_vpn(page):
    # Verify hidden DNS settings are omitted while address fields remain writable.
    for page_id, fields, unrelated, end in [
        ("DHCP_Content", ["dhcp_dns1_x", "dhcp_dns2_x", "ipv6_dns1_x", "dhcpd_dns_router", "dhcp_dnsip_x_0"],
         "dhcp_start", "if(lyra_hide_support)"),
        ("MultiSubnet_Content", ["dhcp_dns1_x", "dhcp_dns"], "dhcp_start", "show_menu()"),
        ("VPN_PPTP", ["pptpd_dns1", "pptpd_dns2", "pptpd_dnsenable_x"], "pptpd_wins1", "show_menu()"),
        ("VPN_IPSec", ["ipsec_dns1", "ipsec_dns2"], "ipsec_wins1", "show_menu()"),
        ("WireguardClient_Content", ["wgc_dns"], "wgc_addr", "show_menu()"),
        ("WireguardServer_Content", ["wgs_dns"], "wgs_addr", "show_menu()"),
        ("WAN_Content", ["wan_dns1_x", "wan_dns2_x", "wan_dnsenable_x"], "wan_ipaddr_x",
         "change_wan_type(document.form.wan_proto.value, 0)"),
    ]:
        name = f"Advanced_{page_id}.asp"
        code = render(span(read(name), "if(bt10AdGuardHome)", end))
        page.evaluate("""([html,code,name,fields,other])=>{
            reset();
            document.body.innerHTML=fill(html);
            const f=document.form;
            for(const k of [...fields,other]){
                const input=document.querySelector('[name="'+k+'"]');
                if(!input)throw Error(name+' '+k);
                if(input.type==='radio')input.checked=true;
                else input.value='192.0.2.4';
            }
            new Function('updatDNSListOnline',fill(code))(()=>{});
            const data=new FormData(f);
            check(data.get(other)==='192.0.2.4' && fields.every(k=>data.has(k)===!bt10AdGuardHome),
                  name,fields.map(k=>[k,data.get(k)]),data.get(other));
        }""", [body(name), code, name, fields, unrelated])


def device_map(page):
    name = 'device-map/internet.asp'
    code = span(read(name), 'function update_all_dns(', 'function update_wanip(')
    # Exercise the deferred firmware check without running the topology animation.
    topology = read('aimesh/aimesh_topology.html')
    pos = topology.index('if(based_modelid !== "BT10"){')
    update = re.match(r'if\(based_modelid !== "BT10"\)\{.*?5000\);\s*\}', topology[pos:], re.S)[0]
    page.evaluate("""([html,code,topology])=>{
        reset();
        document.body.innerHTML=fill(html);
        window.showtext2=(el,value)=>$(el).text(value);
        window.wan_ipv6_network_json={status:'0'};
        (0,eval)(code);
        for(const unit of [0,1]){
            update_all_dns('192.0.2.53 192.0.2.54','',unit);
            const key=unit?'#secondary_DNS1':'#DNS1';
            check($(key).text()===(bt10AdGuardHome?'AdGuard Home':'192.0.2.53'),'device-map',unit);
        }
        new Function('setTimeout',topology)(fn=>fn());
        check(based_modelid==='BT10'?!payload:payload?.action_mode==='firmware_check','AiMesh topology update');
    }""", [body(name), code, update])


def legacy_vpn(page):
    name = "Advanced_VPN_OpenVPN.asp"
    src = read(name)
    code = render(span(src, "function formShowAndHide(", "function addRow(") +
                  span(src, "function handle_ipv6_submit_settings(", "</script>") +
                  span(STATE, "function getRadioValue(", "function calGDpostion("))
    # Parse the original table/form nesting in a document, preserving ownership of the certificate inputs.
    page.set_content("<html><body>" + body(name) + "</body></html>")
    page.evaluate("""code=>{
        Object.assign(window,{wan0_proto:'dhcp', WebDav_support:true, ssh_support:true,
            openvpnd_support:true, nodm_support:true});
        for(const id of ['openvpnd_clientlist_table','openvpn_clientlist_table']){
            if(!document.getElementById(id)) $('body').append('<table id="'+id+'"><tr><td></td></tr></table>');
        }
        const f=document.form;
        for(const mode of ['1','2']) for(const port of ['17299','17300','17301']) for(const proto of ['tcp-server','udp']){
            for(const active of ['0','1']) for(const samba of [0,1]){
                reset({vpn_server_port:port,vpn_server_reneg:'-1'});
                window.enable_samba=samba;
                window.openvpn_unit=mode;
                f.vpn_server_unit.value=mode;
                f.vpn_server_port_basic.value=f.vpn_server_port_adv.value=f.vpn_server_port.value=port;
                f.vpn_server_reneg.value='-1';
                f.vpn_server_proto.value=proto;
                f.vpn_server_if.value='tap'; f.vpn_server_dhcp.value='1';
                f.vpn_serverx_dns.value='1,2,'; f.vpn_serverx_eas.value='1,2,';
                f.vpn_server_x_dns.value='1';
                f.vpn_server_custom.value='unchanged';
                f.VPNServer_mode.value='openvpn';
                f.vpn_clientlist_commonname_0.value='draft';
                f.vpn_clientlist_subnet_0.value='192.0.2.0';
                f.vpn_clientlist_netmask_0.value='255.255.255.0';
                document.getElementById('selSwitchMode').value=mode;
                (0,eval)(fill(code));
                f.VPNServer_enable.value=active;
                const stop=active==='0';
                if(stop) formShowAndHide(0,'openvpn');
                const fields=Array.from(f.elements,x=>x.disabled);
                applyRule();
                const blocked=!stop && bt10AdGuardHome && port==='17300' && proto==='tcp-server';
                const action=(stop?'stop_openvpnd':'restart_openvpnd;restart_chpass')+(samba?';restart_samba':'');
                const isolated=stop && bt10AdGuardHome;
                const stopKeys=['VPNServer_enable','vpn_server_unit','action_mode','action_script','action_wait',
                    'current_page','next_page','modified'];
                check(blocked ? !payload && warned() : payload && !warning &&
                    payload.VPNServer_enable===active && payload.action_script===action &&
                    payload.vpn_server_unit===mode && (isolated ?
                        Object.keys(payload).sort().join()===stopKeys.sort().join()
                        && f.vpn_clientlist_commonname_0.value==='draft'
                        && fields.every((v,i)=>f.elements[i].disabled===v)
                        : payload.vpn_server_port===port && payload.vpn_server_proto===proto),
                    'Legacy OpenVPN',mode,port,proto,active,samba,warning,payload?.action_script);
            }
        }
    }""", code)


def run():
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.getenv("CHROMIUM") or shutil.which("chromium"))
        page = browser.new_page(service_workers="block", viewport={"width": 390, "height": 850})
        page.route("**/*", lambda route: route.fulfill(body="<body></body>", content_type="text/html")
                   if route.request.url == "http://router.invalid/" else route.abort())
        page.goto("http://router.invalid/")
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        for path in ("js/jquery.js", "switcherplugin/jquery.iphone-switch.js", "validator.js"):
            page.add_script_tag(content=read(path))
        page.add_script_tag(content=SETUP + span(STATE, "function FormActions(", "function change_wl_unit(")
                            + span(read("mobile/js/plugins.js"), "var isSwMode =", "var isOriginSwMode ="))
        role = re.search(r'var bt10AdGuardHome = .*;', STATE)[0]
        guard = render(span(STATE, "function isPortConflict(", "var isNotIE"))
        for test in (qis, switches, webdav_visibility, webdav_ports, management, ipv6, lan_vpn, device_map, legacy_vpn):
            before = page.evaluate("total")
            for model, mode, node in [('BT10', 'RT', '0'), ('BT10', 'AP', '0'),
                                      ('BT10', 'RT', '1'), ('OTHER', 'RT', '0')]:
                if test is qis and node == '1':  # Wizard uses target opMode before joining.
                    continue
                page.evaluate("""([model,mode,node,role,guard])=>{
                    based_modelid=model; re_mode=node;
                    systemVariable={productid:model,opMode:mode};
                    reset();
                    (0,eval)(role+fill(guard));
                }""", [model, mode, node, role, guard])
                assert page.evaluate("bt10AdGuardHome") == (model == "BT10" and mode == "RT" and node == "0")
                test(page)
            failures = page.evaluate("failed.splice(0)")
            print(test.__name__, page.evaluate("total") - before, "cases,", len(failures), "failed", *failures[:2])
            errors.extend(failures)
        total = page.evaluate("total")
        browser.close()
        if errors:
            raise AssertionError(f"{len(errors)} failures across {total} cases. First failures {errors[:4]}")
        print("PASS", total, "offline Chromium cases")


if __name__ == "__main__":
    run()
