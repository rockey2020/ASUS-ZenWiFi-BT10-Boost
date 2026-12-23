<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Cache-Control" content="no-store">
<link rel="icon" href="/images/favicon.png">
<title><#Web_Title#> - sing-box</title>
<link rel="stylesheet" href="/index_style.css">
<link rel="stylesheet" href="/form_style.css">
<link rel="stylesheet" href="/css/singbox.css">
<script src="/js/jquery.js"></script>
<script src="/state.js"></script>
<script src="/popup.js"></script>
<script src="/validator.js"></script>
<script src="/general.js"></script>
<script src="/help.js"></script>
<script src="/js/httpApi.js"></script>
<script defer src="/js/sbqr/sbqr.js"></script>
<script defer src="/js/singbox.js"></script>
</head>
<body class="bg" onunload="unload_body()">
<div id="TopBanner"></div>
<div id="Loading" class="popup_bg"></div>
<iframe name="hidden_frame" title="ASUS" hidden></iframe>
<form name="form" hidden>
<input type="hidden" name="current_page" value="Advanced_SingBox.asp">
<input type="hidden" name="next_page" value="Advanced_SingBox.asp">
<input type="hidden" name="preferred_lang" id="preferred_lang" value="<% nvram_get("preferred_lang"); %>">
<input type="hidden" name="firmver" value="<% nvram_get("firmver"); %>">
</form>
<table role="presentation" class="content sb-layout" align="center" cellpadding="0" cellspacing="0">
<tr>
<td width="17"></td>
<td width="202" valign="top">
<div id="mainMenu"></div>
<div id="subMenu"></div>
</td>
<td valign="top">
<div id="tabMenu" class="submenuBlock"></div>
<nav class="sb-mobile"><a href="/index.asp">‹ 首页</a><a href="/Advanced_VPNClient_Content.asp">VPN</a></nav>
<main id="sb">
<header>
<div class="sb-heading">
<svg class="sb-cube" viewBox="0 0 48 48" fill="none" aria-hidden="true">
<path d="M24 3 43 13.5v21L24 45 5 34.5v-21Z" fill="#0c4865" stroke="#64d9ff" stroke-width="2"/>
<path d="M24 24 43 13.5 24 3 5 13.5Z" fill="#5fdfff"/>
<path d="M24 24 5 13.5v21L24 45Z" fill="#278bc2"/>
<path d="M14.5 8.3 33.5 19v10.7M5 24l19 10.5L43 24M24 24v21" stroke="#e2f9ff" stroke-width="2"/>
</svg>
<div>
<div class="sb-line sb-title">
<h1>sing-box</h1>
<button type="button" id="sb-core-open" aria-haspopup="dialog" aria-controls="sb-core" title="自动检查新版本，点击查看详情" hidden>
<span id="sb-version"></span><span id="sb-latest" aria-live="polite" hidden></span>
</button>
<button type="button" id="sb-core-prompt" aria-haspopup="dialog" aria-controls="sb-core" hidden>升级</button>
</div>
<p class="sb-line" id="sb-client-summary"><span id="sb-state" role="status">读取中</span><span id="sb-active"></span></p>
<p class="sb-line" id="sb-srv-summary" hidden><span id="sb-srv-state" role="status">读取中</span><span id="sb-srv-active"></span></p>
</div>
</div>
<div class="sb-line" id="sb-client-tools">
<button id="sb-restart" disabled><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 11a8 8 0 1 0-2 6M20 4v7h-7"/></svg>重启</button>
<button id="sb-toggle" class="sb-primary" disabled>启用代理</button>
</div>
<div class="sb-line" id="sb-srv-tools" hidden><button id="sb-srv-stop" disabled>全部停用</button></div>
</header>
<dialog id="sb-decision" aria-labelledby="sb-decision-title" aria-describedby="sb-decision-text">
<h2 id="sb-decision-title"></h2>
<p id="sb-decision-text"></p>
<div class="sb-line sb-modal-actions">
<button type="button" id="sb-decision-cancel" autofocus>取消</button>
<button type="button" id="sb-decision-accept" class="sb-primary"></button>
</div>
</dialog>
<dialog id="sb-core" aria-labelledby="sb-core-title">
<div class="sb-line sb-between">
<h2 id="sb-core-title">主程序版本</h2>
<button id="sb-core-close" type="button" aria-label="关闭对话框" autofocus>
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M6 18 18 6"/></svg>
</button>
</div>
<div id="sb-core-approval" hidden>
<div class="sb-core-body">
<div id="sb-core-question">
<span>当前版本<strong id="sb-core-from"></strong></span>
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12h16m-7-7 7 7-7 7"/></svg>
<span>新版本<strong id="sb-core-to"></strong></span>
</div>
<p>升级会重启已启用的代理和服务端，连接可能短暂中断。节点、服务端和分流设置都会保留。</p>
</div>
<div class="sb-line sb-core-footer">
<button type="button" id="sb-core-cancel">取消</button>
<button type="button" class="sb-primary" id="sb-core-confirm">确认升级</button>
</div>
</div>
<div id="sb-core-details">
<div class="sb-core-body">
<p id="sb-core-status" role="status"></p>
<progress id="sb-core-progress" aria-label="主程序下载进度" max="100" hidden></progress>
<p id="sb-core-note"></p>
<p id="sb-core-error" role="alert" hidden></p>
</div>
<div class="sb-line sb-core-footer" id="sb-core-actions">
<button type="button" id="sb-core-install" class="sb-primary" hidden>立即下载</button>
<button type="button" id="sb-core-check" hidden>检查版本</button>
<button type="button" id="sb-core-upgrade" class="sb-primary" hidden>升级</button>
</div>
</div>
</dialog>
<nav class="sb-tabs" aria-label="sing-box 功能">
<button id="sb-client-tab" aria-pressed="true" aria-controls="sb-client">
<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="5" r="3"/><circle cx="19" cy="8" r="3"/><circle cx="9" cy="19" r="3"/><path d="m8 6 8 1m1 4-6 6M6 8l2 8"/></svg>节点管理</button>
<button id="sb-route-tab" aria-pressed="false" aria-controls="sb-route-form">
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h3c6 0 4 14 11 14h3m-4-4 4 4-4 4M4 19h3c6 0 4-14 11-14h3m-4-4 4 4-4 4"/></svg>流量策略</button>
<button id="sb-access-tab" aria-pressed="false" aria-controls="sb-access-form">
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7h10m6 0h2M3 17h2m6 0h10"/><circle cx="16" cy="7" r="3"/><circle cx="8" cy="17" r="3"/></svg>接入设置</button>
<button id="sb-srv-tab" aria-pressed="false" aria-controls="sb-srv">
<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="18" height="7" rx="2"/><rect x="3" y="14" width="18" height="7" rx="2"/><path d="M7 6.5h1M7 17.5h1"/></svg>服务端</button>
</nav>
<div id="sb-client">
<div id="sb-failed" role="alert" hidden>
启动失败时 DNS 不会回退直连。请检查节点和端口。旧版域名节点需先停用再启用，以获取入口 IP。可查看<a href="/Main_LogStatus_Content.asp">系统日志</a>。
</div>
<div id="sb-message" role="status" aria-atomic="true" hidden><span></span><button id="sb-retry" hidden>重新读取</button></div>
<div id="sb-draft" hidden><span role="status"></span><button type="button" id="sb-resume">返回修改</button></div>
<div id="sb-catalog">
<div id="sb-overview">
<button type="button" id="sb-to-access"><span>接入方式</span><b id="sb-mode-value">—</b></button>
<button type="button" id="sb-to-route"><span>流量策略</span><b id="sb-route-value">—</b></button>
<div><span>AdGuard Home · 上游</span><b id="sb-dns-value">—</b></div>
</div>
<section>
<div class="sb-line sb-between sb-toolbar">
<h2>节点列表<span id="sb-count"></span></h2>
<div class="sb-line">
<button type="button" id="sb-import-new" disabled>
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5"/></svg>导入</button>
<button type="button" id="sb-new" class="sb-primary" disabled>
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v16M4 12h16"/></svg>新增节点</button>
</div>
</div>
<p id="sb-node-roles" hidden>各地区可同时使用不同节点。切换主节点不影响固定出口。</p>
<div id="sb-find" hidden>
<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
<input id="sb-search" type="search" aria-label="按名称、协议、地址、中转或固定地区查找节点" placeholder="搜索节点、地址或地区" autocomplete="off" spellcheck="false">
</div>
<div class="sb-empty-panel" id="sb-empty" hidden>
<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="5" r="3"/><circle cx="19" cy="8" r="3"/><circle cx="9" cy="19" r="3"/><path d="m8 6 8 1m1 4-6 6M6 8l2 8"/></svg>
<h3>添加第一个节点</h3><p>点击“导入”粘贴链接或识别二维码图片，也可手动新增。</p>
</div>
<fieldset id="sb-library" disabled>
<div id="sb-node-batch" hidden></div>
<div id="sb-nodes" role="list" aria-label="已保存的节点"></div>
</fieldset>
<div class="sb-empty-panel" id="sb-no-match" hidden><p>找不到匹配的节点</p><button type="button" id="sb-clear-search">清空搜索</button></div>
</section>
</div>
<form id="sb-route-form" hidden autocomplete="off">
<section>
<fieldset id="sb-route-edit" disabled>
<h2>流量策略<span id="sb-strategy-state"></span></h2>
<div class="sb-modes" role="radiogroup" aria-label="流量策略">
<label><input type="radio" name="strategy" value="global" checked><span>全局代理</span></label>
<label><input type="radio" name="strategy" value="regional"><span>地区分流</span></label>
</div>
<p id="sb-global">未命中自定义规则的代理流量走主节点。切回地区分流可继续使用已保存的地区规则。</p>
<div id="sb-regional" hidden>
<p>每个地区可独立选择出口。切换主节点时，只有“跟随主节点”的规则会一起切换。</p>
<div class="sb-line sb-toolbar" id="sb-presets">
<span>快速设置</span>
<button type="button" id="sb-bypass-cn">大陆直连，其余代理</button>
<button type="button" id="sb-proxy-cn">大陆代理，其余直连</button>
</div>
<div class="sb-line sb-between">
<h3>地区规则<span id="sb-rule-count"></span></h3>
<button type="button" id="sb-add-rule">添加地区</button>
</div>
<div id="sb-rule-batch"></div>
<div id="sb-rules"></div>
<label id="sb-default"><b>其他地区及未知地址</b><select id="sb-fallback"></select></label>
<p class="sb-note">同一请求命中多个地区时，代理优先于直连。</p>
</div>
<details class="sb-policy" id="sb-device-policy">
<summary>设备代理<span id="sb-device-count"></span></summary>
<p>主局域网设备默认启用代理，包括新设备。关闭后，设备跳过透明代理，手动代理端口也会拒绝连接，请在设备上关闭手动代理。DNS 仍由 AdGuard Home 处理。</p>
<div class="sb-line sb-filter">
<input type="search" class="sb-field" id="sb-device-search" aria-label="搜索设备名称、IP 或输入 MAC 地址" placeholder="搜索设备或输入 MAC" maxlength="128" spellcheck="false">
<button type="button" id="sb-device-refresh">刷新</button>
</div>
<p class="sb-note" id="sb-device-status" role="status"></p>
<div id="sb-device-batch"></div>
<div id="sb-devices" aria-label="设备代理开关" role="group"></div>
<button type="button" id="sb-device-add" hidden>关闭此 MAC 的代理</button>
<p class="sb-note">按 MAC 地址识别，最多关闭 64 台。设备不在列表时可输入 MAC 地址，例如 02:AA:BB:CC:DD:EE。使用随机 MAC 的设备换址后需重新设置。</p>
</details>
<details class="sb-policy" id="sb-custom-policy">
<summary>自定义规则<span id="sb-custom-count"></span></summary>
<p>全局代理和地区分流都适用。启用代理的设备先按下列顺序匹配，首条命中即生效，未命中时沿用上方策略。</p>
<div class="sb-line sb-between sb-policy-title">
<h3>域名或 IP 段</h3>
<button type="button" id="sb-add-custom">添加规则</button>
</div>
<p class="sb-note">可在空白规则中粘贴多个目标，每行一个，共用该行的出口。</p>
<div id="sb-custom-batch"></div>
<div id="sb-custom"></div>
<p class="sb-note">域名自动覆盖子域名，无需通配符。可匹配手动代理传入的域名和透明代理能识别的 HTTP、TLS、QUIC 域名。无法识别时按 IP 匹配。支持单个 IPv4、IPv6 地址及 CIDR 网段。</p>
</details>
<details class="sb-policy" id="sb-smart">
<summary>自动调度<span id="sb-smart-state">智能保护</span></summary>
<p>默认自动选用已有线路。固定出口只尝试同组备用节点，没有可用备用时暂停对应连接。</p>
<div class="sb-grid sb-policy-title">
<label>域名解析<select id="sb-smart-dns">
<option value="auto">跟随域名规则</option>
<option value="proxy">全部经主节点</option>
<option value="direct">全部直连</option>
</select></label>
<label>透明代理中断时<select id="sb-smart-guard">
<option value="1">保留已确认的直连</option>
<option value="2">暂停受保护设备上网</option>
<option value="0">不阻止直连</option>
</select></label>
<label>直连加速<select id="sb-smart-fast">
<option value="1">自动</option>
<option value="0">关闭</option>
</select></label>
</div>
<p class="sb-note" id="sb-smart-note"></p>
<details id="sb-doh-panel">
<summary>DNS 服务商<span id="sb-doh-state">默认</span></summary>
<p>AdGuard Home 先过滤并查缓存。启用代理后，自定义组按列表顺序尝试加密解析。停用代理后使用 AdGuard Home 的上游设置。</p>
<p class="sb-note">每组最多 3 项。点选现有服务商即可替换，选择“自定义”可填写其他 DoH 地址。</p>
<template id="sb-doh-row">
<div class="sb-doh-row">
<select></select>
<span class="sb-doh-ip"></span>
<div class="sb-order"></div>
<div class="sb-grid" hidden>
<label>DoH 域名<input data-field="host" placeholder="dns.example.com" maxlength="253" autocapitalize="none" spellcheck="false"></label>
<label>固定公网 IP<input data-field="ip" placeholder="IPv4 或 IPv6" maxlength="45" autocapitalize="none" spellcheck="false"></label>
<label>路径<span>可选</span><input data-field="path" placeholder="/dns-query" maxlength="128" autocapitalize="none" spellcheck="false"></label>
<p class="sb-wide">通过固定 IP 连接 HTTPS 443 端口，用域名校验证书。请勿填写账号、密码或密钥。</p>
</div>
<p role="alert" hidden></p>
</div>
</template>
<div class="sb-doh-group" role="group" aria-labelledby="sb-doh-cn-title">
<div class="sb-line sb-toolbar">
<h3 id="sb-doh-cn-title">国内 DNS</h3>
<button type="button" id="sb-doh-cn-reset">恢复默认</button>
<button type="button" id="sb-doh-cn-add">添加</button>
</div>
<p>选择“跟随域名规则”并将中国大陆设为直连时，用于匹配的大陆域名。</p>
<div id="sb-doh-cn"></div>
</div>
<div class="sb-doh-group" role="group" aria-labelledby="sb-doh-global-title">
<div class="sb-line sb-toolbar">
<h3 id="sb-doh-global-title">国际 DNS</h3>
<button type="button" id="sb-doh-global-reset">恢复默认</button>
<button type="button" id="sb-doh-global-add">添加</button>
</div>
<p>用于其他普通查询，包括“全部经主节点”和“全部直连”。</p>
<div id="sb-doh-global"></div>
</div>
</details>
<details id="sb-backup-panel">
<summary>备用节点<span id="sb-backup-count"></span></summary>
<p>同组优先匹配名称相同、末尾编号不同的节点。主节点也可选用已在分流中使用的节点。可在这里指定备用或关闭切换。</p>
<div id="sb-backups" class="sb-grid sb-policy-title"></div>
</details>
</details>
<div class="sb-line sb-sticky" id="sb-route-actions" hidden>
<button type="button" id="sb-route-reset">撤销修改</button>
<button type="submit" class="sb-primary" id="sb-route-save">保存策略</button>
</div>
</fieldset>
</section>
<section id="sb-updates">
<div class="sb-line sb-between">
<h2>规则库</h2>
<button type="button" id="sb-update-all" disabled>
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 10a8 8 0 1 0-2 7M20 4v6h-6"/></svg><span>检查更新</span>
</button>
</div>
<p>地区分流运行期间，路由器校时后每天自动检查所有来源。</p>
<div class="sb-database" id="sb-geo">
<div><a href="https://db-ip.com" target="_blank" rel="noopener noreferrer">DB-IP</a><span id="sb-geo-version"></span></div>
<div class="sb-db-result"><p id="sb-geo-status" role="status"></p><p id="sb-geo-time"></p></div>
</div>
<div class="sb-database" id="sb-feeds" hidden>
<div><a href="https://github.com/DustinWin/ruleset_geodata" target="_blank" rel="noopener noreferrer">DustinWin</a> · <a href="https://github.com/Loyalsoldier/geoip" target="_blank" rel="noopener noreferrer">Loyalsoldier</a><span id="sb-feeds-version"></span></div>
<div class="sb-db-result"><p id="sb-feeds-status" role="status"></p><p id="sb-feeds-time"></p></div>
</div>
</section>
</form>
<form id="sb-access-form" autocomplete="off" hidden>
<fieldset id="sb-access-edit" disabled>
<section>
<h2>接入方式</h2>
<div class="sb-modes" role="radiogroup" aria-label="接入方式">
<label><input type="radio" name="mode" value="both" checked><span>同时启用</span></label>
<label><input type="radio" name="mode" value="mixed"><span>手动代理</span></label>
<label><input type="radio" name="mode" value="transparent"><span>透明代理</span></label>
</div>
<p id="sb-auto">启用代理的主局域网设备自动接入。公网 TCP 和 UDP 流量按策略转发，内网流量保持直连。</p>
<div id="sb-manual">
<div class="sb-lan-info">
<span>主局域网地址</span>
<output id="sb-lan" aria-live="polite">正在获取…</output>
<small>自动跟随路由器</small>
</div>
<label>代理端口<input id="sb-port" type="number" min="1024" max="65535" value="7890" required></label>
<p>启用代理的主局域网设备可使用此地址和端口连接 HTTP 或 SOCKS5 代理，无需认证。</p>
</div>
<p id="sb-access-empty" hidden>请先保存一个节点，再调整全局接入方式。</p>
</section>
<div class="sb-actions" id="sb-access-actions" hidden>
<span id="sb-access-info">修改将应用到所有节点</span>
<div class="sb-line">
<button type="button" id="sb-access-reset">撤销修改</button>
<button type="submit" class="sb-primary" id="sb-access-save">保存接入设置</button>
</div>
</div>
</fieldset>
<section>
<h2 class="sb-line"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 4 6v6c0 4 4 8 8 9 4-1 8-5 8-9V6Z"/><path d="m8.5 11.5 2.5 2.5 5-5"/></svg>DNS 与地址分配</h2>
<dl class="sb-info">
<div><dt>DNS 过滤</dt><dd>AdGuard Home</dd></div>
<div><dt>上游 DoH</dt><dd>默认跟随可识别的域名规则，其他查询使用默认代理。停用代理后恢复直连。</dd></div>
<div><dt>故障保护</dt><dd>需代理的查询在无可用线路时暂停，不自动改为直连。</dd></div>
<div><dt>IP 地址</dt><dd>华硕 DHCP</dd></div>
</dl>
<p>节点域名在启用代理前解析。重启代理可刷新主节点地址。</p>
</section>
</form>
<form id="sb-form" autocomplete="off" hidden>
<fieldset id="sb-edit" disabled>
<div class="sb-edit-head"><button id="sb-back" type="button">
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m14 5-7 7 7 7"/></svg>返回列表</button>
<strong id="sb-editing"></strong></div>
<section id="sb-editor">
<div class="sb-line sb-between sb-toolbar">
<h2>出口节点</h2>
<div class="sb-line">
<button id="sb-share" type="button">
<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="6" cy="12" r="3"/><circle cx="18" cy="5" r="3"/><circle cx="18" cy="19" r="3"/><path d="m9 11 6-4m-6 6 6 4"/></svg>分享
</button>
<button id="sb-import" type="button">
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5"/></svg>导入节点
</button>
</div>
</div>
<p id="sb-edit-note"></p>
<div id="sb-fields">
<p id="sb-import-note" hidden></p>
<div class="sb-grid">
<label>出站协议<select id="sb-type">
<option value="vless">VLESS</option>
<option value="hysteria2">Hysteria 2</option>
</select></label>
<label>节点名称<span>可选</span><input id="sb-tag" maxlength="64" placeholder="自定义名称"></label>
<label>服务器地址<input id="sb-server" maxlength="253" required autocapitalize="off" spellcheck="false" placeholder="域名或 IP 地址"></label>
<label>服务器端口<input id="sb-server-port" type="number" required min="1" max="65535" placeholder="1 – 65535"></label>
<label id="sb-secret-row"><b id="sb-secret-title">UUID</b><span id="sb-secret-hint"></span>
<input type="password" id="sb-secret" maxlength="1024" autocomplete="new-password" spellcheck="false"></label>
<label id="sb-transport-row">传输方式<select id="sb-transport">
<option value="tcp">TCP</option><option value="ws">WebSocket</option><option value="http">HTTP / HTTP/2</option>
<option value="grpc">gRPC</option><option value="httpupgrade">HTTPUpgrade</option><option value="quic">QUIC</option>
</select></label>
<div id="sb-hy-transport" hidden>传输方式<div class="sb-field">QUIC · TLS 1.3</div></div>
<label id="sb-path-row" hidden>请求路径<input id="sb-path" maxlength="1024" placeholder="/" spellcheck="false"></label>
<label id="sb-host-row" hidden>Host<input id="sb-host" placeholder="默认使用服务器地址" spellcheck="false"></label>
<label id="sb-http-method-row" hidden>HTTP 方法<input id="sb-http-method" maxlength="128" placeholder="由内核选择" spellcheck="false"></label>
<label id="sb-service-name-row" hidden>gRPC 服务名<input id="sb-service-name" maxlength="1024" placeholder="Service Name" spellcheck="false"></label>
<label id="sb-max-early-data-row" hidden>提前数据上限<span>字节</span><input id="sb-max-early-data" type="number" min="0" max="65535" placeholder="0"></label>
<label id="sb-early-data-header-name-row" hidden>提前数据请求头<input id="sb-early-data-header-name" maxlength="128" placeholder="Sec-WebSocket-Protocol" spellcheck="false"></label>
<label id="sb-idle-timeout-row" hidden>空闲超时<input id="sb-idle-timeout" placeholder="例如 30s"></label>
<label id="sb-ping-timeout-row" hidden>探测超时<input id="sb-ping-timeout" placeholder="例如 15s"></label>
<label id="sb-permit-without-stream-row" class="sb-check" hidden><input id="sb-permit-without-stream" type="checkbox">无活动流时仍探测（仅完整 gRPC 内核）</label>
<label id="sb-headers-row" class="sb-wide" hidden>额外请求头<span>每行一条，重复名称可传多个值</span>
<textarea id="sb-headers" rows="2" placeholder="User-Agent: MyClient" spellcheck="false" autocapitalize="off" autocomplete="off"></textarea></label>
<label id="sb-server-ports-row" class="sb-wide" hidden>端口跳跃<span>填写后可省略上方单端口</span>
<input id="sb-server-ports" placeholder="例如 443, 20000-30000" spellcheck="false"></label>
<label id="sb-hop-interval-row" hidden>跳跃间隔<input id="sb-hop-interval" placeholder="30s"></label>
<label id="sb-hop-interval-max-row" hidden>最大间隔<span>随机跳跃</span><input id="sb-hop-interval-max" placeholder="留空使用固定间隔"></label>
<label id="sb-up-mbps-row" hidden>上传带宽<span>Mbps</span><input id="sb-up-mbps" type="number" min="0" max="10000" placeholder="自动，最高 10000"></label>
<label id="sb-down-mbps-row" hidden>下载带宽<span>Mbps</span><input id="sb-down-mbps" type="number" min="0" max="10000" placeholder="自动，最高 10000"></label>
<label id="sb-obfs-row" hidden>混淆方式<select id="sb-obfs"><option value="">关闭</option><option value="salamander">Salamander</option><option value="gecko">Gecko</option></select></label>
<label id="sb-obfs-password-row" hidden>混淆密码<input type="password" id="sb-obfs-password" maxlength="1024" autocomplete="new-password" spellcheck="false"></label>
<label id="sb-min-packet-size-row" hidden>最小包长<span>字节</span><input id="sb-min-packet-size" type="number" min="1" max="65535" placeholder="512"></label>
<label id="sb-max-packet-size-row" hidden>最大包长<span>字节</span><input id="sb-max-packet-size" type="number" min="1" max="65535" placeholder="1200"></label>
</div>
<div class="sb-grid sb-security">
<label id="sb-tls-row">连接安全<select id="sb-tls">
<option value="off">关闭 TLS</option><option value="tls">TLS</option><option value="reality">REALITY</option>
</select></label>
<label id="sb-flow-row" hidden>流控<select id="sb-flow">
<option value="">无</option><option>xtls-rprx-vision</option>
</select></label>
<label id="sb-sni-row" hidden>服务器名称 (SNI)<input id="sb-sni" maxlength="253" placeholder="默认使用服务器地址" spellcheck="false"></label>
<label id="sb-fp-row" hidden>uTLS 指纹<select id="sb-fp">
<option value="">默认</option><option>chrome</option><option>firefox</option><option>safari</option><option>edge</option>
<option>ios</option><option>android</option><option>360</option><option>qq</option><option>random</option><option>randomized</option>
</select></label>
<label id="sb-key-row" hidden>REALITY 公钥<input id="sb-key" spellcheck="false" autocapitalize="off"></label>
<label id="sb-sid-row" hidden>Short ID<input id="sb-sid" maxlength="16" spellcheck="false"></label>
<label id="sb-alpn-preset-row" hidden>ALPN<select id="sb-alpn-preset">
<option value="">自动协商</option>
<option>h2</option><option>http/1.1</option><option>h3</option>
<option value="h2,http/1.1">h2, http/1.1</option><option value="http/1.1,h2">http/1.1, h2</option>
<option value="h3,h2">h3, h2</option><option value="h3,h2,http/1.1">h3, h2, http/1.1</option>
<option value="custom">自定义顺序…</option>
</select></label>
<label id="sb-alpn-row" hidden>自定义 ALPN<span>按优先级用逗号分隔</span><input id="sb-alpn" placeholder="例如 h2, http/1.1" spellcheck="false" autocapitalize="off"></label>
<p id="sb-quic-note" class="sb-wide" hidden>QUIC 使用 TLS 1.3，不启用 uTLS 和 REALITY。</p>
<p id="sb-alpn-note" class="sb-wide" hidden></p>
</div>
<details id="sb-tls-extra" class="sb-policy sb-options" hidden>
<summary>TLS 高级设置<span>证书与握手</span></summary>
<div class="sb-grid">
<label id="sb-pin-row" class="sb-wide">证书公钥 SHA-256<span>SPKI</span><input id="sb-pin" spellcheck="false" placeholder="Base64 编码的公钥摘要" autocapitalize="off"></label>
<label id="sb-cert-hash-row" class="sb-wide" hidden>证书 SHA-256<span>随分享链接保留</span><input id="sb-cert-hash" readonly spellcheck="false"></label>
<label id="sb-min-version-row">最低 TLS 版本<select id="sb-min-version"><option value="">默认</option><option>1.0</option><option>1.1</option><option>1.2</option><option>1.3</option></select></label>
<label id="sb-max-version-row">最高 TLS 版本<select id="sb-max-version"><option value="">默认</option><option>1.0</option><option>1.1</option><option>1.2</option><option>1.3</option></select></label>
<label id="sb-handshake-timeout-row">握手超时<input id="sb-handshake-timeout" placeholder="例如 10s"></label>
<label id="sb-disable-sni-row" class="sb-check"><input id="sb-disable-sni" type="checkbox">不发送 SNI</label>
<label id="sb-cipher-suites-row" class="sb-wide">密码套件<span>TLS 1.2 及以下</span><input id="sb-cipher-suites" spellcheck="false" placeholder="多个名称用逗号分隔"></label>
<label id="sb-curve-preferences-row" class="sb-wide">椭圆曲线偏好<input id="sb-curve-preferences" spellcheck="false" placeholder="例如 X25519, P256"></label>
</div>
</details>
<details id="sb-advanced" class="sb-policy sb-options">
<summary>网络与性能<span id="sb-network-label">UDP 封装与多路复用</span></summary>
<div class="sb-grid">
<label>允许的流量<select id="sb-network"><option value="">TCP + UDP</option><option value="tcp">仅 TCP</option><option value="udp">仅 UDP</option></select></label>
<label id="sb-packet-encoding-row">UDP 封装<select id="sb-packet-encoding">
<option value="auto">默认 (XUDP)</option><option value="xudp">XUDP</option><option value="packetaddr">PacketAddr</option><option value="">关闭</option>
</select></label>
<p id="sb-network-note" class="sb-wide" hidden>AdGuard Home 的上游 DoH 需要 TCP。仅 UDP 的节点不能作为主节点。</p>
<label id="sb-mux-row">多路复用<select id="sb-mux">
<option value="">关闭</option><option>h2mux</option><option>smux</option><option>yamux</option>
</select></label>
<label id="sb-tcp-fast-open-row" class="sb-check"><input id="sb-tcp-fast-open" type="checkbox">TCP 快速打开 (TFO)</label>
<label id="sb-padding-row" class="sb-check" hidden><input id="sb-padding" type="checkbox">填充数据包</label>
<label id="sb-max-connections-row" hidden>最大连接数<input id="sb-max-connections" type="number" min="0" max="65535" placeholder="自动"></label>
<label id="sb-min-streams-row" hidden>每条连接最少流数<input id="sb-min-streams" type="number" min="0" max="65535" placeholder="自动"></label>
<label id="sb-max-streams-row" hidden>每条连接最多流数<input id="sb-max-streams" type="number" min="0" max="65535" placeholder="与前两项互斥"></label>
<label id="sb-bbr-profile-row" hidden>BBR 策略<select id="sb-bbr-profile">
<option value="">默认</option><option value="standard">标准</option><option value="conservative">保守</option><option value="aggressive">激进</option></select></label>
<label id="sb-initial-packet-size-row" hidden>QUIC 初始包长<span>字节</span><input id="sb-initial-packet-size" type="number" min="1200" max="65535"></label>
<label id="sb-max-concurrent-streams-row" hidden>最大并发流数<input id="sb-max-concurrent-streams" type="number" min="0" max="65535"></label>
<label id="sb-quic-idle-timeout-row" hidden>QUIC 空闲超时<input id="sb-quic-idle-timeout" placeholder="例如 30s"></label>
<label id="sb-keep-alive-period-row" hidden>保活间隔<input id="sb-keep-alive-period" placeholder="例如 10s"></label>
<label id="sb-stream-receive-window-row" hidden>流接收窗口<input id="sb-stream-receive-window" placeholder="字节或带单位，例如 4 MB"></label>
<label id="sb-connection-receive-window-row" hidden>连接接收窗口<input id="sb-connection-receive-window" placeholder="字节或带单位，例如 8 MB"></label>
<label id="sb-disable-path-mtu-discovery-row" class="sb-check" hidden><input type="checkbox" id="sb-disable-path-mtu-discovery">关闭路径 MTU 探测</label>
<label id="sb-disable-chrome-parrot-row" class="sb-check" hidden><input type="checkbox" id="sb-disable-chrome-parrot">关闭 Chrome QUIC 模拟</label>
<label id="sb-brutal-debug-row" class="sb-check" hidden><input type="checkbox" id="sb-brutal-debug">记录 Brutal 调试信息</label>
</div>
</details>
<p id="sb-reenter" hidden>连接信息已更改，请重新输入凭据。</p>
</div>
</section>
<section>
<div class="sb-line sb-between sb-toolbar">
<h2>中转节点<span>可选</span></h2>
<button type="button" id="sb-add-relay">
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v16M4 12h16"/></svg>添加中转
</button>
<div class="sb-line" id="sb-relay-tools" hidden>
<button type="button" id="sb-relay-share">分享</button>
<button type="button" id="sb-relay-import">导入</button>
<button type="button" id="sb-remove-relay">移除</button>
</div>
</div>
<div id="sb-relay-picker" class="sb-grid" hidden>
<label class="sb-wide">中转来源<select id="sb-relay-source" aria-describedby="sb-relay-note">
<option value="">独立配置 · 手动填写或导入</option>
<optgroup label="已有节点" id="sb-relay-saved"></optgroup>
</select></label>
</div>
<p id="sb-relay-note" aria-live="polite">可选择已有节点，或单独填写中转配置。</p>
<fieldset id="sb-relay-fields" hidden disabled></fieldset>
</section>
<section id="sb-connect">
<div class="sb-line sb-between">
<h2>连接路径</h2>
<button type="button" id="sb-test">
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12h5l3-8 4 16 3-8h5"/></svg><span id="sb-test-label">测试连接</span>
</button>
</div>
<div id="sb-chain">
<span>路由器</span>
<span id="sb-via" hidden></span>
<span id="sb-exit"></span>
</div>
<p id="sb-test-result" role="status"></p>
<p>通过当前填写的节点访问 www.gstatic.com/generate_204，测量 HTTPS 请求耗时。测试不会保存配置或切换代理。</p>
</section>
<div class="sb-actions">
<label><input id="sb-enable" type="checkbox">保存后启用代理服务</label>
<div class="sb-line">
<button id="sb-reset" type="button" hidden>撤销修改</button>
<button id="sb-check" type="button">检查配置</button>
<button type="submit" class="sb-primary" id="sb-save">保存配置</button>
</div>
</div>
</fieldset>
</form>
</div>
<div id="sb-srv" hidden>
<div id="sb-srv-alert" role="alert" hidden></div>
<div id="sb-srv-message" role="status" hidden></div>
<section id="sb-srv-catalog">
<div class="sb-line sb-between sb-toolbar">
<h2>服务端列表<span id="sb-srv-count"></span></h2>
<button id="sb-srv-new" class="sb-primary" disabled>
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v16M4 12h16"/></svg>创建服务端
</button>
</div>
<p id="sb-srv-info">服务端独立运行。持有凭据的设备可访问家庭局域网、NAS、路由器管理页和公网。</p>
<p class="sb-empty-panel" id="sb-srv-empty" hidden>尚未创建服务端。新入口默认停用，选择主局域网即可先在家中测试。</p>
<fieldset id="sb-srv-library" disabled>
<div id="sb-srv-batch" hidden></div>
<div id="sb-srv-list" role="list" aria-label="已保存的服务端"></div></fieldset>
</section>
<form id="sb-srv-form" autocomplete="off" hidden>
<fieldset id="sb-srv-fields">
<section>
<h2 id="sb-srv-title">创建服务端</h2>
<div class="sb-grid">
<label>名称<input id="sb-srv-name" maxlength="64" placeholder="例如 家庭宽带" required></label>
<label>协议<select id="sb-srv-type">
<option value="reality">VLESS + Reality</option>
<option value="ws" selected>VLESS + WS + TLS</option>
<option value="hysteria2">Hysteria 2</option>
</select></label>
<label>监听范围<select id="sb-srv-scope">
<option value="lan">主局域网 · IPv4</option>
<option value="wan">公网 · 主 WAN IPv4</option>
</select></label>
<label>监听端口<span id="sb-srv-network">TCP</span><input id="sb-srv-port" type="number" required min="1024" max="65535" placeholder="1024 – 65535"></label>
<div class="sb-lan-info" id="sb-srv-lan-row"><span>局域网分享地址</span><output id="sb-srv-lan" aria-live="polite">正在获取…</output><small>地址变化后请重新分享</small></div>
<label id="sb-srv-host-row" hidden>公网分享地址<input disabled id="sb-srv-host" maxlength="253" required autocapitalize="off" spellcheck="false" placeholder="域名或 IPv4 地址"></label>
<label id="sb-srv-sni-row" hidden>握手域名 (SNI)<span>TCP 443</span><input id="sb-srv-sni" maxlength="253" placeholder="支持 TLS 1.3 的公网域名" autocapitalize="off" spellcheck="false"></label>
<label id="sb-srv-path-row">WebSocket 路径<input id="sb-srv-path" maxlength="128" placeholder="/connect" autocapitalize="off" spellcheck="false"></label>
</div>
<p id="sb-srv-auth"></p>
<p id="sb-srv-warning" hidden>启用后将开放主 WAN 的监听端口。分享地址请填写公网 IPv4 或 DDNS 域名。若上级路由器执行 NAT，请将同一端口转发到本路由器。</p>
<p id="sb-srv-error" role="alert" hidden></p>
</section>
<div class="sb-actions">
<label><input id="sb-srv-enable" type="checkbox">保存后启用此入口</label>
<div class="sb-line">
<button id="sb-srv-cancel" type="button">取消</button>
<button id="sb-srv-save" type="submit" class="sb-primary">保存</button>
</div>
</div>
</fieldset>
</form>
</div>
<dialog id="sb-dialog" aria-labelledby="sb-import-title">
<form id="sb-import-form" autocomplete="off">
<h2 id="sb-import-title">导入单个节点</h2>
<p>粘贴 VLESS、Hysteria 2 分享链接或单个出站 JSON。完整双跳链接和 Hiddify 双跳链接会同时填入出口和中转。</p>
<div class="sb-scan-tools">
<input id="sb-image" type="file" accept="image/png,image/jpeg,image/webp" hidden>
<button type="button" id="sb-upload" aria-describedby="sb-image-note">
<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m4 18 5-5 3 3 4-5 5 6"/></svg>识别图片
</button>
<p id="sb-image-note">PNG、JPG 或 WebP，最大 8 MiB</p>
</div>
<p id="sb-scan-status" role="status" hidden></p>
<textarea id="sb-source" placeholder="在这里粘贴链接或 JSON" rows="4" maxlength="131072" autofocus spellcheck="false" autocapitalize="off" aria-label="分享链接或 JSON" required></textarea>
<label id="sb-import-cert-row" hidden>配套的公开证书（PEM，最大 2 KiB）。路由器会核对指纹，仅保存公钥校验值和指纹。
<input type="file" accept=".crt,.pem,.cer" id="sb-import-cert"></label>
<p id="sb-import-error" role="alert" hidden></p>
<div class="sb-line">
<button id="sb-cancel" type="button">取消</button>
<button type="submit" class="sb-primary">填入表单</button>
</div>
</form>
</dialog>
<dialog id="sb-share-dialog" aria-labelledby="sb-share-title">
<h2 id="sb-share-title">分享节点</h2>
<p id="sb-share-name"></p>
<p id="sb-srv-permission" class="sb-warning" hidden>持有凭据的设备可访问整个家庭局域网、NAS、路由器管理地址和公网。</p>
<div id="sb-chain-choice" hidden>
<label><input id="sb-include-relay" type="checkbox">同时分享中转节点</label>
<p id="sb-chain-note"></p>
</div>
<p class="sb-warning">分享内容可能包含密码或 UUID，拿到它们的人可以使用该节点。仅向可信的人分享。</p>
<div id="sb-share-content" hidden>
<div id="sb-share-options" hidden>
<label id="sb-share-hop-row" hidden>分享内容<select id="sb-share-hop"></select></label>
<label id="sb-share-format-row">链接格式<select id="sb-share-format"></select></label>
</div>
<p id="sb-share-detail"></p>
<canvas id="sb-code" aria-label="节点二维码"></canvas>
<textarea id="sb-link" readonly rows="3" autocapitalize="off" autocomplete="off" spellcheck="false" aria-label="节点分享链接"></textarea>
<div id="sb-srv-export" hidden>
<div id="sb-srv-cert" hidden>
<p>请核对证书指纹。客户端不支持固定指纹时，可使用公开证书或 sing-box 出站 JSON。请勿跳过证书验证。</p>
<textarea id="sb-srv-fingerprint" readonly rows="2" autocomplete="off" spellcheck="false" aria-label="证书 SHA-256 指纹"></textarea>
<div class="sb-line">
<button id="sb-download-cert" hidden>下载公开证书</button>
<button id="sb-download-hy2" hidden>下载 Hysteria 2 配置</button>
</div>
<p id="sb-hy2-help" hidden>官方客户端需要两份文件。请将证书和配置放在同一目录，在该目录加载配置。SOCKS5 仅监听本机 127.0.0.1:1080。</p>
</div>
<textarea id="sb-srv-json" aria-label="sing-box 客户端出站 JSON" readonly rows="4" autocomplete="off" spellcheck="false" hidden></textarea>
<div class="sb-line">
<button id="sb-srv-copy-pin">复制指纹</button>
<button id="sb-srv-copy-json">复制出站 JSON</button>
<button id="sb-srv-download-json">下载出站 JSON</button>
</div>
</div>
<p>60 秒后自动关闭。剪贴板和已保存的文件请自行妥善保管。</p>
</div>
<p id="sb-share-status" role="status" hidden></p>
<div class="sb-line sb-modal-actions">
<button id="sb-dismiss" autofocus>关闭</button>
<button id="sb-reveal" class="sb-primary">显示链接和二维码</button>
<button id="sb-download" hidden>保存二维码</button>
<button id="sb-copy" class="sb-primary" hidden>复制链接</button>
</div>
</dialog>
</main>
</td>
<td width="10"></td>
</tr>
</table>
<div id="footer"></div>
</body>
</html>
